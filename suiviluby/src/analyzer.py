"""Calcul des indicateurs synthétiques (deltas, surchauffe, vélocité, divergence, base 100)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pandas as pd

from suiviluby.src.config import (
    CATEGORY_EXPORT_PATH,
    DB_PATH,
    HTML_REPORT_PATH,
    MARKET_TRENDS_EXPORT_PATH,
    WEEKLY_EXPORT_PATH,
)
from suiviluby.src.db import get_connection

logger = logging.getLogger("suiviluby.analyzer")


@dataclass
class AnalysisOutput:
    weekly_df: pd.DataFrame
    categories_base100_df: pd.DataFrame
    market_trends_df: pd.DataFrame
    weekly_csv_path: Path
    categories_csv_path: Path
    market_trends_csv_path: Path
    html_report_path: Path | None = None


def _load_tables(
    db_path: Path | str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    with get_connection(db_path) as conn:
        items_df = pd.read_sql_query("SELECT * FROM items WHERE active = 1 ORDER BY category, item_id", conn)
        prices_df = pd.read_sql_query(
            """
            SELECT p.*
            FROM price_snapshots p
            INNER JOIN (
                SELECT item_id, collected_at, MAX(id) AS max_id
                FROM price_snapshots
                WHERE price_value IS NOT NULL
                GROUP BY item_id, collected_at
            ) latest ON p.id = latest.max_id
            ORDER BY p.item_id, p.collected_at
            """,
            conn,
        )
        attention_df = pd.read_sql_query(
            """
            SELECT a.*
            FROM attention_snapshots a
            INNER JOIN (
                SELECT item_id, platform, metric_name, collected_at, MAX(id) AS max_id
                FROM attention_snapshots
                WHERE metric_value IS NOT NULL
                GROUP BY item_id, platform, metric_name, collected_at
            ) latest ON a.id = latest.max_id
            ORDER BY a.item_id, a.collected_at
            """,
            conn,
        )
        try:
            market_trends_df = pd.read_sql_query(
                """
                SELECT m.*
                FROM market_trends_snapshots m
                INNER JOIN (
                    SELECT category, collected_at, MAX(id) AS max_id
                    FROM market_trends_snapshots
                    WHERE score IS NOT NULL
                    GROUP BY category, collected_at
                ) latest ON m.id = latest.max_id
                ORDER BY m.collected_at, m.category
                """,
                conn,
            )
        except Exception:  # noqa: BLE001 — compatibilité anciennes bases SQLite
            market_trends_df = pd.DataFrame(columns=["id", "collected_at", "category", "query", "score"])

    if not prices_df.empty:
        prices_df["collected_dt"] = pd.to_datetime(prices_df["collected_at"])
    if not attention_df.empty:
        attention_df["collected_dt"] = pd.to_datetime(attention_df["collected_at"])

    return items_df, prices_df, attention_df, market_trends_df


def _value_near_offset(
    series_df: pd.DataFrame,
    value_col: str,
    target_days: int,
    min_age_days: int,
) -> float | None:
    """Retourne la valeur la plus proche de (latest_date - target_days) si l'historique suffit."""
    if series_df.empty or len(series_df) < 2:
        return None
    ordered = series_df.sort_values("collected_dt")
    latest_dt = ordered["collected_dt"].iloc[-1]
    older = ordered[ordered["collected_dt"] <= latest_dt - timedelta(days=min_age_days)]
    if older.empty:
        return None
    target_dt = latest_dt - timedelta(days=target_days)
    closest_idx = (older["collected_dt"] - target_dt).abs().idxmin()
    return float(older.loc[closest_idx, value_col])


