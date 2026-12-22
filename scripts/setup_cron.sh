#!/usr/bin/env bash
# Installe les tâches cron locales pour SuiviLuby (hebdo) et SuiviPoliti (presse quotidienne + hebdo).
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PROJECT_DIR}/venv/bin/python"

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "Erreur : environnement virtuel introuvable (${PYTHON_BIN})."
  echo "Crée-le d'abord avec : python3 -m venv venv && venv/bin/pip install -r requirements.txt"
  exit 1
fi

CRON_LUBY="0 21 * * 0 cd ${PROJECT_DIR} && ${PYTHON_BIN} -m suiviluby.main >> ${PROJECT_DIR}/suiviluby/data/cron.log 2>&1"
CRON_POLITI_DAILY="30 6 * * * cd ${PROJECT_DIR} && ${PYTHON_BIN} -m suivipoliti.main --sources press_rss --skip-analyze >> ${PROJECT_DIR}/suivipoliti/data/cron.log 2>&1"
CRON_POLITI_WEEKLY="15 21 * * 0 cd ${PROJECT_DIR} && ${PYTHON_BIN} -m suivipoliti.main >> ${PROJECT_DIR}/suivipoliti/data/cron.log 2>&1"

(
  crontab -l 2>/dev/null | grep -v "${PROJECT_DIR}" || true
  echo "${CRON_LUBY}"
  echo "${CRON_POLITI_DAILY}"
  echo "${CRON_POLITI_WEEKLY}"
) | crontab -

echo "Tâches cron configurées :"
echo "  ${CRON_LUBY}"
echo "  ${CRON_POLITI_DAILY}"
echo "  ${CRON_POLITI_WEEKLY}"
