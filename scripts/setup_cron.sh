#!/usr/bin/env bash
# Installe une tâche cron hebdomadaire (chaque dimanche à 21h00).
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PROJECT_DIR}/venv/bin/python"
CRON_EXPR="0 21 * * 0 cd ${PROJECT_DIR} && ${PYTHON_BIN} main.py >> ${PROJECT_DIR}/data/cron.log 2>&1"

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "Erreur : environnement virtuel introuvable (${PYTHON_BIN})."
  echo "Crée-le d'abord avec : python3 -m venv venv && venv/bin/pip install -r requirements.txt"
  exit 1
fi

(crontab -l 2>/dev/null | grep -v "${PROJECT_DIR}/main.py" || true; echo "${CRON_EXPR}") | crontab -
echo "Tâche cron hebdomadaire configurée :"
echo "  ${CRON_EXPR}"
