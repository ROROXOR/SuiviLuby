"""Génération du digest hebdomadaire Markdown + notifications Telegram / GitHub Summary."""

from __future__ import annotations

import html
import logging
import os
from pathlib import Path
from typing import Sequence

import pandas as pd
import requests

from common.notifier_base import (
    send_telegram_html,
    truncate_telegram_html as _truncate_telegram_html,
    write_markdown_and_summary,
)
from common.types import CollectionResult
from suiviluby.src.config import WEEKLY_REPORT_PATH, today_iso

logger = logging.getLogger("suiviluby.notifier")


def build_weekly_digest_markdown(
    *,
    weekly_df: pd.DataFrame,
    results: Sequence[CollectionResult],
    anomalies: Sequence[str] = (),
    collected_at: str | None = None,
) -> str:
    """Construit un résumé Markdown concis des alertes, variations et santé de la collecte."""
    run_date = collected_at or today_iso()
    lines: list[str] = [
        f"# SuiviLuby — Digest hebdomadaire ({run_date})",
        "",
        "## Santé de la collecte",
    ]

    if results:
        lines.append("| Source | Traités | OK | Ignorés | Erreurs | Lignes | Détails |")
        lines.append("|---|---:|---:|---:|---:|---:|---|")
        for res in results:
            lines.append(
                f"| `{res.source}` | {res.processed} | {res.succeeded} | {res.skipped} | "
                f"{res.failed} | {res.rows_inserted} | {res.notes or '—'} |"
            )
    else:
        lines.append("_Aucune collecte exécutée sur ce run (analyse uniquement)._")

    lines.append("")
    lines.append("## Alertes de cycle")

    if not weekly_df.empty and "divergence_signal" in weekly_df.columns:
        alerts = weekly_df[
            weekly_df["divergence_signal"].isin(["RETOURNEMENT_POTENTIEL", "SURCHAUFFE_SPECULATIVE"])
        ]
        if not alerts.empty:
            for _, row in alerts.iterrows():
                icon = "⚠️" if row["divergence_signal"] == "RETOURNEMENT_POTENTIEL" else "🔥"
                price_str = (
                    f"{row['latest_price']:.2f} {row.get('currency') or 'EUR'}"
                    if pd.notna(row.get("latest_price"))
                    else "n/a"
                )
                ratio_str = (
                    f"{row['trends_overheating_ratio']:.2f}"
                    if pd.notna(row.get("trends_overheating_ratio"))
                    else "n/a"
                )
                lines.append(
                    f"- {icon} **[{row['category']}] {row['name']}** — `{row['divergence_signal']}` "
                    f"(prix : {price_str}, ratio surchauffe : {ratio_str})"
                )
        else:
            lines.append("- Aucune alerte de retournement ou surchauffe cette semaine.")
    else:
        lines.append("- Données insuffisantes pour calculer les alertes.")

    if not weekly_df.empty and "price_delta_30d_pct" in weekly_df.columns:
        with_delta = weekly_df[weekly_df["price_delta_30d_pct"].notna()].sort_values(
            "price_delta_30d_pct", ascending=False
        )
        if not with_delta.empty:
            lines.append("")
            lines.append("## Top variations prix (30 jours)")
            top_up = with_delta.head(3)
            top_down = with_delta.tail(3).sort_values("price_delta_30d_pct")
            lines.append("**Hausses :**")
            for _, row in top_up.iterrows():
                lines.append(
                    f"- 📈 **[{row['category']}] {row['name']}** : `{row['price_delta_30d_pct']:+.1f}%` "
                    f"({row['latest_price']:.2f} {row.get('currency') or 'EUR'})"
                )
            lines.append("**Baisses :**")
            for _, row in top_down.iterrows():
                lines.append(
                    f"- 📉 **[{row['category']}] {row['name']}** : `{row['price_delta_30d_pct']:+.1f}%` "
                    f"({row['latest_price']:.2f} {row.get('currency') or 'EUR'})"
                )

    if anomalies:
        lines.append("")
        lines.append("## Anomalies de prix détectées")
        for msg in anomalies:
            lines.append(f"- 🚨 {msg}")

    lines.append("")
    return "\n".join(lines)


