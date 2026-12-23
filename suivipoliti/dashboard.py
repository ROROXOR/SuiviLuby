"""Tableau de bord local Streamlit pour SuiviPoliti.

Lancement : streamlit run suivipoliti/dashboard.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import pandas as pd
import streamlit as st

from suivipoliti.src.analyzer import (
    _load_tables,
    build_entities_base100_series,
    build_weekly_entity_report,
)
from suivipoliti.src.config import DATA_DIR, DB_PATH

st.set_page_config(page_title="SuiviPoliti — Observatoire Politique FR", layout="wide")
st.title("SuiviPoliti — Observatoire Politique FR")
st.caption("Presse française (RSS + Google News) · Wikipédia FR · Google Trends FR · YouTube FR")

demo_db = DATA_DIR / "demo_politi_tracker.db"
db_options: dict[str, Path] = {"Base réelle (politi_tracker.db)": DB_PATH}
if demo_db.exists():
    db_options["Base démo (demo_politi_tracker.db)"] = demo_db

selected_label = st.sidebar.selectbox("Base SQLite", list(db_options.keys()))
active_db = db_options[selected_label]

if not active_db.exists():
    st.warning(
        f"Base introuvable : `{active_db}`.\n\n"
        "Exécute `python -m suivipoliti.main` ou `python -m suivipoliti.main --seed-demo`."
    )
    st.stop()

entities_df, attention_df, press_breakdown_df, _press_articles_df, press_daily_df = _load_tables(active_db)
weekly_df = build_weekly_entity_report(entities_df, attention_df)
base100_df = build_entities_base100_series(entities_df, attention_df, press_daily_df=press_daily_df)

categories = sorted(entities_df["category"].dropna().unique().tolist())
chosen_cats = st.sidebar.multiselect("Types", categories, default=categories)

filtered_weekly = weekly_df[weekly_df["category"].isin(chosen_cats)]
filtered_base100 = base100_df[base100_df["category"].isin(chosen_cats)]

tab_overview, tab_detail = st.tabs(["Vue d'ensemble", "Détail par entité"])

with tab_overview:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Entités suivies", len(filtered_weekly))
    c2.metric("Mentions Presse 7j", int(filtered_weekly["press_mentions_7d"].fillna(0).sum()))
    c3.metric("Pics médiatiques", int((filtered_weekly["momentum_signal"] == "PIC_MEDIATIQUE").sum()))
    c4.metric("En hausse (4 sem.)", int((filtered_weekly["momentum_signal"] == "EN_HAUSSE").sum()))

    st.divider()
    metric_map = {
        "Presse FR — Mentions 7j (Base 100)": "press_base100",
        "Wikipédia FR — Vues 7j (Base 100)": "wiki_base100",
        "Google Trends FR (Base 100)": "trends_base100",
        "YouTube FR — Vues 7j (Base 100)": "youtube_base100",
    }
    chosen_metric = metric_map[st.selectbox("Signal (Base 100 par famille politique)", list(metric_map.keys()))]
    if not filtered_base100.empty and filtered_base100[chosen_metric].notna().any():
        piv = filtered_base100.pivot_table(
            index="week", columns="political_family", values=chosen_metric, aggfunc="mean"
        )
        st.line_chart(piv)

    st.subheader("Baromètre hebdomadaire")
    st.dataframe(
        filtered_weekly[
            [
                "category",
                "name",
                "political_family",
                "press_mentions_7d",
                "press_share_7d_pct",
                "press_sources_7d",
                "gnews_articles_7d",
                "wiki_views_7d",
                "wiki_delta_4w_pct",
                "trends_score_fr",
                "youtube_views_7d",
                "momentum_signal",
            ]
        ],
        use_container_width=True,
        hide_index=True,
    )

with tab_detail:
    if not filtered_weekly.empty:
        choices = {f"[{r['category']}] {r['name']}": r["entity_id"] for _, r in filtered_weekly.iterrows()}
        chosen_eid = choices[st.selectbox("Entité", list(choices.keys()))]

        left, right = st.columns(2)
        with left:
            st.markdown("**Wikipédia FR (vues 7j)**")
            sub = attention_df[
                (attention_df["entity_id"] == chosen_eid)
                & (attention_df["platform"] == "wikipedia")
                & (attention_df["metric_name"] == "views_7d")
            ]
            if not sub.empty:
                st.line_chart(sub.set_index("collected_at")["metric_value"])
            else:
                st.info("Aucune donnée Wikipédia.")

        with right:
            st.markdown("**Répartition par journal (7j)**")
            pb = press_breakdown_df[press_breakdown_df["entity_id"] == chosen_eid]
            if not pb.empty:
                st.bar_chart(pb.set_index("source_name")["mentions_7d"])
            else:
                st.info("Aucune mention presse détaillée sur 7j.")
