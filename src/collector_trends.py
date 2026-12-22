"""Collecteur Google Trends via pytrends (fenêtre 3 mois, paires culture/finance)."""

from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from src.config import DB_PATH, get_float_env, today_iso
from src.db import Item, get_active_items, insert_attention_snapshots_bulk

logger = logging.getLogger("suiviluby.trends")


@dataclass
class CollectionResult:
    source: str
    processed: int = 0
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    rows_inserted: int = 0
    notes: str = ""


def _create_pytrends_client(hl: str, tz: int) -> Any:
    try:
        from pytrends.request import TrendReq
    except ImportError as exc:
        raise RuntimeError(
            "Le paquet 'pytrends' n'est pas installé. Exécute : pip install -r requirements.txt"
        ) from exc
    return TrendReq(hl=hl, tz=tz, timeout=(10, 25), retries=2, backoff_factor=0.5)


def _extract_recent_average(df: Any, column: str, window_days: int = 7) -> float | None:
    """Calcule la moyenne des 7 derniers jours disponibles sur une série Google Trends."""
    if df is None or getattr(df, "empty", True) or column not in df.columns:
        return None
    series = df[column].dropna()
    if series.empty:
        return None

    # Sur une fenêtre 'today 3-m', pytrends renvoie normalement une granularité journalière.
    tail = series.tail(window_days)
    if tail.empty:
        return None
    return round(float(tail.mean()), 2)


def _fetch_item_trends(
    client: Any,
    item: Item,
    *,
    timeframe: str,
    geo: str,
    max_retries: int,
    sleep_fn: Callable[[float], None],
) -> tuple[float | None, float | None]:
    """Envoie culture + finance dans le même appel pour partager l'échelle 0-100."""
    queries: list[str] = []
    if item.trend_query_culture:
        queries.append(item.trend_query_culture)
    if item.trend_query_finance and item.trend_query_finance not in queries:
        queries.append(item.trend_query_finance)

    if not queries:
        return None, None

    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            client.build_payload(queries, cat=0, timeframe=timeframe, geo=geo, gprop="")
            df = client.interest_over_time()
            if df is None or getattr(df, "empty", True):
                return 0.0 if item.trend_query_culture else None, 0.0 if item.trend_query_finance else None

            score_culture = (
                _extract_recent_average(df, item.trend_query_culture)
                if item.trend_query_culture
                else None
            )
            score_finance = (
                _extract_recent_average(df, item.trend_query_finance)
                if item.trend_query_finance
                else None
            )
            return score_culture, score_finance
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            msg = str(exc).lower()
            is_rate_limit = "429" in msg or "too many" in msg or "toomanyrequests" in exc.__class__.__name__.lower()
            if is_rate_limit and attempt < max_retries:
                backoff = (2 ** attempt) * 15.0 + random.uniform(2.0, 6.0)
                logger.warning(
                    "Google Trends 429 sur %s (tentative %d/%d) — pause %.1fs",
                    item.item_id,
                    attempt,
                    max_retries,
                    backoff,
                )
                sleep_fn(backoff)
                continue
            break

    raise RuntimeError(f"Échec Google Trends pour {item.item_id}: {last_error}") from last_error


def collect_trends(
    *,
    db_path: Path | str = DB_PATH,
    items: Sequence[Item] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    client: Any | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionResult:
    """Collecte les scores Google Trends (culture & finance) pour les items actifs."""
    result = CollectionResult(source="google_trends")
    active_items = list(items) if items is not None else get_active_items(db_path)
    ts = collected_at or today_iso()

    hl = os.getenv("TRENDS_HL", "fr-FR")
    tz = int(os.getenv("TRENDS_TZ", "60"))
    geo = os.getenv("TRENDS_GEO", "")
    timeframe = os.getenv("TRENDS_TIMEFRAME", "today 3-m")
    sleep_min = get_float_env("TRENDS_SLEEP_MIN", 5.0)
    sleep_max = max(sleep_min, get_float_env("TRENDS_SLEEP_MAX", 12.0))

    try:
        trends_client = client if client is not None else _create_pytrends_client(hl=hl, tz=tz)
    except Exception as exc:  # noqa: BLE001
        logger.error("Impossible d'initialiser pytrends : %s", exc)
        result.notes = str(exc)
        return result

    for index, item in enumerate(active_items):
        if not item.trend_query_culture and not item.trend_query_finance:
            result.skipped += 1
            continue

        result.processed += 1
        try:
            score_culture, score_finance = _fetch_item_trends(
                trends_client,
                item,
                timeframe=timeframe,
                geo=geo,
                max_retries=3,
                sleep_fn=sleep_fn,
            )

            rows: list[tuple[str, str, str, str, float | None]] = []
            if score_culture is not None:
                rows.append((ts, item.item_id, "google_trends", "score_culture", score_culture))
            if score_finance is not None:
                rows.append((ts, item.item_id, "google_trends", "score_finance", score_finance))

            if not dry_run and rows:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

            result.succeeded += 1
            logger.info(
                "[Trends] %s -> culture=%s, finance=%s%s",
                item.item_id,
                score_culture,
                score_finance,
                " (dry-run)" if dry_run else "",
            )
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            logger.error("[Trends] Erreur sur %s : %s", item.item_id, exc)

        # Pause aléatoire anti-429 entre deux items
        if index < len(active_items) - 1:
            delay = random.uniform(sleep_min, sleep_max)
            sleep_fn(delay)

    return result