def build_weekly_digest_telegram_html(
    *,
    weekly_df: pd.DataFrame,
    results: Sequence[CollectionResult],
    anomalies: Sequence[str] = (),
    collected_at: str | None = None,
) -> str:
    """Formate le digest en HTML lisible sur Telegram (tableau monospace compact + sections)."""
    esc = html.escape
    run_date = collected_at or today_iso()
    lines: list[str] = [
        f"📊 <b>SuiviLuby — Digest ({esc(run_date)})</b>",
        "",
        "<b>Santé de la collecte</b>",
    ]

    if results:
        source_labels = {"google_trends": "trends"}
        rows = [
            (
                source_labels.get(r.source, r.source)[:10],
                f"{r.succeeded}/{r.processed}",
                str(r.failed),
                str(r.rows_inserted),
            )
            for r in results
        ]
        table_lines = [
            f"{'Source':<10} {'OK':>6} {'Err':>4} {'Lig':>5}",
            "─" * 28,
            *(f"{src:<10} {ok:>6} {err:>4} {lig:>5}" for src, ok, err, lig in rows),
        ]
        lines.append(f"<pre>{esc(chr(10).join(table_lines))}</pre>")
        for r in results:
            if r.notes:
                label = source_labels.get(r.source, r.source)
                lines.append(f"<i>• {esc(label)} : {esc(r.notes)}</i>")
    else:
        lines.append("<i>Aucune collecte exécutée sur ce run (analyse uniquement).</i>")

    lines.append("")
    lines.append("<b>Alertes de cycle</b>")

    if not weekly_df.empty and "divergence_signal" in weekly_df.columns:
        alerts = weekly_df[
            weekly_df["divergence_signal"].isin(["RETOURNEMENT_POTENTIEL", "SURCHAUFFE_SPECULATIVE"])
        ]
        if not alerts.empty:
            for _, row in alerts.iterrows():
                sig = str(row["divergence_signal"])
                icon = "⚠️" if sig == "RETOURNEMENT_POTENTIEL" else "🔥"
                price_str = (
                    f"{row['latest_price']:.2f} {row.get('currency') or 'EUR'}"
                    if pd.notna(row.get("latest_price"))
                    else "n/a"
                )
                ratio_str = (
                    f"{row['trends_overheating_ratio']:.2f}"
                    if pd.notna(row.get("trends_overheating_ratio"))
                    else "n/a"
                )
                lines.append(
                    f"{icon} <b>{esc(str(row['name']))}</b> <i>[{esc(str(row['category']))}]</i>\n"
                    f"   <code>{esc(sig)}</code> • {esc(price_str)} • ratio {esc(ratio_str)}"
                )
        else:
            lines.append("Aucune alerte de retournement ou surchauffe cette semaine.")
    else:
        lines.append("Données insuffisantes pour calculer les alertes.")

    if not weekly_df.empty and "price_delta_30d_pct" in weekly_df.columns:
        with_delta = weekly_df[weekly_df["price_delta_30d_pct"].notna()].sort_values(
            "price_delta_30d_pct", ascending=False
        )
        if not with_delta.empty:
            lines.append("")
            lines.append("<b>Top variations prix (30j)</b>")
            for _, row in with_delta.head(3).iterrows():
                ccy = str(row.get("currency") or "EUR")
                lines.append(
                    f"📈 <b>{esc(str(row['name']))}</b> <i>[{esc(str(row['category']))}]</i> : "
                    f"<b>{row['price_delta_30d_pct']:+.1f}%</b> ({row['latest_price']:.2f} {esc(ccy)})"
                )
            for _, row in with_delta.tail(3).sort_values("price_delta_30d_pct").iterrows():
                ccy = str(row.get("currency") or "EUR")
                lines.append(
                    f"📉 <b>{esc(str(row['name']))}</b> <i>[{esc(str(row['category']))}]</i> : "
                    f"<b>{row['price_delta_30d_pct']:+.1f}%</b> ({row['latest_price']:.2f} {esc(ccy)})"
                )

    if anomalies:
        lines.append("")
        lines.append("<b>Anomalies de prix</b>")
        for msg in anomalies:
            lines.append(f"🚨 {esc(str(msg))}")

    return _truncate_telegram_html(lines)


def write_digest_and_notify(
    *,
    weekly_df: pd.DataFrame,
    results: Sequence[CollectionResult],
    anomalies: Sequence[str] = (),
    report_path: Path | str = WEEKLY_REPORT_PATH,
    collected_at: str | None = None,
    session: requests.Session | None = None,
) -> str:
    """Écrit data/weekly_report.md, alimente GITHUB_STEP_SUMMARY et notifie Discord/Telegram si configurés."""
    markdown = build_weekly_digest_markdown(
        weekly_df=weekly_df,
        results=results,
        anomalies=anomalies,
        collected_at=collected_at,
    )

    write_markdown_and_summary(markdown, report_path)

    tg_html = build_weekly_digest_telegram_html(
        weekly_df=weekly_df,
        results=results,
        anomalies=anomalies,
        collected_at=collected_at,
    )
    send_telegram_html(tg_html, session=session)

    return markdown
