"""Configuration centralisée, chemins et journalisation pour SuiviPoliti."""

from __future__ import annotations

import logging
from pathlib import Path

from common.config_base import (
    DOCS_ROOT,
    SHARED_ENV_PATH,
    get_float_env,
    load_environment,
    setup_logging as _setup_logging,
    today_iso,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
DOCS_DIR = DOCS_ROOT / "suivipoliti"

ENTITIES_CSV_PATH = CONFIG_DIR / "entities.csv"
PRESS_FEEDS_CSV_PATH = CONFIG_DIR / "press_feeds.csv"
ENV_PATH = SHARED_ENV_PATH

DB_PATH = DATA_DIR / "politi_tracker.db"
WEEKLY_EXPORT_PATH = DATA_DIR / "dashboard_weekly.csv"
ENTITIES_BASE100_EXPORT_PATH = DATA_DIR / "dashboard_entities_base100.csv"
PRESS_BREAKDOWN_EXPORT_PATH = DATA_DIR / "dashboard_press_breakdown.csv"
PRESS_ARTICLES_EXPORT_PATH = DATA_DIR / "dashboard_press_articles.csv"
WEEKLY_REPORT_PATH = DATA_DIR / "weekly_report.md"
HTML_REPORT_PATH = DOCS_DIR / "index.html"
LOG_PATH = DATA_DIR / "politi_observatory.log"


def setup_logging(log_level: str | None = None, log_file: Path | None = None) -> logging.Logger:
    return _setup_logging("suivipoliti", log_file or LOG_PATH, log_level=log_level)


__all__ = [
    "PROJECT_ROOT",
    "CONFIG_DIR",
    "DATA_DIR",
    "DOCS_DIR",
    "ENTITIES_CSV_PATH",
    "PRESS_FEEDS_CSV_PATH",
    "ENV_PATH",
    "DB_PATH",
    "WEEKLY_EXPORT_PATH",
    "ENTITIES_BASE100_EXPORT_PATH",
    "PRESS_BREAKDOWN_EXPORT_PATH",
    "PRESS_ARTICLES_EXPORT_PATH",
    "WEEKLY_REPORT_PATH",
    "HTML_REPORT_PATH",
    "LOG_PATH",
    "load_environment",
    "setup_logging",
    "today_iso",
    "get_float_env",
]
