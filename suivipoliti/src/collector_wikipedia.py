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
    get_existing_metric_dates,
    insert_attention_snapshots_bulk,
)

logger = logging.getLogger("suivipoliti.wikipedia")

WIKIMEDIA_USER_AGENT = "SuiviPoliti/1.0 (https://github.com/ROROXOR/SuiviLuby)"
WIKIMEDIA_BASE_URL = (
    "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
    "fr.wikipedia/all-access/user/{article}/daily/{start}/{end}"
)


def _parse_wikimedia_day(raw_ts: object) -> str | None:
    """Convertit un timestamp Wikimedia 'YYYYMMDD00' en 'YYYY-MM-DD'."""
    if not raw_ts:
        return None
    s = str(raw_ts).strip()
    if len(s) >= 8 and s[:8].isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return None


def _fetch_pageviews(
    session: requests.Session,
    article_title: str,
    *,
    end_date: date,
    lookback_days: int = 7,
    history_days: int = 14,
) -> tuple[int, int, list[tuple[str, int]]]:
    """Retourne (views_7d, peak_day_views_7d, [(day_iso, daily_views), ...])."""
    fetch_days = max(lookback_days, history_days)
    start_dt = end_date - timedelta(days=fetch_days - 1)
    encoded = urllib.parse.quote(article_title.replace(" ", "_"), safe="")
    url = WIKIMEDIA_BASE_URL.format(
        article=encoded,
        start=start_dt.strftime("%Y%m%d"),
        end=end_date.strftime("%Y%m%d"),
    )
    resp = session.get(url, headers={"User-Agent": WIKIMEDIA_USER_AGENT}, timeout=15)
    if resp.status_code == 404:
        logger.warning("[Wikipedia] Article introuvable (404) : %s", article_title)
        return 0, 0, []
    resp.raise_for_status()
    payload = resp.json()
    items = payload.get("items") or []
    if not items:
        return 0, 0, []

    daily_series: list[tuple[str, int]] = []
    all_views: list[int] = []
    for entry in items:
        views = int(entry.get("views") or 0)
        all_views.append(views)
        day_iso = _parse_wikimedia_day(entry.get("timestamp"))
        if day_iso:
            daily_series.append((day_iso, views))

    recent_views = all_views[-lookback_days:]
    return sum(recent_views), max(recent_views), daily_series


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
    history_days: int = 14,
) -> CollectionResult:
    """Collecte views_7d, peak_day_views_7d et l'historique journalier daily_views sur fr.wikipedia.org."""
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
            metric_name="views_7d",
            db_path=db_path,
        ):
            logger.info("[Wikipedia] %s déjà collecté le %s — ignoré.", entity.entity_id, ts)
            result.skipped += 1
            continue

        result.processed += 1
        try:
            views_7d, peak_day, daily_series = _fetch_pageviews(
                http,
                entity.wikipedia_title,
                end_date=end_date,
                lookback_days=lookback_days,
                history_days=history_days,
            )
            rows: list[tuple[str, str, str, str, float | None]] = [
                (ts, entity.entity_id, "wikipedia", "views_7d", float(views_7d)),
                (ts, entity.entity_id, "wikipedia", "peak_day_views_7d", float(peak_day)),
            ]

            if daily_series:
                existing_days = get_existing_metric_dates(
                    entity_id=entity.entity_id,
                    platform="wikipedia",
                    metric_name="daily_views",
                    db_path=db_path,
                )
                for day_iso, day_views in daily_series:
                    if day_iso not in existing_days:
                        rows.append((day_iso, entity.entity_id, "wikipedia", "daily_views", float(day_views)))

            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[Wikipedia] %s -> views_7d=%d, peak_day=%d, +%d jours%s",
                entity.entity_id,
                views_7d,
                peak_day,
                max(0, len(rows) - 2),
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            logger.error("[Wikipedia] Erreur sur %s : %s", entity.entity_id, exc)

        if idx < len(active_entities) - 1:
            sleep_fn(sleep_sec)

    return result
