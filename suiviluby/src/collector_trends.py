"""Collecteur Google Trends via pytrends (paires culture/finance + ancre inter-marchés)."""

from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from common.trends_client import (
    create_pytrends_client as _create_pytrends_client,
    extract_recent_average as _extract_recent_average,
    fetch_queries_with_retry as _fetch_queries_with_retry,
)
from common.types import CollectionResult
from suiviluby.src.config import DB_PATH, get_float_env, today_iso
from suiviluby.src.db import (
    Item,
    attention_snapshot_exists,
    get_active_items,
    insert_attention_snapshots_bulk,
    insert_market_trends_bulk,
    market_trends_exist_for_date,
)

logger = logging.getLogger("suiviluby.trends")

# Requête unique à 5 termes (limite Google Trends) pour comparer la part de voix réelle des 5 marchés
DEFAULT_MARKET_ANCHOR_QUERIES: dict[str, str] = {
    "sneakers": "Sneakers",
    "pokemon": "Pokemon TCG",
    "magic": "Magic the Gathering",
    "one_piece": "One Piece TCG",
    "labubu": "Labubu",
}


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

    df = _fetch_queries_with_retry(
        client,
        queries,
        label=item.item_id,
        timeframe=timeframe,
        geo=geo,
        max_retries=max_retries,
        sleep_fn=sleep_fn,
    )
    if df is None or getattr(df, "empty", True):
        return (
            0.0 if item.trend_query_culture else None,
            0.0 if item.trend_query_finance else None,
        )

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


def collect_market_anchor_trends(
    *,
    client: Any,
    db_path: Path | str = DB_PATH,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    timeframe: str = "today 3-m",
    geo: str = "",
    anchor_queries: Mapping[str, str] = DEFAULT_MARKET_ANCHOR_QUERIES,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    """Compare les 5 catégories en 1 seul appel Google Trends (échelle commune 0–100)."""
    ts = collected_at or today_iso()
    if skip_existing and market_trends_exist_for_date(ts, db_path=db_path):
        logger.info("[Trends/Marchés] Ancre inter-marchés déjà collectée le %s — ignorée.", ts)
        return 0

    pairs = list(anchor_queries.items())[:5]
    if not pairs:
        return 0

    queries = [q for _, q in pairs]
    df = _fetch_queries_with_retry(
        client,
        queries,
        label="market_anchor_5cat",
        timeframe=timeframe,
        geo=geo,
        max_retries=3,
        sleep_fn=sleep_fn,
    )

    rows: list[tuple[str, str, str, float | None]] = []
    for category, query in pairs:
        score = _extract_recent_average(df, query) if df is not None and not getattr(df, "empty", True) else 0.0
        rows.append((ts, category, query, score if score is not None else 0.0))

    if not dry_run and rows:
        inserted = insert_market_trends_bulk(rows, db_path=db_path)
    else:
        inserted = 0

    summary = ", ".join(f"{cat}={val}" for _, cat, _, val in rows)
    logger.info("[Trends/Marchés] Part de voix 5 catégories : %s%s", summary, " (dry-run)" if dry_run else "")
    return inserted


def collect_trends(
    *,
    db_path: Path | str = DB_PATH,
    items: Sequence[Item] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    include_market_anchor: bool = True,
    client: Any | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionResult:
    """Collecte les scores Google Trends (culture & finance) + l'ancre inter-marchés."""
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

    # 1. Ancre inter-marchés (1 seul appel pour les 5 catégories)
    if include_market_anchor:
        try:
            anchor_rows = collect_market_anchor_trends(
                client=trends_client,
                db_path=db_path,
                collected_at=ts,
                dry_run=dry_run,
                skip_existing=skip_existing,
                timeframe=timeframe,
                geo=geo,
                sleep_fn=sleep_fn,
            )
            result.rows_inserted += anchor_rows
            if anchor_rows > 0 and active_items:
                sleep_fn(random.uniform(sleep_min, sleep_max))
        except Exception as exc:  # noqa: BLE001
            logger.error("[Trends/Marchés] Erreur ancre inter-marchés : %s", exc)

    # 2. Paires culture/finance par item
    for index, item in enumerate(active_items):
        if not item.trend_query_culture and not item.trend_query_finance:
            result.skipped += 1
            continue

        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            item_id=item.item_id,
            platform="google_trends",
            db_path=db_path,
        ):
            logger.info("[Trends] %s déjà collecté le %s — ignoré.", item.item_id, ts)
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

        if index < len(active_items) - 1:
            sleep_fn(random.uniform(sleep_min, sleep_max))

    return result
