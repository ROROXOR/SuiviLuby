"""Calcul des indicateurs politiques (part de voix presse, Wikipédia, Trends FR, YouTube, dynamique)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from suivipoliti.src.config import (
    DB_PATH,
    ENTITIES_BASE100_EXPORT_PATH,
    HTML_REPORT_PATH,
    PRESS_ARTICLES_EXPORT_PATH,
    PRESS_BREAKDOWN_EXPORT_PATH,
    WEEKLY_EXPORT_PATH,
    today_iso,
)
from suivipoliti.src.db import get_connection

logger = logging.getLogger("suivipoliti.analyzer")


@dataclass
class PolitiAnalysisOutput:
    weekly_df: pd.DataFrame
    entities_base100_df: pd.DataFrame
    press_breakdown_df: pd.DataFrame
    press_articles_df: pd.DataFrame
    weekly_csv_path: Path
    base100_csv_path: Path
    press_breakdown_csv_path: Path
    press_articles_csv_path: Path
    html_report_path: Path | None = None


def _load_tables(
    db_path: Path | str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    with get_connection(db_path) as conn:
        entities_df = pd.read_sql_query(
            "SELECT * FROM entities WHERE active = 1 ORDER BY category, entity_id",
            conn,
        )
        attention_df = pd.read_sql_query(
            """
            SELECT a.*
            FROM attention_snapshots a
            INNER JOIN (
                SELECT entity_id, platform, metric_name, collected_at, MAX(id) AS max_id
                FROM attention_snapshots
                WHERE metric_value IS NOT NULL
                GROUP BY entity_id, platform, metric_name, collected_at
            ) latest ON a.id = latest.max_id
            ORDER BY a.entity_id, a.collected_at
            """,
            conn,
        )
        # Répartition par journal sur les 7 derniers jours disponibles en base
        max_date_row = conn.execute("SELECT MAX(published_at) AS d FROM press_articles").fetchone()
        ref_date = str(max_date_row["d"]) if max_date_row and max_date_row["d"] else today_iso()
        since_iso = (date.fromisoformat(ref_date) - timedelta(days=6)).isoformat()
        press_breakdown_df = pd.read_sql_query(
            """
            SELECT m.entity_id, a.source_id, a.source_name, COUNT(DISTINCT m.url_hash) AS mentions_7d
            FROM press_mentions m
            INNER JOIN press_articles a ON a.url_hash = m.url_hash
            WHERE a.published_at >= ?
            GROUP BY m.entity_id, a.source_id, a.source_name
            ORDER BY m.entity_id, mentions_7d DESC
            """,
            conn,
            params=(since_iso,),
        )
        press_articles_df = pd.read_sql_query(
            """
            SELECT m.entity_id, a.published_at, a.source_name, a.title, a.url
            FROM press_mentions m
            INNER JOIN press_articles a ON a.url_hash = m.url_hash
            WHERE a.published_at >= ?
            ORDER BY a.published_at DESC, a.source_name
            """,
            conn,
            params=(since_iso,),
        )

    if not attention_df.empty:
        attention_df["collected_dt"] = pd.to_datetime(attention_df["collected_at"])

    return entities_df, attention_df, press_breakdown_df, press_articles_df


def _metric_series(
    attention_df: pd.DataFrame,
    entity_id: str,
    platform: str,
    metric_name: str,
) -> pd.DataFrame:
    if attention_df.empty:
        return pd.DataFrame(columns=["collected_dt", "metric_value"])
    return attention_df[
        (attention_df["entity_id"] == entity_id)
        & (attention_df["platform"] == platform)
        & (attention_df["metric_name"] == metric_name)
    ].sort_values("collected_dt")


def _latest_metric(series_df: pd.DataFrame) -> float | None:
    if series_df.empty:
        return None
    return float(series_df["metric_value"].iloc[-1])


def _value_near_offset(
    series_df: pd.DataFrame,
    target_days: int = 28,
    min_age_days: int = 18,
) -> float | None:
    if series_df.empty or len(series_df) < 2:
        return None
    ordered = series_df.sort_values("collected_dt")
    latest_dt = ordered["collected_dt"].iloc[-1]
    older = ordered[ordered["collected_dt"] <= latest_dt - timedelta(days=min_age_days)]
    if older.empty:
        return None
    target_dt = latest_dt - timedelta(days=target_days)
    closest_idx = (older["collected_dt"] - target_dt).abs().idxmin()
    return float(older.loc[closest_idx, "metric_value"])


def _pct_change(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    return round(((current - previous) / previous) * 100.0, 2)


def _compute_velocity_4w(series_df: pd.DataFrame) -> float | None:
    if series_df.empty or len(series_df) < 2:
        return None
    ordered = series_df.sort_values("collected_dt")
    current = float(ordered["metric_value"].iloc[-1])
    baseline = ordered["metric_value"].iloc[max(0, len(ordered) - 5) : -1]
    if baseline.empty:
        return None
    mean_4w = float(baseline.mean())
    if mean_4w <= 0:
        return None
    return round((current - mean_4w) / mean_4w, 4)


def _classify_momentum(
    *,
    wiki_peak_ratio: float | None,
    wiki_delta_4w_pct: float | None,
    trends_delta_4w_pct: float | None,
    press_delta_4w_pct: float | None,
    content_velocity_4w: float | None,
) -> str:
    deltas = [d for d in (wiki_delta_4w_pct, trends_delta_4w_pct, press_delta_4w_pct) if d is not None]
    if not deltas and content_velocity_4w is None and wiki_peak_ratio is None:
        return "DONNEES_INSUFFISANTES"

    if (wiki_peak_ratio is not None and wiki_peak_ratio >= 2.5) or (
        wiki_delta_4w_pct is not None and wiki_delta_4w_pct >= 60.0
    ):
        return "PIC_MEDIATIQUE"

    up_signals = sum(1 for d in deltas if d >= 15.0) + (
        1 if content_velocity_4w is not None and content_velocity_4w >= 0.20 else 0
    )
    down_signals = sum(1 for d in deltas if d <= -15.0) + (
        1 if content_velocity_4w is not None and content_velocity_4w <= -0.20 else 0
    )

    if up_signals >= 2:
        return "EN_HAUSSE"
    if down_signals >= 2:
        return "EN_BAISSE"
    return "STABLE"


def build_weekly_entity_report(
    entities_df: pd.DataFrame,
    attention_df: pd.DataFrame,
) -> pd.DataFrame:
    """Construit le baromètre hebdomadaire par parti / candidat."""
    records: list[dict] = []

    for _, ent in entities_df.iterrows():
        eid = str(ent["entity_id"])

        press_m_df = _metric_series(attention_df, eid, "press_rss", "mentions_7d")
        press_s_df = _metric_series(attention_df, eid, "press_rss", "sources_7d")
        gnews_a_df = _metric_series(attention_df, eid, "gnews", "articles_7d")
        wiki_v_df = _metric_series(attention_df, eid, "wikipedia", "views_7d")
        wiki_p_df = _metric_series(attention_df, eid, "wikipedia", "peak_day_views_7d")
        trends_df = _metric_series(attention_df, eid, "google_trends", "score_normalized_fr")
        yt_vid_df = _metric_series(attention_df, eid, "youtube", "new_videos_7d")
        yt_views_df = _metric_series(attention_df, eid, "youtube", "views_7d")

        press_mentions = _latest_metric(press_m_df)
        press_sources = _latest_metric(press_s_df)
        gnews_articles = _latest_metric(gnews_a_df)
        wiki_views = _latest_metric(wiki_v_df)
        wiki_peak = _latest_metric(wiki_p_df)
        trends_score = _latest_metric(trends_df)
        yt_videos = _latest_metric(yt_vid_df)
        yt_views = _latest_metric(yt_views_df)

        wiki_peak_ratio: float | None = None
        if wiki_views is not None and wiki_views > 0 and wiki_peak is not None:
            wiki_peak_ratio = round(wiki_peak / (wiki_views / 7.0), 2)

        wiki_delta_4w = _pct_change(wiki_views, _value_near_offset(wiki_v_df))
        trends_delta_4w = _pct_change(trends_score, _value_near_offset(trends_df))
        press_delta_4w = _pct_change(press_mentions, _value_near_offset(press_m_df))
        content_velocity_4w = _compute_velocity_4w(yt_views_df)

        signal = _classify_momentum(
            wiki_peak_ratio=wiki_peak_ratio,
            wiki_delta_4w_pct=wiki_delta_4w,
            trends_delta_4w_pct=trends_delta_4w,
            press_delta_4w_pct=press_delta_4w,
            content_velocity_4w=content_velocity_4w,
        )

        records.append(
            {
                "entity_id": eid,
                "category": ent["category"],
                "name": ent["name"],
                "political_family": ent["political_family"],
                "press_mentions_7d": press_mentions,
                "press_sources_7d": press_sources,
                "press_delta_4w_pct": press_delta_4w,
                "gnews_articles_7d": gnews_articles,
                "wiki_views_7d": wiki_views,
                "wiki_peak_day_7d": wiki_peak,
                "wiki_peak_ratio": wiki_peak_ratio,
                "wiki_delta_4w_pct": wiki_delta_4w,
                "trends_score_fr": trends_score,
                "trends_delta_4w_pct": trends_delta_4w,
                "youtube_new_videos_7d": yt_videos,
                "youtube_views_7d": yt_views,
                "content_velocity_4w": content_velocity_4w,
                "momentum_signal": signal,
            }
        )

    df = pd.DataFrame(records)
    if df.empty:
        return df

    # Part de voix presse (%) au sein de chaque catégorie (parti vs candidat)
    df["press_share_7d_pct"] = pd.NA
    for cat, grp in df.groupby("category"):
        total = grp["press_mentions_7d"].fillna(0).sum()
        if total > 0:
            mask = df["category"] == cat
            df.loc[mask, "press_share_7d_pct"] = (
                df.loc[mask, "press_mentions_7d"].fillna(0) / total * 100.0
            ).round(2)

    return df


def build_entities_base100_series(
    entities_df: pd.DataFrame,
    attention_df: pd.DataFrame,
) -> pd.DataFrame:
    """Construit l'évolution hebdomadaire en base 100 par famille politique."""
    cols = [
        "week",
        "category",
        "political_family",
        "press_base100",
        "wiki_base100",
        "trends_base100",
        "youtube_base100",
    ]
    if entities_df.empty or attention_df.empty:
        return pd.DataFrame(columns=cols)

    meta = entities_df[["entity_id", "category", "political_family"]].copy()
    meta["political_family"] = meta["political_family"].fillna("autre")
    a_meta = attention_df.merge(meta, on="entity_id", how="inner")

    specs = [
        ("press_rss", "mentions_7d", "press_base100"),
        ("wikipedia", "views_7d", "wiki_base100"),
        ("google_trends", "score_normalized_fr", "trends_base100"),
        ("youtube", "views_7d", "youtube_base100"),
    ]

    frames: list[pd.DataFrame] = []
    for platform, metric, out_col in specs:
        sub = a_meta[(a_meta["platform"] == platform) & (a_meta["metric_name"] == metric)].copy()
        if sub.empty:
            continue
        sub["week"] = sub["collected_dt"].dt.to_period("W-SUN").apply(lambda p: p.end_time.date().isoformat())
        ent_wk = (
            sub.groupby(["category", "political_family", "entity_id", "week"], as_index=False)["metric_value"]
            .mean()
            .sort_values(["entity_id", "week"])
        )
        norm_parts: list[pd.DataFrame] = []
        for _, grp in ent_wk.groupby("entity_id"):
            pos = grp[grp["metric_value"] > 0]
            if pos.empty:
                continue
            base = float(pos["metric_value"].iloc[0])
            g = grp.copy()
            g[out_col] = (g["metric_value"] / base) * 100.0
            norm_parts.append(g)
        if not norm_parts:
            continue
        norm_df = pd.concat(norm_parts, ignore_index=True)
        agg = norm_df.groupby(["week", "category", "political_family"], as_index=False)[out_col].mean()
        agg[out_col] = agg[out_col].round(2)
        frames.append(agg)

    if not frames:
        return pd.DataFrame(columns=cols)

    merged = frames[0]
    for f in frames[1:]:
        merged = merged.merge(f, on=["week", "category", "political_family"], how="outer")
    for c in cols:
        if c not in merged.columns:
            merged[c] = pd.NA
    return merged[cols].sort_values(["week", "category", "political_family"]).reset_index(drop=True)


