"""Collecteur Bluesky FR (API officielle AT Protocol, gratuit avec App Password)."""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import requests

from common.types import CollectionResult
from suivipoliti.src.config import DB_PATH, get_float_env, today_iso
from suivipoliti.src.db import (
    Entity,
    attention_snapshot_exists,
    get_active_entities,
    insert_attention_snapshots_bulk,
)

logger = logging.getLogger("suivipoliti.bluesky")

BSKY_DEFAULT_PDS = "https://bsky.social"
BSKY_USER_AGENT = "SuiviPoliti/1.0 (https://github.com/ROROXOR/SuiviLuby)"


def _create_session(
    session: requests.Session,
    *,
    handle: str,
    app_password: str,
    pds_url: str = BSKY_DEFAULT_PDS,
) -> tuple[str, str]:
    """Crée une session AT Protocol et retourne (access_jwt, pds_endpoint)."""
    resp = session.post(
        f"{pds_url.rstrip('/')}/xrpc/com.atproto.server.createSession",
        json={"identifier": handle, "password": app_password},
        headers={"User-Agent": BSKY_USER_AGENT},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    jwt = str(data.get("accessJwt") or "")
    if not jwt:
        raise RuntimeError("Réponse createSession Bluesky sans accessJwt.")

    # Utilise le PDS renvoyé dans didDoc s'il est présent, sinon le PDS par défaut
    endpoint = pds_url.rstrip("/")
    services = ((data.get("didDoc") or {}).get("service")) or []
    for svc in services:
        if svc.get("id") == "#atproto_pds" and svc.get("serviceEndpoint"):
            endpoint = str(svc["serviceEndpoint"]).rstrip("/")
            break
    return jwt, endpoint


def _search_posts_7d(
    session: requests.Session,
    *,
    query: str,
    access_jwt: str,
    pds_endpoint: str,
    since_iso: str,
    lang: str = "fr",
    limit: int = 100,
) -> tuple[int, int, int, int]:
    """Retourne (posts_7d, likes_7d, reposts_7d, engagement_7d) pour une requête."""
    resp = session.get(
        f"{pds_endpoint}/xrpc/app.bsky.feed.searchPosts",
        params={
            "q": query,
            "lang": lang,
            "since": since_iso,
            "sort": "latest",
            "limit": str(limit),
        },
        headers={
            "Authorization": f"Bearer {access_jwt}",
            "User-Agent": BSKY_USER_AGENT,
        },
        timeout=15,
    )
    resp.raise_for_status()
    posts: list[dict[str, Any]] = resp.json().get("posts") or []

    total_posts = len(posts)
    total_likes = 0
    total_reposts = 0
    total_replies = 0
    for post in posts:
        total_likes += int(post.get("likeCount") or 0)
        total_reposts += int(post.get("repostCount") or 0)
        total_replies += int(post.get("replyCount") or 0)

    engagement = total_likes + total_reposts + total_replies
    return total_posts, total_likes, total_reposts, engagement


def collect_bluesky_fr(
    *,
    db_path: Path | str = DB_PATH,
    entities: Sequence[Entity] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    handle: str | None = None,
    app_password: str | None = None,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    lookback_days: int = 7,
) -> CollectionResult:
    """Collecte posts_7d, likes_7d, reposts_7d et engagement_7d sur Bluesky FR."""
    result = CollectionResult(source="bluesky")
    active_entities = list(entities) if entities is not None else get_active_entities(db_path)
    ts = collected_at or today_iso()

    bsky_handle = (handle if handle is not None else os.getenv("BLUESKY_HANDLE", "")).strip()
    bsky_pwd = (app_password if app_password is not None else os.getenv("BLUESKY_APP_PASSWORD", "")).strip()
    pds_url = os.getenv("BLUESKY_PDS_URL", BSKY_DEFAULT_PDS).strip() or BSKY_DEFAULT_PDS

    if not bsky_handle or not bsky_pwd:
        msg = "BLUESKY_HANDLE / BLUESKY_APP_PASSWORD absents — collecte Bluesky ignorée."
        logger.warning("[Bluesky] %s", msg)
        result.skipped = len(active_entities)
        result.notes = msg
        return result

    http = session if session is not None else requests.Session()
    sleep_sec = get_float_env("BLUESKY_SLEEP_SEC", 0.35)

    try:
        access_jwt, pds_endpoint = _create_session(
            http, handle=bsky_handle, app_password=bsky_pwd, pds_url=pds_url
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("[Bluesky] Authentification impossible : %s", exc)
        result.failed = len(active_entities)
        result.notes = str(exc)
        return result

    since_iso = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    for idx, entity in enumerate(active_entities):
        query = (entity.trends_query or entity.name or "").strip()
        if not query:
            result.skipped += 1
            continue

        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            entity_id=entity.entity_id,
            platform="bluesky",
            db_path=db_path,
        ):
            logger.info("[Bluesky] %s déjà collecté le %s — ignoré.", entity.entity_id, ts)
            result.skipped += 1
            continue

        result.processed += 1
        try:
            posts_7d, likes_7d, reposts_7d, engagement_7d = _search_posts_7d(
                http,
                query=query,
                access_jwt=access_jwt,
                pds_endpoint=pds_endpoint,
                since_iso=since_iso,
            )
            rows = [
                (ts, entity.entity_id, "bluesky", "posts_7d", float(posts_7d)),
                (ts, entity.entity_id, "bluesky", "likes_7d", float(likes_7d)),
                (ts, entity.entity_id, "bluesky", "reposts_7d", float(reposts_7d)),
                (ts, entity.entity_id, "bluesky", "engagement_7d", float(engagement_7d)),
            ]
            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[Bluesky] %s -> posts_7d=%d, likes=%d, reposts=%d%s",
                entity.entity_id,
                posts_7d,
                likes_7d,
                reposts_7d,
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            logger.error("[Bluesky] Erreur sur %s : %s", entity.entity_id, exc)

        if idx < len(active_entities) - 1:
            sleep_fn(sleep_sec)

    return result
