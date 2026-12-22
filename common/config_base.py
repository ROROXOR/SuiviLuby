"""Utilitaires communs de configuration, environnement et logs."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - fallback léger si python-dotenv absent
    def load_dotenv(*_args, **_kwargs) -> bool:
        return False

REPO_ROOT = Path(__file__).resolve().parent.parent
SHARED_ENV_PATH = REPO_ROOT / "config" / ".env"
DOCS_ROOT = REPO_ROOT / "docs"


def load_environment(env_path: Path | None = None) -> None:
    """Charge les variables d'environnement depuis config/.env si présent."""
    target = env_path or SHARED_ENV_PATH
    if target.exists():
        load_dotenv(dotenv_path=target, override=False)


def setup_logging(
    logger_name: str,
    log_file: Path,
    log_level: str | None = None,
) -> logging.Logger:
    """Configure un logger (console + fichier)."""
    level_name = (log_level or os.getenv("LOG_LEVEL", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)

    log_file.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(logger_name)
    logger.setLevel(level)

    if not logger.handlers:
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(fmt)
        logger.addHandler(stream_handler)

        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)

    return logger


def today_iso() -> str:
    """Retourne la date du jour au format ISO YYYY-MM-DD (UTC)."""
    return datetime.now(timezone.utc).date().isoformat()


def get_float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default
