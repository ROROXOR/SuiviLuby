"""Générateur d'interface HTML statique autonome pour SuiviPoliti (SVG pur, 0 CDN)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from suivipoliti.src.config import HTML_REPORT_PATH

logger = logging.getLogger("suivipoliti.html")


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


def _build_histories(attention_df: pd.DataFrame) -> dict[str, dict[str, list[dict[str, Any]]]]:
    histories: dict[str, dict[str, list[dict[str, Any]]]] = {}
    if attention_df.empty:
        return histories

    specs = [
        ("press_rss", "mentions_7d", "press"),
        ("wikipedia", "views_7d", "wiki"),
        ("google_trends", "score_normalized_fr", "trends"),
        ("youtube", "views_7d", "youtube"),
    ]
    for platform, metric, key in specs:
        sub = attention_df[(attention_df["platform"] == platform) & (attention_df["metric_name"] == metric)]
        if sub.empty:
            continue
        for eid, grp in sub.sort_values("collected_at").groupby("entity_id"):
            histories.setdefault(str(eid), {})[key] = [
                {"date": str(r["collected_at"]), "value": round(float(r["metric_value"]), 2)}
                for _, r in grp.iterrows()
                if pd.notna(r["metric_value"])
            ]
    return histories


def generate_html_dashboard(
    *,
    weekly_df: pd.DataFrame,
    base100_df: pd.DataFrame,
    press_breakdown_df: pd.DataFrame,
    attention_df: pd.DataFrame,
    output_path: Path | str = HTML_REPORT_PATH,
    title: str = "SuiviPoliti — Observatoire Politique FR",
) -> Path:
    """Génère docs/suivipoliti/index.html autonome."""
    breakdown_by_entity: dict[str, list[dict[str, Any]]] = {}
    if not press_breakdown_df.empty:
        for eid, grp in press_breakdown_df.groupby("entity_id"):
            breakdown_by_entity[str(eid)] = [
                {"source": str(r["source_name"]), "mentions": int(r["mentions_7d"])}
                for _, r in grp.iterrows()
            ]

    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "weekly": _clean_records(weekly_df),
        "base100": _clean_records(base100_df),
        "press_breakdown": breakdown_by_entity,
        "histories": _build_histories(attention_df),
    }

    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = _HTML_TEMPLATE.replace("__TITLE__", title).replace("__DATA_JSON__", safe_json)

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    logger.info("[HTML] Dashboard SuiviPoliti généré : %s", target)
    return target


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>__TITLE__</title>
  <style>
    :root {
      --bg: #0b1020; --surface: #121931; --surface-2: #192344; --border: #26335c;
      --text: #e8edf8; --muted: #93a3c7; --accent: #60a5fa;
      --ok: #34d399; --warn: #fbbf24; --danger: #f87171; --cool: #38bdf8;
    }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif; background: var(--bg); color: var(--text); line-height: 1.45; }
    .wrap { max-width: 1340px; margin: 0 auto; padding: 24px 20px 56px; }
    header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 20px; }
    h1 { margin: 0; font-size: 1.6rem; }
    .subtitle { color: var(--muted); font-size: 0.9rem; margin-top: 4px; }
    .stamp { font-size: 0.82rem; color: var(--muted); background: var(--surface); padding: 6px 12px; border-radius: 999px; border: 1px solid var(--border); }
    .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; margin-bottom: 20px; }
    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
    .kpi-label { font-size: 0.78rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .kpi-val { font-size: 1.55rem; font-weight: 700; margin-top: 4px; }
    .filters { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 20px; }
    .pill { border: 1px solid var(--border); background: var(--surface); color: var(--text); padding: 6px 13px; border-radius: 999px; cursor: pointer; font-size: 0.85rem; }
    .pill.active { background: var(--accent); color: #071126; border-color: var(--accent); font-weight: 600; }
    .search-box { margin-left: auto; background: var(--surface); border: 1px solid var(--border); color: var(--text); padding: 7px 12px; border-radius: 8px; font-size: 0.88rem; min-width: 220px; }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; margin-bottom: 20px; }
    .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
    .card-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
    .card h2 { margin: 0; font-size: 1.02rem; }
    select { background: var(--surface-2); color: var(--text); border: 1px solid var(--border); padding: 6px 10px; border-radius: 8px; font-size: 0.85rem; }
    .chart-box { width: 100%; min-height: 240px; }
    .legend { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 8px; font-size: 0.8rem; color: var(--muted); }
    .legend span { display: inline-flex; align-items: center; gap: 6px; }
    .dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
    .table-wrap { overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; font-size: 0.86rem; }
    th, td { padding: 10px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }
    th { color: var(--muted); font-weight: 600; cursor: pointer; user-select: none; }
    tbody tr { cursor: pointer; }
    tbody tr:hover { background: var(--surface-2); }
    tbody tr.selected { background: #1e2d57; }
    .num { text-align: right; font-variant-numeric: tabular-nums; }
    .pos { color: var(--ok); }
    .neg { color: var(--danger); }
    .badge { display: inline-block; padding: 3px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 600; }
    .b-PIC_MEDIATIQUE { background: rgba(251,191,36,0.18); color: var(--warn); border: 1px solid rgba(251,191,36,0.4); }
    .b-EN_HAUSSE { background: rgba(52,211,153,0.18); color: var(--ok); border: 1px solid rgba(52,211,153,0.4); }
    .b-EN_BAISSE { background: rgba(248,113,113,0.18); color: var(--danger); border: 1px solid rgba(248,113,113,0.4); }
    .b-STABLE, .b-DONNEES_INSUFFISANTES { background: rgba(147,163,199,0.15); color: var(--muted); border: 1px solid rgba(147,163,199,0.3); }
    .bar-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; font-size: 0.85rem; }
    .bar-label { width: 120px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .bar-track { flex: 1; background: var(--surface-2); height: 10px; border-radius: 999px; overflow: hidden; }
    .bar-fill { height: 100%; background: var(--accent); border-radius: 999px; }
    .empty { color: var(--muted); padding: 40px 16px; text-align: center; font-size: 0.9rem; }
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
    @media (max-width: 600px) { .grid-2 { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>__TITLE__</h1>
        <div class="subtitle">Presse française (RSS + Google News) · Wikipédia FR · Google Trends FR · YouTube FR</div>
      </div>
      <div class="stamp" id="stamp"></div>
    </header>

    <section class="kpis" id="kpis"></section>

    <h2 style="margin:0 0 12px;font-size:1.15rem;color:var(--accent);">Candidats à la présidentielle</h2>
    <section class="grid-2">
      <div class="card">
        <div class="card-head">
          <h2>Évolution Candidats (Base 100 par famille)<span class="info tip-right" tabindex="0" data-tip="Chaque candidat démarre à 100 sur sa première semaine non nulle, puis on fait la moyenne par famille politique pour comparer les dynamiques sans effet de taille.">i</span></h2>
          <select id="candMetricSelect">
            <option value="press_base100">Presse FR — Mentions 7j</option>
            <option value="wiki_base100">Wikipédia FR — Vues 7j</option>
            <option value="trends_base100">Google Trends FR</option>
            <option value="youtube_base100">YouTube FR — Vues 7j</option>
          </select>
        </div>
        <div class="chart-box" id="candBase100Chart"></div>
        <div class="legend" id="candBase100Legend"></div>
      </div>

      <div class="card">
        <div class="card-head">
          <h2>Part de voix Presse 7j — Candidats (%)<span class="info tip-left" tabindex="0" data-tip="Mentions dans 11 flux RSS directs de journaux français (collecte quotidienne dédupliquée par URL sur 7j). Le % est calculé uniquement parmi les candidats suivis.">i</span></h2>
        </div>
        <div id="candPressTopBars"></div>
      </div>
    </section>

    <h2 style="margin:0 0 12px;font-size:1.15rem;color:var(--ok);">Partis politiques</h2>
    <section class="grid-2">
      <div class="card">
        <div class="card-head">
          <h2>Évolution Partis (Base 100 par famille)<span class="info tip-right" tabindex="0" data-tip="Chaque parti démarre à 100 sur sa première semaine non nulle, puis moyenne par famille politique. Permet de voir qui accélère ou ralentit sur 4+ semaines.">i</span></h2>
          <select id="partiMetricSelect">
            <option value="press_base100">Presse FR — Mentions 7j</option>
            <option value="wiki_base100">Wikipédia FR — Vues 7j</option>
            <option value="trends_base100">Google Trends FR</option>
            <option value="youtube_base100">YouTube FR — Vues 7j</option>
          </select>
        </div>
        <div class="chart-box" id="partiBase100Chart"></div>
        <div class="legend" id="partiBase100Legend"></div>
      </div>

      <div class="card">
        <div class="card-head">
          <h2>Part de voix Presse 7j — Partis (%)<span class="info tip-left" tabindex="0" data-tip="Mentions dans 11 flux RSS directs de journaux français (sigles courts RN/PS/LR/LFI/PCF/UPR détectés en casse stricte). Le % est calculé uniquement parmi les partis suivis.">i</span></h2>
        </div>
        <div id="partiPressTopBars"></div>
      </div>
    </section>

    <section class="filters">
      <div id="catPills" style="display:flex;gap:8px;flex-wrap:wrap;"></div>
      <input class="search-box" id="searchInput" type="search" placeholder="Filtrer dans le tableau..." />
    </section>

    <section class="card" style="margin-bottom:20px;">
      <div class="card-head">
        <h2>Baromètre hebdomadaire (clique une ligne pour le détail)<span class="info tip-right" tabindex="0" data-tip="Presse 7j : 11 flux RSS directs (dédupliqués quotidiennement) · GNews 7j : Google News RSS FR · Wikipédia 7j : API Wikimedia Pageviews FR · Trends FR : Google Trends (geo=FR) normalisé 0-100 via pivot « Assemblée nationale » · YT 7j : YouTube Data API v3 FR.">i</span></h2>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th data-sort="category">Type</th>
              <th data-sort="name">Entité</th>
              <th data-sort="press_mentions_7d" class="num">Presse 7j<span class="info" tabindex="0" data-tip="Nombre d'articles distincts mentionnant l'entité sur 7j dans les 11 flux RSS de journaux français.">i</span></th>
              <th data-sort="press_share_7d_pct" class="num">Part Presse</th>
              <th data-sort="press_sources_7d" class="num">Journaux<span class="info" tabindex="0" data-tip="Nombre de journaux distincts (sur 11) ayant mentionné l'entité sur 7j.">i</span></th>
              <th data-sort="gnews_articles_7d" class="num">GNews 7j<span class="info" tabindex="0" data-tip="Articles trouvés sur 7j via Google News RSS France (complément presse élargi).">i</span></th>
              <th data-sort="wiki_views_7d" class="num">Wikipédia 7j<span class="info" tabindex="0" data-tip="Pages vues réelles sur fr.wikipedia.org sur les 7 derniers jours complets (API Wikimedia).">i</span></th>
              <th data-sort="wiki_delta_4w_pct" class="num">Δ Wiki 4s</th>
              <th data-sort="trends_score_fr" class="num">Trends FR<span class="info" tabindex="0" data-tip="Google Trends France (geo=FR, 3 mois) comparé par lots de 4 + pivot « Assemblée nationale », renormalisé 0-100 par catégorie.">i</span></th>
              <th data-sort="youtube_views_7d" class="num">Vues YT 7j<span class="info" tabindex="0" data-tip="Cumul des vues des vidéos publiées sur 7j (YouTube Data API v3, région FR, langue fr).">i</span></th>
              <th data-sort="momentum_signal">Dynamique<span class="info tip-left" tabindex="0" data-tip="PIC_MEDIATIQUE : pic Wikipédia ≥ 2,5× la moyenne journalière ou +60%/4s. EN_HAUSSE / EN_BAISSE : ≥ 2 signaux à ±15% sur 4 sem.">i</span></th>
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
          <div style="font-size:0.85rem;color:var(--muted);margin-bottom:6px;">Wikipédia FR (vues 7j)</div>
          <div class="chart-box" id="detailWikiChart"></div>
        </div>
        <div>
          <div style="font-size:0.85rem;color:var(--muted);margin-bottom:6px;">Presse FR (mentions 7j) & Google Trends FR</div>
          <div class="chart-box" id="detailPressTrendsChart"></div>
          <div class="legend" id="detailPressTrendsLegend"></div>
        </div>
      </div>
      <div style="margin-top:16px;">
        <div style="font-size:0.85rem;color:var(--muted);margin-bottom:8px;">Répartition par journal (7 derniers jours)</div>
        <div id="detailPressSources"></div>
      </div>
    </section>
  </div>

  <script>
    const DATA = __DATA_JSON__;
    const FAMILY_COLORS = {
      gauche: "#f87171",
      centre: "#fbbf24",
      droite: "#60a5fa",
      droite_nationale: "#a78bfa",
      souverainiste: "#34d399",
      autre: "#94a3b8",
    };
    const CAT_LABELS = { parti: "Parti", candidat: "Candidat" };

    let selectedCat = DATA.weekly.some(r => r.category === "candidat") ? "candidat" : "parti";
    let searchTerm = "";
    let sortKey = "press_mentions_7d";
    let sortAsc = false;
    let selectedId = null;

    document.getElementById("stamp").textContent = "Mis à jour : " + DATA.generated_at;

    function fmtInt(v) { return (v === null || v === undefined || Number.isNaN(v)) ? "—" : Math.round(Number(v)).toLocaleString("fr-FR"); }
    function fmtNum(v, d = 1) { return (v === null || v === undefined || Number.isNaN(v)) ? "—" : Number(v).toLocaleString("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d }); }
    function fmtPct(v) {
      if (v === null || v === undefined || Number.isNaN(v)) return "—";
      const n = Number(v);
      const cls = n > 0 ? "pos" : n < 0 ? "neg" : "";
      return `<span class="${cls}">${n > 0 ? "+" : ""}${n.toFixed(1)}%</span>`;
    }

    function renderSVGLineChart(containerId, legendId, labels, seriesList) {
      const container = document.getElementById(containerId);
      const legend = legendId ? document.getElementById(legendId) : null;
      const valid = seriesList.filter(s => s.values.some(v => v !== null && v !== undefined));
      if (!labels.length || !valid.length) {
        container.innerHTML = '<div class="empty">Pas encore assez d’historique pour afficher cette courbe.</div>';
        if (legend) legend.innerHTML = "";
        return;
      }
      const W = 560, H = 230, padL = 52, padR = 16, padT = 16, padB = 34;
      const allVals = valid.flatMap(s => s.values.filter(v => v !== null && v !== undefined));
      let minV = Math.min(...allVals), maxV = Math.max(...allVals);
      if (minV === maxV) { minV *= 0.9; maxV = maxV * 1.1 || 10; }
      const range = (maxV - minV) || 1;
      const xPos = i => padL + (labels.length === 1 ? (W - padL - padR) / 2 : (i / (labels.length - 1)) * (W - padL - padR));
      const yPos = v => padT + (1 - (v - minV) / range) * (H - padT - padB);

      let grid = "";
      for (let t = 0; t <= 4; t++) {
        const val = minV + (range * t) / 4;
        const y = yPos(val);
        grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#243054" stroke-dasharray="3,3" />`;
        grid += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="#93a3c7" font-size="11">${Math.round(val).toLocaleString("fr-FR")}</text>`;
      }
      const step = Math.max(1, Math.ceil(labels.length / 5));
      let xTicks = "";
      labels.forEach((lbl, idx) => {
        if (idx % step === 0 || idx === labels.length - 1) {
          xTicks += `<text x="${xPos(idx)}" y="${H - 10}" text-anchor="middle" fill="#93a3c7" font-size="10">${lbl.slice(5)}</text>`;
        }
      });
      let paths = "";
      valid.forEach(s => {
        let d = "";
        s.values.forEach((v, idx) => {
          if (v === null || v === undefined) return;
          d += (d === "" ? "M" : "L") + `${xPos(idx).toFixed(1)},${yPos(v).toFixed(1)} `;
        });
        paths += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2.4" stroke-linecap="round" />`;
        s.values.forEach((v, idx) => {
          if (v === null || v === undefined) return;
          paths += `<circle cx="${xPos(idx).toFixed(1)}" cy="${yPos(v).toFixed(1)}" r="3.4" fill="${s.color}"><title>${s.label} (${labels[idx]}) : ${fmtNum(v)}</title></circle>`;
        });
      });
      container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">${grid}${xTicks}${paths}</svg>`;
      if (legend) legend.innerHTML = valid.map(s => `<span><i class="dot" style="background:${s.color}"></i>${s.label}</span>`).join("");
    }

    function filteredRows() {
      return DATA.weekly.filter(r => {
        if (r.category !== selectedCat) return false;
        if (searchTerm && !(r.name.toLowerCase().includes(searchTerm) || r.entity_id.toLowerCase().includes(searchTerm))) return false;
        return true;
      });
    }

    function renderKPIs() {
      const cands = DATA.weekly.filter(r => r.category === "candidat");
      const partis = DATA.weekly.filter(r => r.category === "parti");
      const pics = DATA.weekly.filter(r => r.momentum_signal === "PIC_MEDIATIQUE").length;
      const totalPress = DATA.weekly.reduce((acc, r) => acc + (r.press_mentions_7d || 0), 0);
      document.getElementById("kpis").innerHTML = `
        <div class="kpi"><div class="kpi-label">Candidats suivis</div><div class="kpi-val">${cands.length}</div></div>
        <div class="kpi"><div class="kpi-label">Partis suivis</div><div class="kpi-val">${partis.length}</div></div>
        <div class="kpi"><div class="kpi-label">Mentions Presse 7j</div><div class="kpi-val">${fmtInt(totalPress)}</div></div>
        <div class="kpi"><div class="kpi-label">Pics médiatiques</div><div class="kpi-val" style="color:var(--warn)">${pics}</div></div>
      `;
    }

    function renderBase100ForCategory(category, selectId, chartId, legendId) {
      const metric = document.getElementById(selectId).value;
      const rows = DATA.base100.filter(r => r.category === category);
      const weeks = [...new Set(rows.map(r => r.week))].sort();
      const families = [...new Set(rows.map(r => r.political_family))].sort();
      const series = families.map(fam => {
        const byWeek = {};
        weeks.forEach(w => {
          const vals = rows.filter(r => r.political_family === fam && r.week === w && r[metric] !== null).map(r => r[metric]);
          byWeek[w] = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
        });
        return { label: fam, color: FAMILY_COLORS[fam] || "#94a3b8", values: weeks.map(w => byWeek[w]) };
      });
      renderSVGLineChart(chartId, legendId, weeks, series);
    }

    function renderPressTopBarsForCategory(category, containerId) {
      const rows = DATA.weekly.filter(r => r.category === category && (r.press_mentions_7d || 0) > 0);
      const top = [...rows].sort((a, b) => (b.press_mentions_7d || 0) - (a.press_mentions_7d || 0)).slice(0, 10);
      const el = document.getElementById(containerId);
      if (!top.length) { el.innerHTML = '<div class="empty">Aucune mention presse enregistrée sur la fenêtre.</div>'; return; }
      const maxVal = top[0].press_mentions_7d || 1;
      el.innerHTML = top.map(r => `
        <div class="bar-row">
          <div class="bar-label" title="${r.name}">${r.name}</div>
          <div class="bar-track"><div class="bar-fill" style="width:${(r.press_mentions_7d / maxVal * 100).toFixed(1)}%;background:${FAMILY_COLORS[r.political_family] || "#60a5fa"}"></div></div>
          <div style="width:86px;text-align:right;font-variant-numeric:tabular-nums;">${fmtInt(r.press_mentions_7d)} (${fmtNum(r.press_share_7d_pct)}%)</div>
        </div>
      `).join("");
    }

    function renderDetail(eid) {
      const ent = DATA.weekly.find(r => r.entity_id === eid);
      if (!ent) return;
      selectedId = eid;
      document.getElementById("detailTitle").textContent = `Détail — [${CAT_LABELS[ent.category] || ent.category}] ${ent.name}`;
      const h = DATA.histories[eid] || {};
      const wiki = h.wiki || [];
      renderSVGLineChart("detailWikiChart", null, wiki.map(p => p.date), [{ label: "Wikipédia 7j", color: "#34d399", values: wiki.map(p => p.value) }]);

      const press = h.press || [];
      const trends = h.trends || [];
      const dates = [...new Set([...press.map(p => p.date), ...trends.map(t => t.date)])].sort();
      const pMap = Object.fromEntries(press.map(p => [p.date, p.value]));
      const tMap = Object.fromEntries(trends.map(t => [t.date, t.value]));
      renderSVGLineChart("detailPressTrendsChart", "detailPressTrendsLegend", dates, [
        { label: "Presse RSS (mentions 7j)", color: "#60a5fa", values: dates.map(d => pMap[d] ?? null) },
        { label: "Google Trends FR (0-100)", color: "#fbbf24", values: dates.map(d => tMap[d] ?? null) },
      ]);

      const sources = DATA.press_breakdown[eid] || [];
      const srcEl = document.getElementById("detailPressSources");
      if (!sources.length) {
        srcEl.innerHTML = '<div style="color:var(--muted);font-size:0.85rem;">Aucune mention détaillée par journal sur les 7 derniers jours.</div>';
      } else {
        const maxM = sources[0].mentions || 1;
        srcEl.innerHTML = sources.map(s => `
          <div class="bar-row">
            <div class="bar-label">${s.source}</div>
            <div class="bar-track"><div class="bar-fill" style="width:${(s.mentions / maxM * 100).toFixed(1)}%"></div></div>
            <div style="width:45px;text-align:right;">${s.mentions}</div>
          </div>
        `).join("");
      }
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
        <tr data-id="${r.entity_id}" class="${r.entity_id === selectedId ? "selected" : ""}">
          <td><span style="color:${FAMILY_COLORS[r.political_family] || "#fff"};font-weight:600;">${CAT_LABELS[r.category] || r.category}</span></td>
          <td>${r.name}</td>
          <td class="num">${fmtInt(r.press_mentions_7d)}</td>
          <td class="num">${r.press_share_7d_pct !== null ? fmtNum(r.press_share_7d_pct) + "%" : "—"}</td>
          <td class="num">${fmtInt(r.press_sources_7d)}</td>
          <td class="num">${fmtInt(r.gnews_articles_7d)}</td>
          <td class="num">${fmtInt(r.wiki_views_7d)}</td>
          <td class="num">${fmtPct(r.wiki_delta_4w_pct)}</td>
          <td class="num">${fmtNum(r.trends_score_fr)}</td>
          <td class="num">${fmtInt(r.youtube_views_7d)}</td>
          <td><span class="badge b-${r.momentum_signal}">${r.momentum_signal}</span></td>
        </tr>
      `).join("");
      tbody.querySelectorAll("tr").forEach(tr => tr.addEventListener("click", () => { renderDetail(tr.dataset.id); renderAll(); }));
    }

    function renderPills() {
      const cats = ["candidat", "parti"];
      const el = document.getElementById("catPills");
      el.innerHTML = cats.map(c => `<button class="pill ${c === selectedCat ? "active" : ""}" data-cat="${c}">${CAT_LABELS[c]}s</button>`).join("");
      el.querySelectorAll("button").forEach(b => b.addEventListener("click", () => { selectedCat = b.dataset.cat; renderAll(); }));
    }

    function renderAll() {
      const rows = filteredRows();
      renderKPIs();
      renderBase100ForCategory("candidat", "candMetricSelect", "candBase100Chart", "candBase100Legend");
      renderPressTopBarsForCategory("candidat", "candPressTopBars");
      renderBase100ForCategory("parti", "partiMetricSelect", "partiBase100Chart", "partiBase100Legend");
      renderPressTopBarsForCategory("parti", "partiPressTopBars");
      renderPills();
      if (!selectedId || !rows.some(r => r.entity_id === selectedId)) {
        selectedId = rows[0] ? rows[0].entity_id : null;
      }
      renderTable(rows);
      if (selectedId) renderDetail(selectedId);
    }

    document.getElementById("candMetricSelect").addEventListener("change", () =>
      renderBase100ForCategory("candidat", "candMetricSelect", "candBase100Chart", "candBase100Legend")
    );
    document.getElementById("partiMetricSelect").addEventListener("change", () =>
      renderBase100ForCategory("parti", "partiMetricSelect", "partiBase100Chart", "partiBase100Legend")
    );
    document.getElementById("searchInput").addEventListener("input", e => { searchTerm = e.target.value.trim().toLowerCase(); renderAll(); });
    document.querySelectorAll("th[data-sort]").forEach(th => th.addEventListener("click", e => {
      if (e.target.classList.contains("info")) return;
      const k = th.dataset.sort;
      if (sortKey === k) sortAsc = !sortAsc; else { sortKey = k; sortAsc = false; }
      renderAll();
    }));

    renderAll();
  </script>
</body>
</html>
"""