def run_analysis(
    *,
    db_path: Path | str = DB_PATH,
    weekly_export_path: Path | str = WEEKLY_EXPORT_PATH,
    base100_export_path: Path | str = ENTITIES_BASE100_EXPORT_PATH,
    press_breakdown_export_path: Path | str = PRESS_BREAKDOWN_EXPORT_PATH,
    press_articles_export_path: Path | str = PRESS_ARTICLES_EXPORT_PATH,
    html_export_path: Path | str | None = HTML_REPORT_PATH,
) -> PolitiAnalysisOutput:
    """Calcule les indicateurs politiques et génère les exports CSV + HTML statique."""
    from suivipoliti.src.html_report import generate_html_dashboard

    entities_df, attention_df, press_breakdown_df, press_articles_df = _load_tables(db_path)
    weekly_df = build_weekly_entity_report(entities_df, attention_df)
    base100_df = build_entities_base100_series(entities_df, attention_df)

    w_path = Path(weekly_export_path)
    b_path = Path(base100_export_path)
    p_path = Path(press_breakdown_export_path)
    a_path = Path(press_articles_export_path)
    for p in (w_path, b_path, p_path, a_path):
        p.parent.mkdir(parents=True, exist_ok=True)

    weekly_df.to_csv(w_path, index=False, encoding="utf-8")
    base100_df.to_csv(b_path, index=False, encoding="utf-8")
    press_breakdown_df.to_csv(p_path, index=False, encoding="utf-8")
    press_articles_df.to_csv(a_path, index=False, encoding="utf-8")

    html_path: Path | None = None
    if html_export_path is not None:
        html_path = generate_html_dashboard(
            weekly_df=weekly_df,
            base100_df=base100_df,
            press_breakdown_df=press_breakdown_df,
            press_articles_df=press_articles_df,
            attention_df=attention_df,
            output_path=html_export_path,
        )

    logger.info(
        "[Analyzer] Exports SuiviPoliti générés : %s (%d entités, %d titres presse), HTML=%s",
        w_path,
        len(weekly_df),
        len(press_articles_df),
        html_path,
    )
    return PolitiAnalysisOutput(
        weekly_df=weekly_df,
        entities_base100_df=base100_df,
        press_breakdown_df=press_breakdown_df,
        press_articles_df=press_articles_df,
        weekly_csv_path=w_path,
        base100_csv_path=b_path,
        press_breakdown_csv_path=p_path,
        press_articles_csv_path=a_path,
        html_report_path=html_path,
    )
