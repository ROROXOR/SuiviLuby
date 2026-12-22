"""Collecteur Reddit (API OAuth optionnelle ou JSON public, split hobby vs finance)."""

from __future__ import annotations

import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import requests

from common.types import CollectionResult
from suiviluby.src.config import DB_PATH, get_float_env, today_iso
from suiviluby.src.db import (
    Item,
    attention_snapshot_exists,
    get_active_items,
    insert_attention_snapshots_bulk,
)

logger = logging.getLogger("suiviluby.reddit")

FINANCE_SUBREDDITS = {
    "pokeinvesting",
    "mtgfinance",
    "sneakermarket",
    "flipping",
    "investing",
    "cardinvesting",
}


def _parse_subreddits(raw: str | None) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[|,;\s]+", raw.strip())
    return [p.removeprefix("r/").strip() for p in parts if p.strip()]


def _get_oauth_token(
    session: requests.Session,
    client_id: str,
    client_secret: str,
    user_agent: str,
) -> str | None:
    """Obtient un bearer token OAuth Reddit (application-only)."""
    try:
        resp = session.post(
            "https://www.reddit.com/api/v1/access_token",
            auth=(client_id, client_secret),
            data={"grant_type": "client_credentials"},
            headers={"User-Agent": user_agent},
            timeout=15,
        )
        resp.raise_for_status()
        token = resp.json().get("access_token")
        return str(token) if token else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Reddit] Authentification OAuth échouée, repli sur JSON public : %s", exc)
        return None


def _parse_reddit_atom(xml_bytes: bytes | str) -> list[dict[str, Any]]:
    """Parse un flux Atom Reddit (search/.rss) via la stdlib sans dépendance feedparser."""
    root = ET.fromstring(xml_bytes)
    posts: list[dict[str, Any]] = []
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] != "entry":
            continue
        post_id = ""
        pub_raw = ""
        for child in elem:
            cname = child.tag.rsplit("}", 1)[-1]
            text = (child.text or "").strip()
            if cname == "id" and not post_id:
                post_id = text
            elif cname in {"published", "updated"} and not pub_raw:
                pub_raw = text

        created_utc = 0.0
        if pub_raw:
            try:
                created_utc = datetime.fromisoformat(pub_raw.replace("Z", "+00:00")).timestamp()
            except ValueError:
                created_utc = 0.0

        posts.append(
            {
                "id": post_id,
                "created_utc": created_utc,
                "score": None,
                "num_comments": None,
                "_from_rss": True,
            }
        )
    return posts


