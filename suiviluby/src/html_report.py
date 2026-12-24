"""Générateur d'interface HTML statique autonome (zéro serveur, 100 % offline, SVG interactif)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from suiviluby.src.config import HTML_REPORT_PATH

logger = logging.getLogger("suiviluby.html")


def _clean_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    if df.empty:
        return []
    records = df.where(pd.notna(df), None).to_dict(orient="records")
    cleaned: list[dict[str, Any]] = []
    for row in records:
        item: dict[str, Any] = {}
        for k, v in row.items():
            if pd.isna(v) if not isinstance(v, (list, dict)) else False:
                item[k] = None
            elif hasattr(v, "isoformat"):
                item[k] = v.isoformat()
            else:
                item[k] = v
        cleaned.append(item)
    return cleaned


def _build_item_histories(
    prices_df: pd.DataFrame,
    attention_df: pd.DataFrame,
) -> dict[str, dict[str, Any]]:
    histories: dict[str, dict[str, Any]] = {}

    if not prices_df.empty:
        for item_id, grp in prices_df.sort_values("collected_at").groupby("item_id"):
            histories.setdefault(str(item_id), {"prices": [], "trends": []})["prices"] = [
                {
                    "date": str(r["collected_at"]),
                    "value": round(float(r["price_value"]), 2),
                    "currency": str(r.get("currency") or "EUR"),
                }
                for _, r in grp.iterrows()
                if pd.notna(r["price_value"])
            ]

    if not attention_df.empty:
        trends = attention_df[attention_df["platform"] == "google_trends"]
        if not trends.empty:
            for item_id, grp in trends.groupby("item_id"):
                piv = (
                    grp.pivot_table(
                        index="collected_at",
                        columns="metric_name",
                        values="metric_value",
                        aggfunc="last",
                    )
                    .sort_index()
                )
                points = []
                for dt, row in piv.iterrows():
                    c = row.get("score_culture")
                    f = row.get("score_finance")
                    points.append(
                        {
                            "date": str(dt),
                            "culture": round(float(c), 2) if pd.notna(c) else None,
                            "finance": round(float(f), 2) if pd.notna(f) else None,
                        }
                    )
                histories.setdefault(str(item_id), {"prices": [], "trends": []})["trends"] = points

    return histories


def generate_html_dashboard(
    *,
    weekly_df: pd.DataFrame,
    categories_base100_df: pd.DataFrame,
    market_trends_df: pd.DataFrame,
    prices_df: pd.DataFrame,
    attention_df: pd.DataFrame,
    output_path: Path | str = HTML_REPORT_PATH,
    title: str = "SuiviLuby — Observatoire Multi-Marchés",
) -> Path:
    """Génère un tableau de bord HTML autonome (docs/index.html) sans serveur ni CDN."""
    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "weekly": _clean_records(weekly_df),
        "categories_base100": _clean_records(categories_base100_df),
        "market_trends": _clean_records(
            market_trends_df[["collected_at", "category", "query", "score"]]
            if not market_trends_df.empty
            else pd.DataFrame(columns=["collected_at", "category", "query", "score"])
        ),
        "histories": _build_item_histories(prices_df, attention_df),
    }

    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = _HTML_TEMPLATE.replace("__TITLE__", title).replace("__DATA_JSON__", safe_json)

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    logger.info("[HTML] Dashboard statique généré : %s", target)
    return target


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>__TITLE__</title>
  <style>
    :root {
      --bg: #0b1020;
      --surface: #121931;
      --surface-2: #192344;
      --border: #26335c;
      --text: #e8edf8;
      --muted: #93a3c7;
      --accent: #60a5fa;
      --ok: #34d399;
      --warn: #fbbf24;
      --danger: #f87171;
      --cool: #38bdf8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    .wrap { max-width: 1320px; margin: 0 auto; padding: 24px 20px 56px; }
    header {
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end;
      gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 20px;
    }
    h1 { margin: 0; font-size: 1.6rem; letter-spacing: -0.02em; }
    .subtitle { color: var(--muted); font-size: 0.9rem; margin-top: 4px; }
    .stamp { font-size: 0.82rem; color: var(--muted); background: var(--surface); padding: 6px 12px; border-radius: 999px; border: 1px solid var(--border); }

    .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; margin-bottom: 20px; }
    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
    .kpi-label { font-size: 0.78rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .kpi-val { font-size: 1.65rem; font-weight: 700; margin-top: 4px; }

    .filters { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 20px; }
    .pill {
      border: 1px solid var(--border); background: var(--surface); color: var(--text);
      padding: 6px 13px; border-radius: 999px; cursor: pointer; font-size: 0.85rem; transition: 0.15s;
    }
    .pill.active { background: var(--accent); color: #071126; border-color: var(--accent); font-weight: 600; }
    .search-box {
      margin-left: auto; background: var(--surface); border: 1px solid var(--border); color: var(--text);
      padding: 7px 12px; border-radius: 8px; font-size: 0.88rem; min-width: 220px;
    }

    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; margin-bottom: 20px; }
    .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
    .card-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
    .card h2 { margin: 0; font-size: 1.02rem; }
    select {
      background: var(--surface-2); color: var(--text); border: 1px solid var(--border);
      padding: 6px 10px; border-radius: 8px; font-size: 0.85rem;
    }

    .chart-box { width: 100%; min-height: 250px; position: relative; }
    .legend { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 8px; font-size: 0.8rem; color: var(--muted); }
    .legend span { display: inline-flex; align-items: center; gap: 6px; }
    .dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }

    .table-wrap { overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; font-size: 0.86rem; }
    th, td { padding: 10px 10px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }
    th { color: var(--muted); font-weight: 600; cursor: pointer; user-select: none; }
    th:hover { color: var(--text); }
    tbody tr { cursor: pointer; transition: background 0.12s; }
    tbody tr:hover { background: var(--surface-2); }
    tbody tr.selected { background: #1e2d57; }
    .num { text-align: right; font-variant-numeric: tabular-nums; }
    .pos { color: var(--ok); }
    .neg { color: var(--danger); }

    .badge {
      display: inline-block; padding: 3px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 600;
    }
    .b-RETOURNEMENT_POTENTIEL { background: rgba(251,191,36,0.18); color: var(--warn); border: 1px solid rgba(251,191,36,0.4); }
    .b-SURCHAUFFE_SPECULATIVE { background: rgba(248,113,113,0.18); color: var(--danger); border: 1px solid rgba(248,113,113,0.4); }
    .b-EXPANSION { background: rgba(52,211,153,0.18); color: var(--ok); border: 1px solid rgba(52,211,153,0.4); }
    .b-REFROIDISSEMENT { background: rgba(56,189,248,0.18); color: var(--cool); border: 1px solid rgba(56,189,248,0.4); }
    .b-NEUTRE, .b-DONNEES_INSUFFISANTES { background: rgba(147,163,199,0.15); color: var(--muted); border: 1px solid rgba(147,163,199,0.3); }

    .empty { color: var(--muted); padding: 48px 16px; text-align: center; font-size: 0.9rem; }
    .info {
      position: relative; display: inline-flex; align-items: center; justify-content: center;
      width: 16px; height: 16px; margin-left: 6px; border-radius: 50%;
      border: 1px solid var(--muted); color: var(--muted); font-size: 0.7rem; font-weight: 700;
      font-style: normal; cursor: help; vertical-align: middle; line-height: 1;
    }
    .info:hover, .info:focus { border-color: var(--accent); color: var(--accent); outline: none; }
    .info::after {
      content: attr(data-tip); position: absolute; left: 50%; top: calc(100% + 8px); transform: translateX(-50%);
      width: 260px; max-width: 75vw; padding: 8px 10px; border-radius: 8px;
      background: #070b17; border: 1px solid var(--border); color: var(--text);
      font-size: 0.76rem; font-weight: 400; line-height: 1.4; white-space: normal; text-align: left;
      box-shadow: 0 8px 24px rgba(0,0,0,0.45); opacity: 0; pointer-events: none; transition: opacity 0.12s; z-index: 60;
    }
    .info:hover::after, .info:focus::after { opacity: 1; }
    .info.tip-left::after { left: auto; right: 0; transform: none; }
    .info.tip-right::after { left: 0; transform: none; }
    details.methodo { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 10px 16px; margin-bottom: 18px; }
    details.methodo summary { cursor: pointer; font-weight: 600; font-size: 0.9rem; color: var(--accent); list-style: none; display: flex; align-items: center; gap: 8px; }
    details.methodo summary::-webkit-details-marker { display: none; }
    .methodo-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 12px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border); font-size: 0.82rem; color: var(--muted); }
    .methodo-grid h3 { margin: 0 0 4px; font-size: 0.86rem; color: var(--text); }
    .methodo-grid p { margin: 0; line-height: 1.45; }
    @media (max-width: 600px) { .grid-2 { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>__TITLE__</h1>
        <div class="subtitle">Observatoire local-first : Prix · Google Trends · YouTube · Reddit</div>
      </div>
      <div class="stamp" id="stamp"></div>
    </header>

    <details class="methodo">
      <summary><span class="info" style="margin:0;">i</span> Méthodologie : comment sont collectées et calculées les données ?</summary>
      <div class="methodo-grid">
        <div>
          <h3>Prix &amp; conversion EUR</h3>
          <p><b>Magic :</b> Scryfall API · <b>Pokémon :</b> TCGdex API (Cardmarket EUR) · <b>One Piece :</b> OPTCG API (USD convertis en EUR via Frankfurter/BCE). <b>Sneakers / Labubu / Scellé :</b> saisie manuelle (<code>manual_prices.csv</code> / Streamlit) ou eBay Browse API optionnelle. Alerte anomalie si variation hebdo ≥ ±50 %.</p>
        </div>
        <div>
          <h3>Google Trends (paires &amp; ancre 5 marchés)</h3>
          <p>Pour chaque objet, 1 appel groupé compare la requête <b>Culture</b> (passion) vs <b>Finance</b> (resell/prix) sur la même échelle 0–100 (moyenne des 7 derniers jours sur fenêtre 3 mois). Le ratio de surchauffe vaut <code>Finance / (Culture + 1)</code>. L'ancre inter-marchés compare les 5 marchés ensemble en 1 seul appel.</p>
        </div>
        <div>
          <h3>YouTube &amp; Reddit (7 jours)</h3>
          <p><b>YouTube :</b> API Data v3, nombre de vidéos publiées et cumul des vues sur 7j. <b>Reddit :</b> volume de posts sur 7j par subreddit (OAuth, JSON public ou repli automatique sur flux Atom <code>search/.rss</code> en cas de 403).</p>
        </div>
        <div>
          <h3>Base 100 &amp; Signaux de cycle</h3>
          <p><b>Base 100 :</b> chaque référence démarre à 100 sur sa première semaine non nulle, puis moyenne par marché. <b>Signaux :</b> <code>RETOURNEMENT_POTENTIEL</code> si prix proche du pic 90j mais attention en baisse ; <code>SURCHAUFFE_SPECULATIVE</code> si ratio ≥ 0,60.</p>
        </div>
      </div>
    </details>

    <section class="kpis" id="kpis"></section>

    <section class="filters">
      <div id="catPills" style="display:flex;gap:8px;flex-wrap:wrap;"></div>
      <input class="search-box" id="searchInput" type="search" placeholder="Filtrer une référence..." />
    </section>

    <section class="grid-2">
      <div class="card">
        <div class="card-head">
          <h2>Comparaison inter-marchés (Base 100)<span class="info tip-right" tabindex="0" data-tip="Chaque référence est ramenée à 100 sur sa première semaine non nulle, puis moyennée par marché pour comparer des actifs de prix très différents.">i</span></h2>
          <select id="metricSelect">
            <option value="price_base100">Prix (Base 100)</option>
            <option value="trends_culture_base100">Google Trends — Culture</option>
            <option value="trends_finance_base100">Google Trends — Finance</option>
            <option value="youtube_views_base100">YouTube — Vues 7j</option>
            <option value="reddit_posts_base100">Reddit — Posts 7j</option>
          </select>
        </div>
        <div class="chart-box" id="base100Chart"></div>
        <div class="legend" id="base100Legend"></div>
      </div>

      <div class="card">
        <div class="card-head">
          <h2>Part de voix inter-marchés (Google Trends 0–100)<span class="info tip-left" tabindex="0" data-tip="1 seule requête Google Trends groupant les 5 marchés ensemble (limite 5 termes) pour mesurer leur volume relatif sur la même échelle 0-100.">i</span></h2>
        </div>
        <div class="chart-box" id="marketChart"></div>
        <div class="legend" id="marketLegend"></div>
      </div>
    </section>

    <section class="card" style="margin-bottom:20px;">
      <div class="card-head">
        <h2>Baromètre hebdomadaire (clique une ligne pour le détail)<span class="info tip-right" tabindex="0" data-tip="Prix : Scryfall (Magic), TCGdex/Cardmarket (Pokémon), saisie manuelle EUR (Sneakers/One Piece/Labubu) + taux BCE · Attention : Google Trends (paires culture/finance), YouTube Data API v3 et Reddit (OAuth/JSON/RSS).">i</span></h2>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th data-sort="category">Catégorie</th>
              <th data-sort="name">Référence</th>
              <th data-sort="tier">Tier</th>
              <th data-sort="latest_price" class="num">Prix<span class="info" tabindex="0" data-tip="Prix EUR : Scryfall API (Magic, converti USD→EUR via BCE), TCGdex/Cardmarket (Pokémon), ou manual_prices.csv (Sneakers, One Piece, Labubu).">i</span></th>
              <th data-sort="price_delta_30d_pct" class="num">Δ 30j</th>
              <th data-sort="price_delta_90d_pct" class="num">Δ 90j</th>
              <th data-sort="trends_score_culture" class="num">Culture<span class="info" tabindex="0" data-tip="Moyenne 7j Google Trends sur la requête passion/collection, comparée dans le même appel à la requête Finance.">i</span></th>
              <th data-sort="trends_score_finance" class="num">Finance<span class="info" tabindex="0" data-tip="Moyenne 7j Google Trends sur la requête prix/resell (même échelle 0-100 que Culture).">i</span></th>
              <th data-sort="trends_overheating_ratio" class="num">Surchauffe<span class="info" tabindex="0" data-tip="Ratio Finance / (Culture + 1). Au-delà de 0,60, l'intérêt spéculatif domine l'intérêt organique.">i</span></th>
              <th data-sort="youtube_views_7d" class="num">Vues YT 7j<span class="info" tabindex="0" data-tip="Cumul des vues des vidéos publiées sur les 7 derniers jours (YouTube Data API v3).">i</span></th>
              <th data-sort="reddit_posts_7d" class="num">Posts Reddit<span class="info" tabindex="0" data-tip="Nombre de posts sur 7j dans les subreddits configurés (OAuth, JSON public ou repli Atom search/.rss).">i</span></th>
              <th data-sort="divergence_signal">Signal<span class="info tip-left" tabindex="0" data-tip="RETOURNEMENT_POTENTIEL : prix proche du pic 90j mais attention en baisse. SURCHAUFFE_SPECULATIVE : ratio ≥ 0,60. EXPANSION / REFROIDISSEMENT : prix et attention alignés.">i</span></th>
            </tr>
          </thead>
          <tbody id="tableBody"></tbody>
        </table>
      </div>
    </section>

    <section class="card" id="detailSection">
      <div class="card-head">
        <h2 id="detailTitle">Détail historique</h2>
      </div>
      <div class="grid-2" style="margin-bottom:0;">
        <div>
          <div style="font-size:0.85rem;color:var(--muted);margin-bottom:6px;">Évolution du prix</div>
          <div class="chart-box" id="detailPriceChart"></div>
        </div>
        <div>
          <div style="font-size:0.85rem;color:var(--muted);margin-bottom:6px;">Google Trends : Culture vs Finance</div>
          <div class="chart-box" id="detailTrendsChart"></div>
          <div class="legend" id="detailTrendsLegend"></div>
        </div>
      </div>
    </section>
  </div>

  <script>
    const DATA = __DATA_JSON__;
    const COLORS = {
      sneakers: "#60a5fa",
      pokemon: "#fbbf24",
      magic: "#a78bfa",
      one_piece: "#f87171",
      labubu: "#34d399",
    };
    const CAT_LABELS = {
      sneakers: "Sneakers",
      pokemon: "Pokémon",
      magic: "Magic",
      one_piece: "One Piece",
      labubu: "Labubu",
    };

    let selectedCat = "all";
    let searchTerm = "";
    let sortKey = "category";
    let sortAsc = true;
    let selectedItemId = DATA.weekly[0] ? DATA.weekly[0].item_id : null;

    document.getElementById("stamp").textContent = "Mis à jour : " + DATA.generated_at;

    function fmtNum(v, decimals = 2) {
      if (v === null || v === undefined || Number.isNaN(v)) return "—";
      return Number(v).toLocaleString("fr-FR", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    }
    function fmtInt(v) {
      if (v === null || v === undefined || Number.isNaN(v)) return "—";
      return Math.round(Number(v)).toLocaleString("fr-FR");
    }
    function fmtPct(v) {
      if (v === null || v === undefined || Number.isNaN(v)) return "—";
      const n = Number(v);
      const cls = n > 0 ? "pos" : n < 0 ? "neg" : "";
      return `<span class="${cls}">${n > 0 ? "+" : ""}${n.toFixed(1)}%</span>`;
    }

    function renderSVGLineChart(containerId, legendId, labels, seriesList, ySuffix = "") {
      const container = document.getElementById(containerId);
      const legend = legendId ? document.getElementById(legendId) : null;
      const validSeries = seriesList.filter(s => s.values.some(v => v !== null && v !== undefined));

      if (!labels.length || !validSeries.length) {
        container.innerHTML = '<div class="empty">Pas encore assez d’historique pour afficher cette courbe.</div>';
        if (legend) legend.innerHTML = "";
        return;
      }

      const W = 560, H = 240, padL = 48, padR = 16, padT = 16, padB = 34;
      const allVals = validSeries.flatMap(s => s.values.filter(v => v !== null && v !== undefined));
      let minV = Math.min(...allVals);
      let maxV = Math.max(...allVals);
      if (minV === maxV) { minV = minV * 0.9; maxV = maxV * 1.1 || 10; }
      const range = (maxV - minV) || 1;

      const xPos = i => padL + (labels.length === 1 ? (W - padL - padR) / 2 : (i / (labels.length - 1)) * (W - padL - padR));
      const yPos = v => padT + (1 - (v - minV) / range) * (H - padT - padB);

      let grid = "";
      for (let t = 0; t <= 4; t++) {
        const val = minV + (range * t) / 4;
        const y = yPos(val);
        grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#243054" stroke-dasharray="3,3" />`;
        grid += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="#93a3c7" font-size="11">${val.toFixed(0)}${ySuffix}</text>`;
      }

      const step = Math.max(1, Math.ceil(labels.length / 5));
      let xTicks = "";
      labels.forEach((lbl, idx) => {
        if (idx % step === 0 || idx === labels.length - 1) {
          xTicks += `<text x="${xPos(idx)}" y="${H - 10}" text-anchor="middle" fill="#93a3c7" font-size="10">${lbl.slice(5)}</text>`;
        }
      });

      let paths = "";
      validSeries.forEach(s => {
        let d = "";
        s.values.forEach((v, idx) => {
          if (v === null || v === undefined) return;
          d += (d === "" ? "M" : "L") + `${xPos(idx).toFixed(1)},${yPos(v).toFixed(1)} `;
        });
        paths += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" />`;
        s.values.forEach((v, idx) => {
          if (v === null || v === undefined) return;
          paths += `<circle cx="${xPos(idx).toFixed(1)}" cy="${yPos(v).toFixed(1)}" r="3.4" fill="${s.color}"><title>${s.label} (${labels[idx]}) : ${fmtNum(v)}${ySuffix}</title></circle>`;
        });
      });

      container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">${grid}${xTicks}${paths}</svg>`;
      if (legend) {
        legend.innerHTML = validSeries.map(s => `<span><i class="dot" style="background:${s.color}"></i>${s.label}</span>`).join("");
      }
    }

    function filteredWeekly() {
      return DATA.weekly.filter(r => {
        if (selectedCat !== "all" && r.category !== selectedCat) return false;
        if (searchTerm && !(r.name.toLowerCase().includes(searchTerm) || r.item_id.toLowerCase().includes(searchTerm))) return false;
        return true;
      });
    }

    function renderKPIs(rows) {
      const ret = rows.filter(r => r.divergence_signal === "RETOURNEMENT_POTENTIEL").length;
      const sur = rows.filter(r => r.divergence_signal === "SURCHAUFFE_SPECULATIVE").length;
      const ratios = rows.map(r => r.trends_overheating_ratio).filter(v => v !== null && v !== undefined);
      const avgRatio = ratios.length ? ratios.reduce((a, b) => a + b, 0) / ratios.length : null;

      document.getElementById("kpis").innerHTML = `
        <div class="kpi"><div class="kpi-label">Références suivies</div><div class="kpi-val">${rows.length}</div></div>
        <div class="kpi"><div class="kpi-label">Alertes retournement</div><div class="kpi-val" style="color:var(--warn)">${ret}</div></div>
        <div class="kpi"><div class="kpi-label">Alertes surchauffe</div><div class="kpi-val" style="color:var(--danger)">${sur}</div></div>
        <div class="kpi"><div class="kpi-label">Ratio surchauffe moyen</div><div class="kpi-val">${avgRatio !== null ? avgRatio.toFixed(2) : "—"}</div></div>
      `;
    }

    function renderBase100() {
      const metric = document.getElementById("metricSelect").value;
      const rows = DATA.categories_base100.filter(r => selectedCat === "all" || r.category === selectedCat);
      const weeks = [...new Set(rows.map(r => r.week))].sort();
      const cats = [...new Set(rows.map(r => r.category))].sort();
      const series = cats.map(cat => {
        const byWeek = Object.fromEntries(rows.filter(r => r.category === cat).map(r => [r.week, r[metric]]));
        return {
          label: CAT_LABELS[cat] || cat,
          color: COLORS[cat] || "#94a3b8",
          values: weeks.map(w => byWeek[w] ?? null),
        };
      });
      renderSVGLineChart("base100Chart", "base100Legend", weeks, series);
    }

    function renderMarketTrends() {
      const rows = DATA.market_trends.filter(r => selectedCat === "all" || r.category === selectedCat);
      const dates = [...new Set(rows.map(r => r.collected_at))].sort();
      const cats = [...new Set(rows.map(r => r.category))].sort();
      const series = cats.map(cat => {
        const byDate = Object.fromEntries(rows.filter(r => r.category === cat).map(r => [r.collected_at, r.score]));
        return {
          label: CAT_LABELS[cat] || cat,
          color: COLORS[cat] || "#94a3b8",
          values: dates.map(d => byDate[d] ?? null),
        };
      });
      renderSVGLineChart("marketChart", "marketLegend", dates, series);
    }

    function renderDetail(itemId) {
      const item = DATA.weekly.find(r => r.item_id === itemId);
      if (!item) return;
      selectedItemId = itemId;
      document.getElementById("detailTitle").textContent = `Détail historique — [${CAT_LABELS[item.category] || item.category}] ${item.name}`;

      const hist = DATA.histories[itemId] || { prices: [], trends: [] };
      renderSVGLineChart(
        "detailPriceChart",
        null,
        hist.prices.map(p => p.date),
        [{ label: "Prix", color: COLORS[item.category] || "#60a5fa", values: hist.prices.map(p => p.value) }],
        "€"
      );
      renderSVGLineChart(
        "detailTrendsChart",
        "detailTrendsLegend",
        hist.trends.map(t => t.date),
        [
          { label: "Culture", color: "#60a5fa", values: hist.trends.map(t => t.culture) },
          { label: "Finance / Resell", color: "#f87171", values: hist.trends.map(t => t.finance) },
        ]
      );
    }

    function renderTable(rows) {
      const sorted = [...rows].sort((a, b) => {
        const va = a[sortKey], vb = b[sortKey];
        if (va === null || va === undefined) return 1;
        if (vb === null || vb === undefined) return -1;
        if (typeof va === "number" && typeof vb === "number") return sortAsc ? va - vb : vb - va;
        return sortAsc ? String(va).localeCompare(String(vb)) : String(vb).localeCompare(String(va));
      });

      const tbody = document.getElementById("tableBody");
      tbody.innerHTML = sorted.map(r => `
        <tr data-id="${r.item_id}" class="${r.item_id === selectedItemId ? "selected" : ""}">
          <td><span style="color:${COLORS[r.category] || "#fff"};font-weight:600;">${CAT_LABELS[r.category] || r.category}</span></td>
          <td>${r.name}</td>
          <td style="color:var(--muted)">${r.tier || "—"}</td>
          <td class="num">${r.latest_price !== null ? fmtNum(r.latest_price) + " " + (r.currency || "EUR") : "—"}</td>
          <td class="num">${fmtPct(r.price_delta_30d_pct)}</td>
          <td class="num">${fmtPct(r.price_delta_90d_pct)}</td>
          <td class="num">${fmtNum(r.trends_score_culture, 1)}</td>
          <td class="num">${fmtNum(r.trends_score_finance, 1)}</td>
          <td class="num">${fmtNum(r.trends_overheating_ratio, 2)}</td>
          <td class="num">${fmtInt(r.youtube_views_7d)}</td>
          <td class="num">${fmtInt(r.reddit_posts_7d)}</td>
          <td><span class="badge b-${r.divergence_signal}">${r.divergence_signal}</span></td>
        </tr>
      `).join("");

      tbody.querySelectorAll("tr").forEach(tr => {
        tr.addEventListener("click", () => {
          renderDetail(tr.dataset.id);
          renderAll();
        });
      });
    }

    function renderPills() {
      const cats = ["all", ...new Set(DATA.weekly.map(r => r.category))];
      const el = document.getElementById("catPills");
      el.innerHTML = cats.map(c => `
        <button class="pill ${c === selectedCat ? "active" : ""}" data-cat="${c}">
          ${c === "all" ? "Tous les marchés" : (CAT_LABELS[c] || c)}
        </button>
      `).join("");
      el.querySelectorAll("button").forEach(btn => {
        btn.addEventListener("click", () => {
          selectedCat = btn.dataset.cat;
          renderAll();
        });
      });
    }

    function renderAll() {
      const rows = filteredWeekly();
      renderPills();
      renderKPIs(rows);
      renderBase100();
      renderMarketTrends();
      renderTable(rows);
      if (selectedItemId && !rows.some(r => r.item_id === selectedItemId) && rows[0]) {
        selectedItemId = rows[0].item_id;
      }
      if (selectedItemId) renderDetail(selectedItemId);
    }

    document.getElementById("metricSelect").addEventListener("change", renderBase100);
    document.getElementById("searchInput").addEventListener("input", e => {
      searchTerm = e.target.value.trim().toLowerCase();
      renderAll();
    });
    document.querySelectorAll("th[data-sort]").forEach(th => {
      th.addEventListener("click", e => {
        if (e.target.classList.contains("info")) return;
        const k = th.dataset.sort;
        if (sortKey === k) sortAsc = !sortAsc;
        else { sortKey = k; sortAsc = true; }
        renderAll();
      });
    });

    renderAll();
  </script>
</body>
</html>
"""
