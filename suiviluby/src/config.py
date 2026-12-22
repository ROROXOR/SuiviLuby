"""Configuration centralisée, chemins et journalisation pour SuiviLuby."""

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

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
DOCS_DIR = PROJECT_ROOT / "docs"

ITEMS_CSV_PATH = CONFIG_DIR / "items.csv"
MANUAL_PRICES_CSV_PATH = CONFIG_DIR / "manual_prices.csv"
ENV_PATH = CONFIG_DIR / ".env"

DB_PATH = DATA_DIR / "hype_tracker.db"
WEEKLY_EXPORT_PATH = DATA_DIR / "dashboard_weekly.csv"
CATEGORY_EXPORT_PATH = DATA_DIR / "dashboard_categories_base100.csv"
MARKET_TRENDS_EXPORT_PATH = DATA_DIR / "dashboard_market_trends.csv"
WEEKLY_REPORT_PATH = DATA_DIR / "weekly_report.md"
HTML_REPORT_PATH = DOCS_DIR / "index.html"
LOG_PATH = DATA_DIR / "observatory.log"


def load_environment(env_path: Path | None = None) -> None:
    """Charge les variables d'environnement depuis config/.env si présent."""
    target = env_path or ENV_PATH
    if target.exists():
        load_dotenv(dotenv_path=target, override=False)


def setup_logging(log_level: str | None = None, log_file: Path | None = None) -> logging.Logger:
    """Configure le logger racine (console + fichier dans data/)."""
    level_name = (log_level or os.getenv("LOG_LEVEL", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    target_log = log_file or LOG_PATH

    logger = logging.getLogger("suiviluby")
    logger.setLevel(level)

    if not logger.handlers:
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(fmt)
        logger.addHandler(stream_handler)

        file_handler = logging.FileHandler(target_log, encoding="utf-8")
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
