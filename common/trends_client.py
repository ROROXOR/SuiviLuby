"""Client Google Trends partagé (pytrends + backoff 429)."""

from __future__ import annotations

import logging
import random
from typing import Any, Callable

logger = logging.getLogger("common.trends")


def create_pytrends_client(hl: str, tz: int) -> Any:
    try:
        from pytrends.request import TrendReq
    except ImportError as exc:
        raise RuntimeError(
            "Le paquet 'pytrends' n'est pas installé. Exécute : pip install -r requirements.txt"
        ) from exc
    # Ne pas passer retries/backoff_factor : pytrends utilise method_whitelist (retiré dans urllib3>=2)
    return TrendReq(hl=hl, tz=tz, timeout=(10, 25))


def extract_recent_average(df: Any, column: str, window_days: int = 7) -> float | None:
    """Calcule la moyenne des N derniers jours disponibles sur une série Google Trends."""
    if df is None or getattr(df, "empty", True) or column not in df.columns:
        return None
    series = df[column].dropna()
    if series.empty:
        return None
    tail = series.tail(window_days)
    if tail.empty:
        return None
    return round(float(tail.mean()), 2)


def fetch_queries_with_retry(
    client: Any,
    queries: list[str],
    *,
    label: str,
    timeframe: str,
    geo: str,
    max_retries: int,
    sleep_fn: Callable[[float], None],
) -> Any:
    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            client.build_payload(queries, cat=0, timeframe=timeframe, geo=geo, gprop="")
            return client.interest_over_time()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            msg = str(exc).lower()
            is_rate_limit = (
                "429" in msg
                or "too many" in msg
                or "toomanyrequests" in exc.__class__.__name__.lower()
            )
            if is_rate_limit and attempt < max_retries:
                backoff = (2 ** attempt) * 15.0 + random.uniform(2.0, 6.0)
                logger.warning(
                    "Google Trends 429 sur %s (tentative %d/%d) — pause %.1fs",
                    label,
                    attempt,
                    max_retries,
                    backoff,
                )
                sleep_fn(backoff)
                continue
            break

    raise RuntimeError(f"Échec Google Trends pour {label}: {last_error}") from last_error
