"""Collecteur Presse française : flux RSS directs des journaux + Google News RSS."""

from __future__ import annotations

import csv
import email.utils
import logging
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Sequence

import requests

from common.types import CollectionResult
from suivipoliti.src.config import DB_PATH, PRESS_FEEDS_CSV_PATH, get_float_env, today_iso
from suivipoliti.src.db import (
    Entity,
    attention_snapshot_exists,
    get_active_entities,
    get_press_counts_since,
    insert_attention_snapshots_bulk,
    insert_press_articles_and_mentions,
    url_to_hash,
)

logger = logging.getLogger("suivipoliti.press")

USER_AGENT = "SuiviPoliti/1.0 (+https://github.com/ROROXOR/SuiviLuby)"
_HTML_TAG_RE = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class PressFeed:
    source_id: str
    name: str
    rss_url: str


def load_press_feeds(csv_path: Path | str = PRESS_FEEDS_CSV_PATH) -> list[PressFeed]:
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Fichier flux presse introuvable : {path}")
    feeds: list[PressFeed] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            sid = (row.get("source_id") or "").strip()
            url = (row.get("rss_url") or "").strip()
            active = (row.get("active") or "1").strip() in {"1", "true", "True", "yes", "oui"}
            if not sid or sid.startswith("#") or not url or not active:
                continue
            feeds.append(PressFeed(source_id=sid, name=(row.get("name") or sid).strip(), rss_url=url))
    return feeds


def _compile_entity_patterns(entities: Sequence[Entity]) -> list[tuple[str, list[re.Pattern[str]]]]:
    """Compile les regex d'alias par entité (sigles courts <= 3 lettres en casse stricte)."""
    compiled: list[tuple[str, list[re.Pattern[str]]]] = []
    for entity in entities:
        raw_aliases = entity.aliases or entity.name
        aliases = [a.strip() for a in raw_aliases.split("|") if a.strip()]
        patterns: list[re.Pattern[str]] = []
        for alias in aliases:
            # Les sigles courts (RN, PS, LR, LFI, PCF, UPR) exigent la casse exacte pour éviter les faux positifs
            flags = 0 if (len(alias) <= 3 and alias.isupper()) else re.IGNORECASE
            patterns.append(re.compile(rf"(?<!\w){re.escape(alias)}(?!\w)", flags))
        compiled.append((entity.entity_id, patterns))
    return compiled


def match_entities_in_text(
    text: str,
    compiled_patterns: Sequence[tuple[str, list[re.Pattern[str]]]],
) -> list[str]:
    clean = _HTML_TAG_RE.sub(" ", text or "")
    matched: list[str] = []
    for entity_id, patterns in compiled_patterns:
        if any(p.search(clean) for p in patterns):
            matched.append(entity_id)
    return matched


def _parse_pub_date(raw: str | None, fallback_iso: str) -> str:
    if not raw or not raw.strip():
        return fallback_iso
    text = raw.strip()
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).date().isoformat()
    except Exception:  # noqa: BLE001
        pass
    # Format ISO 8601 (Atom)
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return fallback_iso


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_rss_items(xml_bytes: bytes | str, fallback_date: str) -> list[dict[str, str]]:
    """Parse un flux RSS 2.0 ou Atom via xml.etree.ElementTree (stdlib)."""
    root = ET.fromstring(xml_bytes)
    items: list[dict[str, str]] = []

    for elem in root.iter():
        lname = _local_name(elem.tag)
        if lname not in {"item", "entry"}:
            continue
        title = ""
        link = ""
        desc = ""
        pub = ""
        source = ""
        for child in elem:
            cname = _local_name(child.tag)
            ctext = (child.text or "").strip()
            if cname == "title" and not title:
                title = ctext
            elif cname == "link" and not link:
                link = ctext or (child.attrib.get("href") or "").strip()
            elif cname in {"description", "summary", "content"} and not desc:
                desc = ctext
            elif cname in {"pubDate", "published", "updated", "date"} and not pub:
                pub = ctext
            elif cname == "source" and not source:
                source = ctext

        if title and link:
            items.append(
                {
                    "title": title,
                    "link": link,
                    "description": desc,
                    "published_at": _parse_pub_date(pub, fallback_date),
                    "source": source,
                }
            )
    return items


