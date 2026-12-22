"""Digest hebdomadaire Markdown + GitHub Step Summary + Telegram pour SuiviPoliti."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Sequence

import pandas as pd
import requests

from common.notifier_base import (
    send_telegram_html,
    truncate_telegram_html,
    write_markdown_and_summary,
)
from common.types import CollectionResult
from suivipoliti.src.config import WEEKLY_REPORT_PATH, today_iso


def build_weekly_digest_markdown(
    *,
    weekly_df: pd.DataFrame,
    results: Sequence[CollectionResult],
    collected_at: str | None = None,
) -> str:
    run_date = collected_at or today_iso()
    lines: list[str] = [
        f"# SuiviPoliti — Digest hebdomadaire ({run_date})",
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
    lines.append("## Pics médiatiques & dynamiques")
    if not weekly_df.empty and "momentum_signal" in weekly_df.columns:
        highlights = weekly_df[weekly_df["momentum_signal"].isin(["PIC_MEDIATIQUE", "EN_HAUSSE"])]
        if not highlights.empty:
            for _, row in highlights.head(8).iterrows():
                icon = "⚡" if row["momentum_signal"] == "PIC_MEDIATIQUE" else "📈"
                press = int(row["press_mentions_7d"]) if pd.notna(row.get("press_mentions_7d")) else 0
                wiki = int(row["wiki_views_7d"]) if pd.notna(row.get("wiki_views_7d")) else 0
                lines.append(
                    f"- {icon} **[{row['category']}] {row['name']}** — `{row['momentum_signal']}` "
                    f"(presse 7j : {press}, Wikipédia 7j : {wiki:,})"
                )
        else:
            lines.append("- Aucun pic médiatique majeur détecté cette semaine.")
    else:
        lines.append("- Données insuffisantes.")

    if not weekly_df.empty and "press_mentions_7d" in weekly_df.columns:
        top_press = weekly_df[weekly_df["press_mentions_7d"].notna()].sort_values(
            "press_mentions_7d", ascending=False
        )
        if not top_press.empty:
            lines.append("")
            lines.append("## Top mentions Presse française (7 jours)")
            for _, row in top_press.head(5).iterrows():
                share = f"{row['press_share_7d_pct']:.1f}%" if pd.notna(row.get("press_share_7d_pct")) else "—"
                lines.append(
                    f"- 📰 **[{row['category']}] {row['name']}** : {int(row['press_mentions_7d'])} mentions "
                    f"({share}, {int(row.get('press_sources_7d') or 0)} journaux)"
                )

    lines.append("")
    return "\n".join(lines)


def build_weekly_digest_telegram_html(
    *,
    weekly_df: pd.DataFrame,
    results: Sequence[CollectionResult],
    collected_at: str | None = None,
) -> str:
    esc = html.escape
    run_date = collected_at or today_iso()
    lines: list[str] = [
        f"🏛️ <b>SuiviPoliti — Digest ({esc(run_date)})</b>",
        "",
        "<b>Santé de la collecte</b>",
    ]
    if results:
        rows = [
            (r.source[:10], f"{r.succeeded}/{r.processed}", str(r.failed), str(r.rows_inserted))
            for r in results
        ]
        table = [
            f"{'Source':<10} {'OK':>6} {'Err':>4} {'Lig':>5}",
            "─" * 28,
            *(f"{s:<10} {ok:>6} {e:>4} {l:>5}" for s, ok, e, l in rows),
        ]
        lines.append(f"<pre>{esc(chr(10).join(table))}</pre>")
    else:
        lines.append("<i>Analyse uniquement.</i>")

    if not weekly_df.empty and "press_mentions_7d" in weekly_df.columns:
        top_press = weekly_df[weekly_df["press_mentions_7d"].notna()].sort_values(
            "press_mentions_7d", ascending=False
        )
        if not top_press.empty:
            lines.append("")
            lines.append("<b>Top Presse FR (7j)</b>")
            for _, row in top_press.head(5).iterrows():
                lines.append(
                    f"📰 <b>{esc(str(row['name']))}</b> <i>[{esc(str(row['category']))}]</i> : "
                    f"<b>{int(row['press_mentions_7d'])}</b> mentions"
                )

    return truncate_telegram_html(lines)


def write_digest_and_notify(
    *,
    weekly_df: pd.DataFrame,
    results: Sequence[CollectionResult],
    report_path: Path | str = WEEKLY_REPORT_PATH,
    collected_at: str | None = None,
    session: requests.Session | None = None,
) -> str:
    markdown = build_weekly_digest_markdown(
        weekly_df=weekly_df,
        results=results,
        collected_at=collected_at,
    )
    write_markdown_and_summary(markdown, report_path)
    tg_html = build_weekly_digest_telegram_html(
        weekly_df=weekly_df,
        results=results,
        collected_at=collected_at,
    )
    send_telegram_html(tg_html, session=session)
    return markdown