def _pct_change(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    return round(((current - previous) / previous) * 100.0, 2)


def _metric_series(
    attention_df: pd.DataFrame,
    item_id: str,
    platform: str,
    metric_name: str,
) -> pd.DataFrame:
    if attention_df.empty:
        return pd.DataFrame(columns=["collected_dt", "metric_value"])
    subset = attention_df[
        (attention_df["item_id"] == item_id)
        & (attention_df["platform"] == platform)
        & (attention_df["metric_name"] == metric_name)
    ].sort_values("collected_dt")
    return subset


def _latest_metric(series_df: pd.DataFrame) -> float | None:
    if series_df.empty:
        return None
    return float(series_df["metric_value"].iloc[-1])


def _compute_content_velocity_4w(views_df: pd.DataFrame) -> float | None:
    """Calcule (views_7d semaine N - moyenne 4 semaines précédentes) / moyenne 4 semaines."""
    if views_df.empty or len(views_df) < 2:
        return None
    ordered = views_df.sort_values("collected_dt")
    current = float(ordered["metric_value"].iloc[-1])
    baseline_window = ordered["metric_value"].iloc[max(0, len(ordered) - 5) : -1]
    if baseline_window.empty:
        return None
    mean_4w = float(baseline_window.mean())
    if mean_4w <= 0:
        return None
    return round((current - mean_4w) / mean_4w, 4)


def _classify_divergence(
    *,
    price_vs_peak_pct: float | None,
    price_delta_30d_pct: float | None,
    attention_delta_4w_pct: float | None,
    content_velocity_4w: float | None,
    overheating_ratio: float | None,
) -> str:
    """Identifie les zones de retournement potentiel ou de surchauffe spéculative."""
    has_attention = attention_delta_4w_pct is not None or content_velocity_4w is not None
    if price_vs_peak_pct is None and not has_attention:
        return "DONNEES_INSUFFISANTES"

    attention_falling = (
        (attention_delta_4w_pct is not None and attention_delta_4w_pct <= -10.0)
        or (content_velocity_4w is not None and content_velocity_4w <= -0.15)
    )
    price_near_peak = price_vs_peak_pct is not None and price_vs_peak_pct >= -10.0

    if attention_falling and price_near_peak:
        return "RETOURNEMENT_POTENTIEL"

    if (
        overheating_ratio is not None
        and overheating_ratio >= 0.60
        and (price_delta_30d_pct is None or price_delta_30d_pct >= 5.0)
    ):
        return "SURCHAUFFE_SPECULATIVE"

    attention_rising = (
        (attention_delta_4w_pct is not None and attention_delta_4w_pct >= 10.0)
        or (content_velocity_4w is not None and content_velocity_4w >= 0.15)
    )
    if attention_rising and (price_delta_30d_pct is not None and price_delta_30d_pct > 0):
        return "EXPANSION"

    if attention_falling and (price_delta_30d_pct is not None and price_delta_30d_pct < -5.0):
        return "REFROIDISSEMENT"

    return "NEUTRE"


def build_weekly_item_report(
    items_df: pd.DataFrame,
    prices_df: pd.DataFrame,
    attention_df: pd.DataFrame,
) -> pd.DataFrame:
    """Construit le tableau synthétique hebdomadaire par référence."""
    records: list[dict] = []

    for _, item in items_df.iterrows():
        item_id = item["item_id"]
        item_prices = (
            prices_df[prices_df["item_id"] == item_id].sort_values("collected_dt")
            if not prices_df.empty
            else pd.DataFrame()
        )

        latest_price: float | None = None
        latest_price_date: str | None = None
        currency: str | None = None
        price_delta_30d: float | None = None
        price_delta_90d: float | None = None
        price_vs_peak_90d: float | None = None

        if not item_prices.empty:
            latest_row = item_prices.iloc[-1]
            latest_price = float(latest_row["price_value"])
            latest_price_date = str(latest_row["collected_at"])
            currency = str(latest_row["currency"])

            price_30d_ago = _value_near_offset(item_prices, "price_value", target_days=30, min_age_days=20)
            price_90d_ago = _value_near_offset(item_prices, "price_value", target_days=90, min_age_days=45)
            price_delta_30d = _pct_change(latest_price, price_30d_ago)
            price_delta_90d = _pct_change(latest_price, price_90d_ago)

            cutoff_90d = latest_row["collected_dt"] - timedelta(days=90)
            recent_prices = item_prices[item_prices["collected_dt"] >= cutoff_90d]["price_value"]
            peak_90d = float(recent_prices.max()) if not recent_prices.empty else latest_price
            price_vs_peak_90d = _pct_change(latest_price, peak_90d)

        culture_df = _metric_series(attention_df, item_id, "google_trends", "score_culture")
        finance_df = _metric_series(attention_df, item_id, "google_trends", "score_finance")
        yt_videos_df = _metric_series(attention_df, item_id, "youtube", "new_videos_7d")
        yt_views_df = _metric_series(attention_df, item_id, "youtube", "views_7d")
        rd_posts_df = _metric_series(attention_df, item_id, "reddit", "posts_7d")
        rd_fin_share_df = _metric_series(attention_df, item_id, "reddit", "finance_share_7d")

        score_culture = _latest_metric(culture_df)
        score_finance = _latest_metric(finance_df)
        new_videos_7d = _latest_metric(yt_videos_df)
        views_7d = _latest_metric(yt_views_df)
        reddit_posts_7d = _latest_metric(rd_posts_df)
        reddit_finance_share = _latest_metric(rd_fin_share_df)

        overheating_ratio: float | None = None
        if score_finance is not None and score_culture is not None:
            overheating_ratio = round(score_finance / (score_culture + 1.0), 4)

        content_velocity_4w = _compute_content_velocity_4w(yt_views_df)

        # Evolution attention sur 4 semaines (priorité Trends culture, sinon Reddit posts)
        attention_deltas: list[float] = []
        if not culture_df.empty:
            c_4w = _value_near_offset(culture_df, "metric_value", target_days=28, min_age_days=18)
            d_c = _pct_change(score_culture, c_4w)
            if d_c is not None:
                attention_deltas.append(d_c)
        if not rd_posts_df.empty:
            r_4w = _value_near_offset(rd_posts_df, "metric_value", target_days=28, min_age_days=18)
            d_r = _pct_change(reddit_posts_7d, r_4w)
            if d_r is not None:
                attention_deltas.append(d_r)
        attention_delta_4w = (
            round(sum(attention_deltas) / len(attention_deltas), 2) if attention_deltas else None
        )

        divergence_signal = _classify_divergence(
            price_vs_peak_pct=price_vs_peak_90d,
            price_delta_30d_pct=price_delta_30d,
            attention_delta_4w_pct=attention_delta_4w,
            content_velocity_4w=content_velocity_4w,
            overheating_ratio=overheating_ratio,
        )

        records.append(
            {
                "item_id": item_id,
                "category": item["category"],
                "name": item["name"],
                "tier": item["tier"],
                "latest_price_date": latest_price_date,
                "latest_price": latest_price,
                "currency": currency,
                "price_delta_30d_pct": price_delta_30d,
                "price_delta_90d_pct": price_delta_90d,
                "price_vs_peak_90d_pct": price_vs_peak_90d,
                "trends_score_culture": score_culture,
                "trends_score_finance": score_finance,
                "trends_overheating_ratio": overheating_ratio,
                "youtube_new_videos_7d": new_videos_7d,
                "youtube_views_7d": views_7d,
                "content_velocity_4w": content_velocity_4w,
                "reddit_posts_7d": reddit_posts_7d,
                "reddit_finance_share_7d": reddit_finance_share,
                "attention_delta_4w_pct": attention_delta_4w,
                "divergence_signal": divergence_signal,
            }
        )

    return pd.DataFrame(records)


def _normalize_group_base100(df: pd.DataFrame, value_col: str) -> pd.DataFrame:
    """Normalise une série temporelle en base 100 par item, puis moyenne par catégorie/semaine."""
    if df.empty:
        return pd.DataFrame(columns=["week", "category", "base100"])

    work = df.copy()
    distinct_weeks = work["collected_dt"].dt.to_period("W-SUN").nunique()
    if distinct_weeks >= 3:
        work["week"] = work["collected_dt"].dt.to_period("W-SUN").apply(lambda p: p.end_time.date().isoformat())
    else:
        work["week"] = work["collected_dt"].dt.strftime("%Y-%m-%d")

    item_weekly = (
        work.groupby(["category", "item_id", "week"], as_index=False)[value_col]
        .mean()
        .sort_values(["item_id", "week"])
    )

    normalized_rows: list[pd.DataFrame] = []
    for _, grp in item_weekly.groupby("item_id"):
        non_zero = grp[grp[value_col] > 0]
        if non_zero.empty:
            continue
        base_val = float(non_zero[value_col].iloc[0])
        g = grp.copy()
        g["base100"] = (g[value_col] / base_val) * 100.0
        normalized_rows.append(g)

    if not normalized_rows:
        return pd.DataFrame(columns=["week", "category", "base100"])

    norm_df = pd.concat(normalized_rows, ignore_index=True)
    cat_df = norm_df.groupby(["week", "category"], as_index=False)["base100"].mean()
    cat_df["base100"] = cat_df["base100"].round(2)
    return cat_df


def build_category_base100_series(
    items_df: pd.DataFrame,
    prices_df: pd.DataFrame,
    attention_df: pd.DataFrame,
) -> pd.DataFrame:
    """Construit l'évolution hebdomadaire en base 100 par catégorie (prix & attention)."""
    if items_df.empty:
        return pd.DataFrame(
            columns=[
                "week",
                "category",
                "price_base100",
                "trends_culture_base100",
                "trends_finance_base100",
                "youtube_views_base100",
                "reddit_posts_base100",
            ]
        )

    item_cat = items_df[["item_id", "category"]]
    frames: dict[str, pd.DataFrame] = {}

    if not prices_df.empty:
        p = prices_df.merge(item_cat, on="item_id", how="inner")
        frames["price_base100"] = _normalize_group_base100(p, "price_value").rename(
            columns={"base100": "price_base100"}
        )

    metric_specs = [
        ("google_trends", "score_culture", "trends_culture_base100"),
        ("google_trends", "score_finance", "trends_finance_base100"),
        ("youtube", "views_7d", "youtube_views_base100"),
        ("reddit", "posts_7d", "reddit_posts_base100"),
    ]
    if not attention_df.empty:
        a_cat = attention_df.merge(item_cat, on="item_id", how="inner")
        for platform, metric_name, col_out in metric_specs:
            sub = a_cat[(a_cat["platform"] == platform) & (a_cat["metric_name"] == metric_name)]
            if not sub.empty:
                frames[col_out] = _normalize_group_base100(sub, "metric_value").rename(
                    columns={"base100": col_out}
                )

    if not frames:
        return pd.DataFrame(
            columns=[
                "week",
                "category",
                "price_base100",
                "trends_culture_base100",
                "trends_finance_base100",
                "youtube_views_base100",
                "reddit_posts_base100",
            ]
        )

    merged: pd.DataFrame | None = None
    for df in frames.values():
        if merged is None:
            merged = df
        else:
            merged = merged.merge(df, on=["week", "category"], how="outer")

    assert merged is not None
    for col in [
        "price_base100",
        "trends_culture_base100",
        "trends_finance_base100",
        "youtube_views_base100",
        "reddit_posts_base100",
    ]:
        if col not in merged.columns:
            merged[col] = pd.NA

    return merged.sort_values(["week", "category"]).reset_index(drop=True)


def run_analysis(
    *,
    db_path: Path | str = DB_PATH,
    weekly_export_path: Path | str = WEEKLY_EXPORT_PATH,
    category_export_path: Path | str = CATEGORY_EXPORT_PATH,
    market_trends_export_path: Path | str = MARKET_TRENDS_EXPORT_PATH,
    html_export_path: Path | str | None = HTML_REPORT_PATH,
) -> AnalysisOutput:
    """Calcule tous les indicateurs et génère les exports CSV + HTML statique."""
    from suiviluby.src.html_report import generate_html_dashboard

    items_df, prices_df, attention_df, market_trends_df = _load_tables(db_path)

    weekly_df = build_weekly_item_report(items_df, prices_df, attention_df)
    cat_df = build_category_base100_series(items_df, prices_df, attention_df)

    weekly_path = Path(weekly_export_path)
    category_path = Path(category_export_path)
    market_path = Path(market_trends_export_path)
    weekly_path.parent.mkdir(parents=True, exist_ok=True)
    category_path.parent.mkdir(parents=True, exist_ok=True)
    market_path.parent.mkdir(parents=True, exist_ok=True)

    weekly_df.to_csv(weekly_path, index=False, encoding="utf-8")
    cat_df.to_csv(category_path, index=False, encoding="utf-8")
    market_trends_df.to_csv(market_path, index=False, encoding="utf-8")

    html_path: Path | None = None
    if html_export_path is not None:
        html_path = generate_html_dashboard(
            weekly_df=weekly_df,
            categories_base100_df=cat_df,
            market_trends_df=market_trends_df,
            prices_df=prices_df,
            attention_df=attention_df,
            output_path=html_export_path,
        )

    logger.info(
        "[Analyzer] Exports générés : %s (%d items), %s (%d lignes), HTML=%s",
        weekly_path,
        len(weekly_df),
        category_path,
        len(cat_df),
        html_path,
    )
    return AnalysisOutput(
        weekly_df=weekly_df,
        categories_base100_df=cat_df,
        market_trends_df=market_trends_df,
        weekly_csv_path=weekly_path,
        categories_csv_path=category_path,
        market_trends_csv_path=market_path,
        html_report_path=html_path,
    )
