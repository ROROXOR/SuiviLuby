"""Tableau de bord local Streamlit pour SuiviLuby (Hype Observatory).

Lancement : streamlit run dashboard.py
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import pandas as pd
import streamlit as st

from suiviluby.src.analyzer import (
    _load_tables,
    build_category_base100_series,
    build_weekly_item_report,
)
from suiviluby.src.config import DATA_DIR, DB_PATH, MANUAL_PRICES_CSV_PATH, today_iso
from suiviluby.src.db import insert_price_snapshot, price_snapshot_exists

st.set_page_config(page_title="SuiviLuby — Observatoire Multi-Marchés", layout="wide")

st.title("SuiviLuby — Observatoire Multi-Marchés")
st.caption("Suivi hebdomadaire local-first : Prix · Google Trends · YouTube · Reddit")

demo_db = DATA_DIR / "demo_hype_tracker.db"
db_options: dict[str, Path] = {"Base réelle (hype_tracker.db)": DB_PATH}
if demo_db.exists():
    db_options["Base démo (demo_hype_tracker.db)"] = demo_db

selected_label = st.sidebar.selectbox("Base SQLite", list(db_options.keys()))
active_db = db_options[selected_label]
is_real_db = active_db == DB_PATH

if not active_db.exists():
    st.warning(
        f"Base introuvable : `{active_db}`.\n\n"
        "Exécute `python main.py` pour lancer une collecte réelle, ou `python main.py --seed-demo` "
        "pour générer 10 semaines de données de démonstration."
    )
    st.stop()

items_df, prices_df, attention_df, market_trends_df = _load_tables(active_db)
weekly_df = build_weekly_item_report(items_df, prices_df, attention_df)
cat_base100_df = build_category_base100_series(items_df, prices_df, attention_df)

categories = sorted(items_df["category"].dropna().unique().tolist())
chosen_cats = st.sidebar.multiselect("Catégories", categories, default=categories)

filtered_weekly = weekly_df[weekly_df["category"].isin(chosen_cats)]
filtered_cat = cat_base100_df[cat_base100_df["category"].isin(chosen_cats)]

tab_overview, tab_drilldown, tab_quick_entry = st.tabs(
    ["Vue d'ensemble", "Détail par référence", "Saisie rapide des prix (2 min)"]
)

with tab_overview:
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

    if not market_trends_df.empty:
        st.subheader("Part de voix relative inter-marchés (Google Trends 0–100)")
        mt_filtered = market_trends_df[market_trends_df["category"].isin(chosen_cats)]
        if not mt_filtered.empty:
            mt_piv = mt_filtered.pivot_table(
                index="collected_at", columns="category", values="score", aggfunc="last"
            )
            st.line_chart(mt_piv)

    st.divider()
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

with tab_drilldown:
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

with tab_quick_entry:
    st.subheader("Saisie rapide des prix manuels")
    st.caption(
        "Permet de saisir en 60 secondes les prix des références en mode `manual` "
        "(Sneakers, One Piece, Labubu) et de les enregistrer dans `config/manual_prices.csv` + SQLite."
    )

    manual_items = items_df[
        items_df["price_source_url_or_id"].fillna("manual").str.lower().eq("manual")
    ].copy()

    if manual_items.empty:
        st.info("Toutes les références actives utilisent déjà une source de prix automatique.")
    else:
        entry_date = st.date_input("Date du relevé", value=pd.to_datetime(today_iso())).isoformat()
        latest_price_map = (
            weekly_df.set_index("item_id")["latest_price"].to_dict()
            if not weekly_df.empty
            else {}
        )

        editor_df = pd.DataFrame(
            {
                "item_id": manual_items["item_id"],
                "category": manual_items["category"],
                "name": manual_items["name"],
                "source": "manual",
                "currency": "EUR",
                "price_type": "median_sold",
                "dernier_prix_connu": [latest_price_map.get(i) for i in manual_items["item_id"]],
                "price_value": [None] * len(manual_items),
                "active_listings_count": [None] * len(manual_items),
                "sold_30d_count": [None] * len(manual_items),
            }
        )

        edited = st.data_editor(
            editor_df,
            disabled=["item_id", "category", "name", "dernier_prix_connu"],
            use_container_width=True,
            hide_index=True,
        )

        if st.button("Enregistrer les prix saisis", type="primary"):
            saved = 0
            MANUAL_PRICES_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
            file_exists = MANUAL_PRICES_CSV_PATH.exists() and MANUAL_PRICES_CSV_PATH.stat().st_size > 0

            with MANUAL_PRICES_CSV_PATH.open("a", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                if not file_exists:
                    writer.writerow(
                        [
                            "collected_at",
                            "item_id",
                            "source",
                            "currency",
                            "price_type",
                            "price_value",
                            "active_listings_count",
                            "sold_30d_count",
                        ]
                    )

                for _, row in edited.iterrows():
                    val = row["price_value"]
                    if pd.isna(val) or val is None or str(val).strip() == "":
                        continue
                    price_val = float(val)
                    listings = None if pd.isna(row["active_listings_count"]) else int(row["active_listings_count"])
                    sold = None if pd.isna(row["sold_30d_count"]) else int(row["sold_30d_count"])
                    src_name = str(row["source"] or "manual").strip()
                    cur = str(row["currency"] or "EUR").strip().upper()
                    ptype = str(row["price_type"] or "median_sold").strip()

                    if is_real_db:
                        writer.writerow(
                            [entry_date, row["item_id"], src_name, cur, ptype, price_val, listings or "", sold or ""]
                        )
                    if not price_snapshot_exists(
                        collected_at=entry_date,
                        item_id=row["item_id"],
                        source=src_name,
                        price_type=ptype,
                        db_path=active_db,
                    ):
                        insert_price_snapshot(
                            collected_at=entry_date,
                            item_id=row["item_id"],
                            source=src_name,
                            currency=cur,
                            price_type=ptype,
                            price_value=price_val,
                            active_listings_count=listings,
                            sold_30d_count=sold,
                            db_path=active_db,
                        )
                    saved += 1

            if saved:
                st.success(f"{saved} prix enregistrés avec succès ! Recharge la page ou relance `python main.py --sources none` pour mettre à jour les exports.")
            else:
                st.info("Aucun prix renseigné dans la colonne `price_value`.")
