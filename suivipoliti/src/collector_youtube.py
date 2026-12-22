"""Collecteur YouTube Data API v3 France (nouvelles vidéos & vues 7j)."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from common.types import CollectionResult
from common.youtube_client import create_youtube_client, fetch_youtube_stats
from suivipoliti.src.config import DB_PATH, today_iso
from suivipoliti.src.db import (
    Entity,
    attention_snapshot_exists,
    get_active_entities,
    insert_attention_snapshots_bulk,
)

logger = logging.getLogger("suivipoliti.youtube")


def collect_youtube_fr(
    *,
    db_path: Path | str = DB_PATH,
    entities: Sequence[Entity] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    api_key: str | None = None,
    client: Any | None = None,
    lookback_days: int = 7,
) -> CollectionResult:
    """Collecte new_videos_7d et views_7d en France (regionCode=FR, relevanceLanguage=fr)."""
    result = CollectionResult(source="youtube")
    active_entities = list(entities) if entities is not None else get_active_entities(db_path)
    ts = collected_at or today_iso()

    key = api_key if api_key is not None else os.getenv("YOUTUBE_API_KEY", "").strip()
    if client is None and not key:
        msg = "YOUTUBE_API_KEY absente dans config/.env — collecte YouTube ignorée."
        logger.warning("[YouTube FR] %s", msg)
        result.skipped = len(active_entities)
        result.notes = msg
        return result

    try:
        yt_client = client if client is not None else create_youtube_client(key)
    except Exception as exc:  # noqa: BLE001
        logger.error("[YouTube FR] Impossible d'initialiser le client API : %s", exc)
        result.notes = str(exc)
        return result

    published_after = (
        datetime.now(timezone.utc) - timedelta(days=lookback_days)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    total_quota = 0
    for entity in active_entities:
        if not entity.youtube_query:
            result.skipped += 1
            continue

        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            entity_id=entity.entity_id,
            platform="youtube",
            db_path=db_path,
        ):
            logger.info("[YouTube FR] %s déjà collecté le %s — ignoré.", entity.entity_id, ts)
            result.skipped += 1
            continue

        result.processed += 1
        try:
            new_videos, views, quota_used = fetch_youtube_stats(
                yt_client,
                query=entity.youtube_query,
                published_after_iso=published_after,
                region_code="FR",
                relevance_language="fr",
            )
            total_quota += quota_used

            rows = [
                (ts, entity.entity_id, "youtube", "new_videos_7d", float(new_videos)),
                (ts, entity.entity_id, "youtube", "views_7d", float(views)),
            ]
            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[YouTube FR] %s -> videos_7d=%d, views_7d=%d%s",
                entity.entity_id,
                new_videos,
                views,
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            err_msg = str(exc)
            logger.error("[YouTube FR] Erreur sur %s : %s", entity.entity_id, err_msg)
            if "quotaExceeded" in err_msg:
                logger.warning("[YouTube FR] Quota quotidien atteint — arrêt anticipé.")
                result.notes = "Quota quotidien YouTube atteint"
                break

    logger.info("[YouTube FR] Quota estimé consommé : ~%d unités / 10 000.", total_quota)
    if not result.notes:
        result.notes = f"~{total_quota} unités quota"
    return result
