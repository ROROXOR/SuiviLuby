"""Utilitaires partagés pour écriture Markdown, GitHub Step Summary et envoi Telegram."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Sequence

import requests

logger = logging.getLogger("common.notifier")


def truncate_telegram_html(lines: Sequence[str], max_len: int = 4000) -> str:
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


def write_markdown_and_summary(markdown: str, report_path: Path | str) -> None:
    """Écrit le digest Markdown et alimente GITHUB_STEP_SUMMARY si présent."""
    out_path = Path(report_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(markdown, encoding="utf-8")
    logger.info("[Notifier] Digest écrit : %s", out_path)

    gh_summary = os.getenv("GITHUB_STEP_SUMMARY", "").strip()
    if gh_summary:
        try:
            with open(gh_summary, "a", encoding="utf-8") as handle:
                handle.write(markdown + "\n")
        except OSError as exc:
            logger.warning("[Notifier] Impossible d'écrire GITHUB_STEP_SUMMARY : %s", exc)


def send_telegram_html(
    html_text: str,
    *,
    session: requests.Session | None = None,
) -> bool:
    """Envoie un message HTML sur Telegram si TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID sont définis."""
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not tg_token or not tg_chat_id:
        return False

    http = session if session is not None else requests.Session()
    try:
        resp = http.post(
            f"https://api.telegram.org/bot{tg_token}/sendMessage",
            json={"chat_id": tg_chat_id, "text": html_text, "parse_mode": "HTML"},
            timeout=15,
        )
        resp.raise_for_status()
        logger.info("[Notifier] Digest envoyé sur Telegram.")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("[Notifier] Échec envoi Telegram : %s", exc)
        return False
