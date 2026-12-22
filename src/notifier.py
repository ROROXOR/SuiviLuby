"""Génération du digest hebdomadaire Markdown + notifications Telegram / GitHub Summary."""

from __future__ import annotations

import html
import logging
import os
from pathlib import Path
from typing import Sequence

import pandas as pd
import requests

from src.collector_trends import CollectionResult
from src.config import WEEKLY_REPORT_PATH, today_iso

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


def _truncate_telegram_html(lines: Sequence[str], max_len: int = 4000) -> str:
    """Assemble les lignes HTML sans dépasser la limite Telegram ni couper une balise."""
    kept: list[str] = []
    total = 0
    for line in lines:
        add = len(line) + (1 if kept else 0)
        if total + add > max_len - 2:
            kept.append("…")
            break
        kept.append(line)
        total += add
    return "\n".join(kept)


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

    out_path = Path(report_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(markdown, encoding="utf-8")
    logger.info("[Notifier] Digest écrit : %s", out_path)

    # Intégration native GitHub Actions Job Summary
    gh_summary = os.getenv("GITHUB_STEP_SUMMARY", "").strip()
    if gh_summary:
        try:
            with open(gh_summary, "a", encoding="utf-8") as handle:
                handle.write(markdown + "\n")
        except OSError as exc:
            logger.warning("[Notifier] Impossible d'écrire GITHUB_STEP_SUMMARY : %s", exc)

    # Notification Telegram (optionnelle)
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat_id:
        http = session if session is not None else requests.Session()
        try:
            text = build_weekly_digest_telegram_html(
                weekly_df=weekly_df,
                results=results,
                anomalies=anomalies,
                collected_at=collected_at,
            )
            resp = http.post(
                f"https://api.telegram.org/bot{tg_token}/sendMessage",
                json={"chat_id": tg_chat_id, "text": text, "parse_mode": "HTML"},
                timeout=15,
            )
            resp.raise_for_status()
            logger.info("[Notifier] Digest envoyé sur Telegram.")
        except Exception as exc:  # noqa: BLE001
            logger.error("[Notifier] Échec envoi Telegram : %s", exc)

    return markdown
