"""Collecteur YouTube Data API v3 (nouvelles vidéos & vues sur 7 jours)."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from common.types import CollectionResult
from common.youtube_client import (
    create_youtube_client as _create_youtube_client,
    fetch_youtube_stats as _fetch_item_youtube_stats,
)
from suiviluby.src.config import DB_PATH, today_iso
from suiviluby.src.db import (
    Item,
    attention_snapshot_exists,
    get_active_items,
    insert_attention_snapshots_bulk,
)

logger = logging.getLogger("suiviluby.youtube")


def collect_youtube(
    *,
    db_path: Path | str = DB_PATH,
    items: Sequence[Item] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    api_key: str | None = None,
    client: Any | None = None,
    lookback_days: int = 7,
) -> CollectionResult:
    """Collecte new_videos_7d et views_7d via YouTube Data API v3."""
    result = CollectionResult(source="youtube")
    active_items = list(items) if items is not None else get_active_items(db_path)
    ts = collected_at or today_iso()

    key = api_key if api_key is not None else os.getenv("YOUTUBE_API_KEY", "").strip()
    if client is None and not key:
        msg = "YOUTUBE_API_KEY absente dans config/.env — collecte YouTube ignorée."
        logger.warning("[YouTube] %s", msg)
        result.skipped = len(active_items)
        result.notes = msg
        return result

    try:
        yt_client = client if client is not None else _create_youtube_client(key)
    except Exception as exc:  # noqa: BLE001
        logger.error("[YouTube] Impossible d'initialiser le client API : %s", exc)
        result.notes = str(exc)
        return result

    published_after = (
        datetime.now(timezone.utc) - timedelta(days=lookback_days)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    total_quota = 0
    for item in active_items:
        if not item.youtube_query:
            result.skipped += 1
            continue

        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            item_id=item.item_id,
            platform="youtube",
            db_path=db_path,
        ):
            logger.info("[YouTube] %s déjà collecté le %s — ignoré.", item.item_id, ts)
            result.skipped += 1
            continue

        result.processed += 1
        try:
            new_videos, views, quota_used = _fetch_item_youtube_stats(
                yt_client,
                query=item.youtube_query,
                published_after_iso=published_after,
            )
            total_quota += quota_used

            rows = [
                (ts, item.item_id, "youtube", "new_videos_7d", float(new_videos)),
                (ts, item.item_id, "youtube", "views_7d", float(views)),
            ]
            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[YouTube] %s -> videos_7d=%d, views_7d=%d%s",
                item.item_id,
                new_videos,
                views,
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            err_msg = str(exc)
            logger.error("[YouTube] Erreur sur %s : %s", item.item_id, err_msg)
            if "quotaExceeded" in err_msg:
                logger.warning("[YouTube] Quota quotidien atteint — arrêt anticipé du module YouTube.")
                result.notes = "Quota quotidien YouTube atteint"
                break

    logger.info("[YouTube] Quota estimé consommé : ~%d unités / 10 000.", total_quota)
    if not result.notes:
        result.notes = f"~{total_quota} unités quota"
    return result