def _search_subreddit_rss(
    session: requests.Session,
    subreddit: str,
    query: str,
    *,
    user_agent: str,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Recherche les posts des 7 derniers jours via le flux Atom public search/.rss."""
    url = f"https://www.reddit.com/r/{subreddit}/search/.rss"
    headers = {"User-Agent": user_agent}
    params = {
        "q": query,
        "restrict_sr": "1",
        "t": "week",
        "sort": "new",
    }
    for attempt in range(1, 4):
        resp = session.get(url, headers=headers, params=params, timeout=20)
        if resp.status_code == 429 and attempt < 3:
            retry_after = float(resp.headers.get("Retry-After", 10 * attempt))
            logger.warning("[Reddit RSS] 429 sur r/%s — pause %.1fs", subreddit, retry_after)
            sleep_fn(retry_after)
            continue
        resp.raise_for_status()
        return _parse_reddit_atom(resp.content)
    return []


def _search_subreddit(
    session: requests.Session,
    subreddit: str,
    query: str,
    *,
    user_agent: str,
    oauth_token: str | None = None,
    prefer_rss: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Recherche les posts des 7 derniers jours (OAuth > JSON public > fallback Atom RSS)."""
    if prefer_rss and not oauth_token:
        return _search_subreddit_rss(
            session, subreddit, query, user_agent=user_agent, sleep_fn=sleep_fn
        )

    if oauth_token:
        url = f"https://oauth.reddit.com/r/{subreddit}/search"
        headers = {
            "Authorization": f"bearer {oauth_token}",
            "User-Agent": user_agent,
        }
    else:
        url = f"https://www.reddit.com/r/{subreddit}/search.json"
        headers = {"User-Agent": user_agent}

    params = {
        "q": query,
        "restrict_sr": "1",
        "t": "week",
        "sort": "new",
        "limit": "100",
    }

    for attempt in range(1, 4):
        resp = session.get(url, headers=headers, params=params, timeout=20)
        if resp.status_code == 403 and not oauth_token:
            logger.info("[Reddit] 403 sur search.json (r/%s) — repli sur flux Atom search/.rss", subreddit)
            return _search_subreddit_rss(
                session, subreddit, query, user_agent=user_agent, sleep_fn=sleep_fn
            )
        if resp.status_code == 429 and attempt < 3:
            retry_after = float(resp.headers.get("Retry-After", 10 * attempt))
            logger.warning("[Reddit] 429 sur r/%s — pause %.1fs", subreddit, retry_after)
            sleep_fn(retry_after)
            continue
        resp.raise_for_status()
        payload = resp.json()
        children = (payload.get("data") or {}).get("children") or []
        return [child.get("data") or {} for child in children if isinstance(child, dict)]

    return []


def collect_reddit(
    *,
    db_path: Path | str = DB_PATH,
    items: Sequence[Item] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    lookback_days: int = 7,
) -> CollectionResult:
    """Collecte posts_7d, upvotes_7d, comments_7d (+ split hobby/finance si plusieurs subs)."""
    result = CollectionResult(source="reddit")
    active_items = list(items) if items is not None else get_active_items(db_path)
    ts = collected_at or today_iso()

    user_agent = os.getenv("REDDIT_USER_AGENT", "SuiviLuby/1.0 (local hype observatory)")
    client_id = os.getenv("REDDIT_CLIENT_ID", "").strip()
    client_secret = os.getenv("REDDIT_CLIENT_SECRET", "").strip()
    prefer_rss = os.getenv("REDDIT_MODE", "auto").strip().lower() == "rss"
    sleep_sec = get_float_env("REDDIT_SLEEP_SEC", 2.5)

    http = session if session is not None else requests.Session()
    oauth_token: str | None = None
    if client_id and client_secret:
        oauth_token = _get_oauth_token(http, client_id, client_secret, user_agent)

    cutoff_utc = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).timestamp()

    for idx, item in enumerate(active_items):
        subreddits = _parse_subreddits(item.reddit_subreddit)
        query = (item.trend_query_culture or item.name or "").strip()
        if not subreddits or not query:
            result.skipped += 1
            continue

        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            item_id=item.item_id,
            platform="reddit",
            db_path=db_path,
        ):
            logger.info("[Reddit] %s déjà collecté le %s — ignoré.", item.item_id, ts)
            result.skipped += 1
            continue

        result.processed += 1
        try:
            seen_ids: set[str] = set()
            total_posts = 0
            total_upvotes = 0
            total_comments = 0
            has_engagement_metrics = False
            hobby_posts = 0
            finance_posts = 0
            has_hobby_sub = any(s.lower() not in FINANCE_SUBREDDITS for s in subreddits)
            has_finance_sub = any(s.lower() in FINANCE_SUBREDDITS for s in subreddits)

            for sub_idx, subreddit in enumerate(subreddits):
                posts = _search_subreddit(
                    http,
                    subreddit,
                    query,
                    user_agent=user_agent,
                    oauth_token=oauth_token,
                    prefer_rss=prefer_rss,
                    sleep_fn=sleep_fn,
                )
                is_finance = subreddit.lower() in FINANCE_SUBREDDITS

                for post in posts:
                    created_utc = float(post.get("created_utc") or 0)
                    if created_utc < cutoff_utc:
                        continue
                    post_id = str(post.get("id") or "")
                    if post_id and post_id in seen_ids:
                        continue
                    if post_id:
                        seen_ids.add(post_id)

                    total_posts += 1
                    if not post.get("_from_rss"):
                        has_engagement_metrics = True
                        total_upvotes += int(post.get("score") or 0)
                        total_comments += int(post.get("num_comments") or 0)
                    if is_finance:
                        finance_posts += 1
                    else:
                        hobby_posts += 1

                if sub_idx < len(subreddits) - 1:
                    sleep_fn(sleep_sec)

            rows: list[tuple[str, str, str, str, float | None]] = [
                (ts, item.item_id, "reddit", "posts_7d", float(total_posts)),
            ]
            if has_engagement_metrics:
                rows.extend(
                    [
                        (ts, item.item_id, "reddit", "upvotes_7d", float(total_upvotes)),
                        (ts, item.item_id, "reddit", "comments_7d", float(total_comments)),
                    ]
                )

            if has_hobby_sub and has_finance_sub:
                finance_share = round(finance_posts / (total_posts or 1), 4) if total_posts > 0 else 0.0
                rows.extend(
                    [
                        (ts, item.item_id, "reddit", "posts_7d_hobby", float(hobby_posts)),
                        (ts, item.item_id, "reddit", "posts_7d_finance", float(finance_posts)),
                        (ts, item.item_id, "reddit", "finance_share_7d", finance_share),
                    ]
                )

            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[Reddit] %s (%s) -> posts=%d, upvotes=%d, comments=%d%s",
                item.item_id,
                ",".join(subreddits),
                total_posts,
                total_upvotes,
                total_comments,
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            logger.error("[Reddit] Erreur sur %s : %s", item.item_id, exc)

        if idx < len(active_items) - 1:
            sleep_fn(sleep_sec)

    return result
