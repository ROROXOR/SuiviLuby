"""Collecteur Google Trends France (geo=FR) normalisé multi-entités via terme pivot."""

from __future__ import annotations

import logging
import os
import random
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Sequence

from common.trends_client import (
    create_pytrends_client,
    extract_recent_average,
    fetch_queries_with_retry,
)
from common.types import CollectionResult
from suivipoliti.src.config import DB_PATH, get_float_env, today_iso
from suivipoliti.src.db import (
    Entity,
    attention_snapshot_exists,
    get_active_entities,
    insert_attention_snapshots_bulk,
)

logger = logging.getLogger("suivipoliti.trends")

DEFAULT_PIVOT_QUERY = "Assemblée nationale"


def collect_trends_fr(
    *,
    db_path: Path | str = DB_PATH,
    entities: Sequence[Entity] | None = None,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    client: Any | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    pivot_query: str | None = None,
) -> CollectionResult:
    """Collecte Google Trends en France (geo=FR) par lots de 4 + 1 terme pivot commun."""
    result = CollectionResult(source="google_trends")
    active_entities = list(entities) if entities is not None else get_active_entities(db_path)
    ts = collected_at or today_iso()

    hl = os.getenv("TRENDS_HL", "fr-FR")
    tz = int(os.getenv("TRENDS_TZ", "60"))
    geo = os.getenv("POLITI_TRENDS_GEO", "FR")
    timeframe = os.getenv("TRENDS_TIMEFRAME", "today 3-m")
    pivot = (pivot_query or os.getenv("POLITI_TRENDS_PIVOT", DEFAULT_PIVOT_QUERY)).strip()
    sleep_min = get_float_env("TRENDS_SLEEP_MIN", 5.0)
    sleep_max = max(sleep_min, get_float_env("TRENDS_SLEEP_MAX", 12.0))

    try:
        trends_client = client if client is not None else create_pytrends_client(hl=hl, tz=tz)
    except Exception as exc:  # noqa: BLE001
        logger.error("Impossible d'initialiser pytrends : %s", exc)
        result.notes = str(exc)
        return result

    by_category: dict[str, list[Entity]] = defaultdict(list)
    for entity in active_entities:
        if not entity.trends_query:
            result.skipped += 1
            continue
        if skip_existing and attention_snapshot_exists(
            collected_at=ts,
            entity_id=entity.entity_id,
            platform="google_trends",
            db_path=db_path,
        ):
            logger.info("[Trends FR] %s déjà collecté le %s — ignoré.", entity.entity_id, ts)
            result.skipped += 1
            continue
        by_category[entity.category].append(entity)

    batch_count = 0
    for category, cat_entities in by_category.items():
        ratios: dict[str, float] = {}
        # Lots de 4 entités + 1 pivot = 5 termes (limite API Google Trends)
        for start in range(0, len(cat_entities), 4):
            batch = cat_entities[start : start + 4]
            queries = [pivot] + [e.trends_query for e in batch if e.trends_query and e.trends_query != pivot]
            batch_count += 1
            result.processed += len(batch)

            try:
                df = fetch_queries_with_retry(
                    trends_client,
                    queries,
                    label=f"{category}_batch_{start // 4 + 1}",
                    timeframe=timeframe,
                    geo=geo,
                    max_retries=3,
                    sleep_fn=sleep_fn,
                )
                pivot_avg = extract_recent_average(df, pivot) or 0.0
                # shortcut: si le pivot tombe à 0, fallback à 1.0 pour éviter la division par zéro (changer POLITI_TRENDS_PIVOT si récurrent)
                denom = pivot_avg if pivot_avg > 0 else 1.0
                if pivot_avg <= 0:
                    logger.warning("[Trends FR] Terme pivot '%s' à 0 sur %s — fallback denom=1.0", pivot, category)

                for entity in batch:
                    assert entity.trends_query is not None
                    raw_val = extract_recent_average(df, entity.trends_query) or 0.0
                    ratios[entity.entity_id] = round(raw_val / denom, 4)
                    result.succeeded += 1
            except Exception as exc:  # noqa: BLE001
                result.failed += len(batch)
                logger.error("[Trends FR] Erreur lot %s : %s", category, exc)

            if start + 4 < len(cat_entities):
                sleep_fn(random.uniform(sleep_min, sleep_max))

        if ratios:
            max_ratio = max(ratios.values()) or 1.0
            rows: list[tuple[str, str, str, str, float | None]] = []
            for entity_id, ratio in ratios.items():
                norm_score = round((ratio / max_ratio) * 100.0, 2) if max_ratio > 0 else 0.0
                rows.append((ts, entity_id, "google_trends", "score_normalized_fr", norm_score))
                rows.append((ts, entity_id, "google_trends", "ratio_vs_pivot", ratio))
                logger.info(
                    "[Trends FR] %s -> score_norm=%.1f (ratio=%.3f)%s",
                    entity_id,
                    norm_score,
                    ratio,
                    " (dry-run)" if dry_run else "",
                )
            if not dry_run:
                result.rows_inserted += insert_attention_snapshots_bulk(rows, db_path=db_path)

        if batch_count > 0:
            sleep_fn(random.uniform(sleep_min, sleep_max))

    result.notes = f"geo={geo}, pivot='{pivot}'"
    return result