def collect_press_rss(
    *,
    db_path: Path | str = DB_PATH,
    entities: Sequence[Entity] | None = None,
    feeds_csv_path: Path | str = PRESS_FEEDS_CSV_PATH,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    lookback_days: int = 7,
) -> CollectionResult:
    """Collecte les flux RSS directs des journaux français, déduplique et agrège sur 7j."""
    result = CollectionResult(source="press_rss")
    active_entities = list(entities) if entities is not None else get_active_entities(db_path)
    ts = collected_at or today_iso()
    feeds = load_press_feeds(feeds_csv_path)
    patterns = _compile_entity_patterns(active_entities)

    http = session if session is not None else requests.Session()
    sleep_sec = get_float_env("PRESS_RSS_SLEEP_SEC", 0.5)

    articles_to_insert: list[tuple[str, str, str, str, str, str, str]] = []
    mentions_to_insert: list[tuple[str, str]] = []

    for idx, feed in enumerate(feeds):
        result.processed += 1
        try:
            resp = http.get(feed.rss_url, headers={"User-Agent": USER_AGENT}, timeout=15)
            resp.raise_for_status()
            parsed = parse_rss_items(resp.content, fallback_date=ts)
            feed_mentions = 0
            for item in parsed:
                text = f"{item['title']} {item['description']}"
                matched_ids = match_entities_in_text(text, patterns)
                if not matched_ids:
                    continue
                uhash = url_to_hash(item["link"])
                articles_to_insert.append(
                    (uhash, item["link"], feed.source_id, feed.name, item["title"], item["published_at"], ts)
                )
                for eid in matched_ids:
                    mentions_to_insert.append((uhash, eid))
                    feed_mentions += 1

            result.succeeded += 1
            logger.info("[Presse RSS] %s -> %d articles lus, %d mentions", feed.name, len(parsed), feed_mentions)
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            logger.error("[Presse RSS] Erreur sur %s (%s) : %s", feed.name, feed.rss_url, exc)

        if idx < len(feeds) - 1:
            sleep_fn(sleep_sec)

    if not dry_run:
        new_articles, new_mentions = insert_press_articles_and_mentions(
            articles_to_insert, mentions_to_insert, db_path=db_path
        )
        since_iso = (date.fromisoformat(ts) - timedelta(days=lookback_days - 1)).isoformat()
        counts = get_press_counts_since(since_iso, db_path=db_path)

        snap_rows: list[tuple[str, str, str, str, float | None]] = []
        for entity in active_entities:
            if skip_existing and attention_snapshot_exists(
                collected_at=ts,
                entity_id=entity.entity_id,
                platform="press_rss",
                db_path=db_path,
            ):
                continue
            m_count, s_count = counts.get(entity.entity_id, (0, 0))
            snap_rows.append((ts, entity.entity_id, "press_rss", "mentions_7d", float(m_count)))
            snap_rows.append((ts, entity.entity_id, "press_rss", "sources_7d", float(s_count)))

        inserted_snaps = insert_attention_snapshots_bulk(snap_rows, db_path=db_path)
        result.rows_inserted = new_articles + inserted_snaps
        result.notes = f"{new_articles} nouveaux articles, {new_mentions} mentions"
    else:
        result.notes = f"{len(articles_to_insert)} articles matchés (dry-run)"

    return result


def collect_gnews_rss(
    *,
    db_path: Path | str = DB_PATH,
    entities: Sequence[Entity] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionResult:
    """Collecte hebdomadaire complémentaire via Google News RSS (fenêtre 7 jours, FR)."""
    result = CollectionResult(source="gnews")
    active_entities = list(entities) if entities is not None else get_active_entities(db_path)
    ts = collected_at or today_iso()

    http = session if session is not None else requests.Session()
    sleep_sec = get_float_env("GNEWS_SLEEP_SEC", 2.0)

    for idx, entity in enumerate(active_entities):
        query = (entity.gnews_query or entity.name or "").strip()
        if not query:
            result.skipped += 1
            continue

        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            entity_id=entity.entity_id,
            platform="gnews",
            db_path=db_path,
        ):
            logger.info("[GNews] %s déjà collecté le %s — ignoré.", entity.entity_id, ts)
            result.skipped += 1
            continue

        result.processed += 1
        try:
            encoded_q = urllib.parse.quote(f"{query} when:7d")
            url = f"https://news.google.com/rss/search?q={encoded_q}&hl=fr&gl=FR&ceid=FR:fr"
            resp = http.get(url, headers={"User-Agent": USER_AGENT}, timeout=15)
            resp.raise_for_status()
            items = parse_rss_items(resp.content, fallback_date=ts)
            sources = {it["source"].strip() for it in items if it.get("source")}

            rows = [
                (ts, entity.entity_id, "gnews", "articles_7d", float(len(items))),
                (ts, entity.entity_id, "gnews", "sources_7d", float(len(sources))),
            ]
            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[GNews] %s -> articles_7d=%d, sources_7d=%d%s",
                entity.entity_id,
                len(items),
                len(sources),
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            logger.error("[GNews] Erreur sur %s : %s", entity.entity_id, exc)

        if idx < len(active_entities) - 1:
            sleep_fn(sleep_sec)

    return result
