"""Collecteur Wikipédia Pageviews FR (API REST Wikimedia officielle, gratuit sans clé)."""

from __future__ import annotations

import logging
import time
import urllib.parse
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Sequence

import requests

from common.types import CollectionResult
from suivipoliti.src.config import DB_PATH, get_float_env, today_iso
from suivipoliti.src.db import (
    Entity,
    attention_snapshot_exists,
    get_active_entities,
    insert_attention_snapshots_bulk,
)

logger = logging.getLogger("suivipoliti.wikipedia")

WIKIMEDIA_USER_AGENT = "SuiviPoliti/1.0 (https://github.com/ROROXOR/SuiviLuby)"
WIKIMEDIA_BASE_URL = (
    "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
    "fr.wikipedia/all-access/user/{article}/daily/{start}/{end}"
)


def _fetch_pageviews_7d(
    session: requests.Session,
    article_title: str,
    *,
    end_date: date,
    lookback_days: int = 7,
) -> tuple[int, int]:
    """Retourne (views_7d, peak_day_views_7d) sur les N derniers jours complets."""
    start_dt = end_date - timedelta(days=lookback_days - 1)
    encoded = urllib.parse.quote(article_title.replace(" ", "_"), safe="")
    url = WIKIMEDIA_BASE_URL.format(
        article=encoded,
        start=start_dt.strftime("%Y%m%d"),
        end=end_date.strftime("%Y%m%d"),
    )
    resp = session.get(url, headers={"User-Agent": WIKIMEDIA_USER_AGENT}, timeout=15)
    if resp.status_code == 404:
        logger.warning("[Wikipedia] Article introuvable (404) : %s", article_title)
        return 0, 0
    resp.raise_for_status()
    payload = resp.json()
    items = payload.get("items") or []
    daily_views = [int(entry.get("views") or 0) for entry in items]
    if not daily_views:
        return 0, 0
    return sum(daily_views), max(daily_views)


def collect_wikipedia(
    *,
    db_path: Path | str = DB_PATH,
    entities: Sequence[Entity] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    lookback_days: int = 7,
) -> CollectionResult:
    """Collecte views_7d et peak_day_views_7d sur fr.wikipedia.org."""
    result = CollectionResult(source="wikipedia")
    active_entities = list(entities) if entities is not None else get_active_entities(db_path)
    ts = collected_at or today_iso()
    # On prend jusqu'à J-1 (dernier jour complet disponible côté Wikimedia)
    end_date = date.fromisoformat(ts) - timedelta(days=1)

    http = session if session is not None else requests.Session()
    sleep_sec = get_float_env("WIKIPEDIA_SLEEP_SEC", 0.2)

    for idx, entity in enumerate(active_entities):
        if not entity.wikipedia_title:
            result.skipped += 1
            continue

        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            entity_id=entity.entity_id,
            platform="wikipedia",
            db_path=db_path,
        ):
            logger.info("[Wikipedia] %s déjà collecté le %s — ignoré.", entity.entity_id, ts)
            result.skipped += 1
            continue

        result.processed += 1
        try:
            views_7d, peak_day = _fetch_pageviews_7d(
                http,
                entity.wikipedia_title,
                end_date=end_date,
                lookback_days=lookback_days,
            )
            rows = [
                (ts, entity.entity_id, "wikipedia", "views_7d", float(views_7d)),
                (ts, entity.entity_id, "wikipedia", "peak_day_views_7d", float(peak_day)),
            ]
            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[Wikipedia] %s -> views_7d=%d, peak_day=%d%s",
                entity.entity_id,
                views_7d,
                peak_day,
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            logger.error("[Wikipedia] Erreur sur %s : %s", entity.entity_id, exc)

        if idx < len(active_entities) - 1:
            sleep_fn(sleep_sec)

    return result
