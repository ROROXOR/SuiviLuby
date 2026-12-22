"""Tableau de bord local Streamlit pour SuiviLuby (Hype Observatory).

Lancement : streamlit run dashboard.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from src.analyzer import build_category_base100_series, build_weekly_item_report, _load_tables
from src.config import DATA_DIR, DB_PATH

st.set_page_config(page_title="SuiviLuby — Observatoire Multi-Marchés", layout="wide")

st.title("SuiviLuby — Observatoire Multi-Marchés")
st.caption("Suivi hebdomadaire local-first : Prix · Google Trends · YouTube · Reddit")

# Sélecteur de base (réelle vs démo)
demo_db = DATA_DIR / "demo_hype_tracker.db"
db_options: dict[str, Path] = {"Base réelle (hype_tracker.db)": DB_PATH}
if demo_db.exists():
    db_options["Base démo (demo_hype_tracker.db)"] = demo_db

selected_label = st.sidebar.selectbox("Base SQLite", list(db_options.keys()))
active_db = db_options[selected_label]

if not active_db.exists():
    st.warning(
        f"Base introuvable : `{active_db}`.\n\n"
        "Exécute `python main.py` pour lancer une collecte réelle, ou `python main.py --seed-demo` "
        "pour générer 10 semaines de données de démonstration."
    )
    st.stop()

items_df, prices_df, attention_df = _load_tables(active_db)
weekly_df = build_weekly_item_report(items_df, prices_df, attention_df)
cat_base100_df = build_category_base100_series(items_df, prices_df, attention_df)

categories = sorted(items_df["category"].dropna().unique().tolist())
chosen_cats = st.sidebar.multiselect("Catégories", categories, default=categories)

filtered_weekly = weekly_df[weekly_df["category"].isin(chosen_cats)]
filtered_cat = cat_base100_df[cat_base100_df["category"].isin(chosen_cats)]

# KPIs de tête
col1, col2, col3, col4 = st.columns(4)
col1.metric("Références suivies", len(filtered_weekly))
col2.metric(
    "Alertes retournement",
    int((filtered_weekly["divergence_signal"] == "RETOURNEMENT_POTENTIEL").sum()),
)
col3.metric(
    "Alertes surchauffe",
    int((filtered_weekly["divergence_signal"] == "SURCHAUFFE_SPECULATIVE").sum()),
)
avg_overheat = filtered_weekly["trends_overheating_ratio"].dropna().mean()
col4.metric("Ratio surchauffe moyen", f"{avg_overheat:.2f}" if pd.notna(avg_overheat) else "—")

st.divider()

# 1. Comparaison inter-marchés en Base 100
st.subheader("Comparaison inter-marchés (Base 100)")
metric_map = {
    "Prix (Base 100)": "price_base100",
    "Google Trends — Culture (Base 100)": "trends_culture_base100",
    "Google Trends — Finance (Base 100)": "trends_finance_base100",
    "YouTube — Vues 7j (Base 100)": "youtube_views_base100",
    "Reddit — Posts 7j (Base 100)": "reddit_posts_base100",
}
chosen_metric_label = st.selectbox("Signal à comparer en base 100", list(metric_map.keys()))
metric_col = metric_map[chosen_metric_label]

if not filtered_cat.empty and filtered_cat[metric_col].notna().any():
    pivot = filtered_cat.pivot(index="week", columns="category", values=metric_col)
    st.line_chart(pivot)
else:
    st.info("Pas encore assez d'historique pour tracer la série base 100 sur ce signal.")

st.divider()

# 2. Tableau synthétique par référence
st.subheader("Baromètre hebdomadaire par référence")
st.dataframe(
    filtered_weekly[
        [
            "category",
            "name",
            "tier",
            "latest_price",
            "currency",
            "price_delta_30d_pct",
            "price_delta_90d_pct",
            "trends_score_culture",
            "trends_score_finance",
            "trends_overheating_ratio",
            "youtube_views_7d",
            "content_velocity_4w",
            "reddit_posts_7d",
            "divergence_signal",
        ]
    ],
    use_container_width=True,
    hide_index=True,
)

# 3. Drill-down par item
st.divider()
st.subheader("Détail historique d'une référence")
if not filtered_weekly.empty:
    item_choices = {
        f"[{row['category']}] {row['name']} ({row['item_id']})": row["item_id"]
        for _, row in filtered_weekly.iterrows()
    }
    chosen_item_label = st.selectbox("Référence", list(item_choices.keys()))
    chosen_item_id = item_choices[chosen_item_label]

    left, right = st.columns(2)
    with left:
        st.markdown("**Historique Prix**")
        ip = prices_df[prices_df["item_id"] == chosen_item_id] if not prices_df.empty else pd.DataFrame()
        if not ip.empty:
            st.line_chart(ip.set_index("collected_at")["price_value"])
        else:
            st.info("Aucun snapshot de prix pour cette référence.")

    with right:
        st.markdown("**Historique Google Trends (Culture vs Finance)**")
        ia = (
            attention_df[
                (attention_df["item_id"] == chosen_item_id)
                & (attention_df["platform"] == "google_trends")
            ]
            if not attention_df.empty
            else pd.DataFrame()
        )
        if not ia.empty:
            piv_trends = ia.pivot_table(
                index="collected_at", columns="metric_name", values="metric_value", aggfunc="last"
            )
            st.line_chart(piv_trends)
        else:
            st.info("Aucun snapshot Google Trends pour cette référence.")
