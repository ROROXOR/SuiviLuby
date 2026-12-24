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


def _build_histories(
    attention_df: pd.DataFrame,
    press_daily_df: pd.DataFrame | None = None,
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    histories: dict[str, dict[str, list[dict[str, Any]]]] = {}
    if not attention_df.empty:
        specs = [
            ("press_rss", "mentions_7d", "press"),
            ("wikipedia", "views_7d", "wiki"),
            ("wikipedia", "daily_views", "wiki_daily"),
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

    if press_daily_df is not None and not press_daily_df.empty:
        all_days = sorted(str(d) for d in press_daily_df["day"].dropna().unique())
        recent_days = all_days[-14:]
        for eid, grp in press_daily_df.groupby("entity_id"):
            counts = {str(r["day"]): int(r["mentions_day"]) for _, r in grp.iterrows()}
            histories.setdefault(str(eid), {})["press_daily"] = [
                {"date": d, "value": counts.get(d, 0)} for d in recent_days
            ]

    return histories


def generate_html_dashboard(
    *,
    weekly_df: pd.DataFrame,
    base100_df: pd.DataFrame,
    press_breakdown_df: pd.DataFrame,
    attention_df: pd.DataFrame,
    press_articles_df: pd.DataFrame | None = None,
    press_daily_df: pd.DataFrame | None = None,
    output_path: Path | str = HTML_REPORT_PATH,
    title: str = "SuiviPoliti — Observatoire Politique FR",
) -> Path:
    """Génère docs/suivipoliti/index.html autonome."""
    breakdown_by_entity: dict[str, list[dict[str, Any]]] = {}
    if not press_breakdown_df.empty:
        for eid, grp in press_breakdown_df.groupby("entity_id"):
            breakdown_by_entity[str(eid)] = [
                {
                    "source_id": str(r["source_id"]),
                    "source": str(r["source_name"]),
                    "mentions": int(r["mentions_7d"]),
                }
                for _, r in grp.iterrows()
            ]

    articles_by_entity: dict[str, list[dict[str, str]]] = {}
    if press_articles_df is not None and not press_articles_df.empty:
        for eid, grp in press_articles_df.groupby("entity_id"):
            articles_by_entity[str(eid)] = [
                {
                    "date": str(r["published_at"]),
                    "source_id": str(r["source_id"]) if "source_id" in grp.columns and pd.notna(r["source_id"]) else "",
                    "source": str(r["source_name"]),
                    "title": str(r["title"]),
                    "url": str(r["url"]),
                }
                for _, r in grp.head(40).iterrows()
            ]

    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "weekly": _clean_records(weekly_df),
        "base100": _clean_records(base100_df),
        "press_breakdown": breakdown_by_entity,
        "press_articles": articles_by_entity,
        "histories": _build_histories(attention_df, press_daily_df=press_daily_df),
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
    .wrap { max-width: 1400px; margin: 0 auto; padding: 24px 20px 56px; }
    header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 20px; }
    h1 { margin: 0; font-size: 1.6rem; }
    .subtitle { color: var(--muted); font-size: 0.9rem; margin-top: 4px; }
    .stamp { font-size: 0.82rem; color: var(--muted); background: var(--surface); padding: 6px 12px; border-radius: 999px; border: 1px solid var(--border); }
    .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; margin-bottom: 18px; }
    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
    .kpi-label { font-size: 0.78rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .kpi-val { font-size: 1.55rem; font-weight: 700; margin-top: 4px; }
    .toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; margin-bottom: 14px; }
    .channel-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 18px; }
    .channel-bar-label { font-size: 0.8rem; color: var(--muted); font-weight: 600; margin-right: 4px; }
    .pill { border: 1px solid var(--border); background: var(--surface); color: var(--text); padding: 6px 13px; border-radius: 999px; cursor: pointer; font-size: 0.83rem; transition: 0.15s; }
    .pill:hover { border-color: var(--accent); }
    .pill.active { background: var(--accent); color: #071126; border-color: var(--accent); font-weight: 600; }
    .family-legend { display: flex; flex-wrap: wrap; gap: 12px; font-size: 0.82rem; color: var(--muted); }
    .family-legend span { display: inline-flex; align-items: center; gap: 6px; }
    .search-box { background: var(--surface); border: 1px solid var(--border); color: var(--text); padding: 7px 12px; border-radius: 8px; font-size: 0.88rem; min-width: 240px; }
    .col-headers { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 10px; }
    .col-tag { font-size: 0.95rem; font-weight: 700; letter-spacing: 0.02em; padding: 6px 12px; border-radius: 8px; background: var(--surface); border: 1px solid var(--border); }
    .col-tag.cand { color: var(--accent); border-left: 4px solid var(--accent); }
    .col-tag.parti { color: var(--ok); border-left: 4px solid var(--ok); }
    .section-row { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 18px; }
    .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; min-width: 0; }
    .card-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
    .card h2 { margin: 0; font-size: 0.98rem; }
    select { background: var(--surface-2); color: var(--text); border: 1px solid var(--border); padding: 5px 9px; border-radius: 8px; font-size: 0.82rem; }
    .chart-box { width: 100%; min-height: 230px; }
    .legend { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 8px; font-size: 0.78rem; color: var(--muted); }
    .legend span { display: inline-flex; align-items: center; gap: 6px; }
    .dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
    .table-wrap { overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; font-size: 0.83rem; }
    th, td { padding: 8px 8px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }
    th { color: var(--muted); font-weight: 600; cursor: pointer; user-select: none; }
    tbody tr { cursor: pointer; }
    tbody tr:hover { background: var(--surface-2); }
    tbody tr.selected { background: #1e2d57; }
    .num { text-align: right; font-variant-numeric: tabular-nums; }
    .pos { color: var(--ok); }
    .neg { color: var(--danger); }
    .badge { display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 0.7rem; font-weight: 600; }
    .b-PIC_MEDIATIQUE { background: rgba(251,191,36,0.18); color: var(--warn); border: 1px solid rgba(251,191,36,0.4); }
    .b-EN_HAUSSE { background: rgba(52,211,153,0.18); color: var(--ok); border: 1px solid rgba(52,211,153,0.4); }
    .b-EN_BAISSE { background: rgba(248,113,113,0.18); color: var(--danger); border: 1px solid rgba(248,113,113,0.4); }
    .b-STABLE, .b-DONNEES_INSUFFISANTES { background: rgba(147,163,199,0.15); color: var(--muted); border: 1px solid rgba(147,163,199,0.3); }
    .bar-row { display: flex; align-items: center; gap: 10px; margin-bottom: 7px; font-size: 0.83rem; cursor: pointer; padding: 2px 4px; border-radius: 6px; }
    .bar-row:hover { background: var(--surface-2); }
    .bar-label { width: 135px; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .bar-track { flex: 1; background: var(--surface-2); height: 10px; border-radius: 999px; overflow: hidden; }
    .bar-fill { height: 100%; background: var(--accent); border-radius: 999px; }
    .bar-val { width: 98px; text-align: right; font-variant-numeric: tabular-nums; color: var(--muted); font-size: 0.8rem; }
    .empty { color: var(--muted); padding: 40px 16px; text-align: center; font-size: 0.88rem; }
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
    .methodo-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border); font-size: 0.82rem; color: var(--muted); }
    .methodo-grid h3 { margin: 0 0 4px; font-size: 0.86rem; color: var(--text); }
    .methodo-grid p { margin: 0; line-height: 1.45; }
    @media (max-width: 960px) { .section-row, .col-headers { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>__TITLE__</h1>
        <div class="subtitle">Vue parallèle Candidats (gauche) vs Partis politiques (droite) — Presse FR (24 RSS) · Wikipédia FR · Google Trends FR · YouTube FR · Bluesky FR</div>
      </div>
      <div class="stamp" id="stamp"></div>
    </header>

    <details class="methodo">
      <summary><span class="info" style="margin:0;">i</span> Méthodologie : comment sont collectées et calculées les données ?</summary>
      <div class="methodo-grid">
        <div>
          <h3>Presse FR &amp; Matinales Radio/TV (24 flux RSS directs)</h3>
          <p>24 flux RSS officiels de médias français (quotidiens nationaux et régionaux, hebdos droite/centre/gauche, TV info, LCP, Public Sénat, RFI, Europe 1 et matinales France Inter 8h20 / France Culture), collectés chaque jour et dédupliqués par URL sur 7j. Les sigles courts (RN, PS, LR, LFI, PCF, UPR) sont détectés en casse stricte. La part de voix (%) est calculée séparément pour les candidats et pour les partis.</p>
        </div>
        <div>
          <h3>Google News FR (when:7d)</h3>
          <p>Flux RSS public Google News France (<code>hl=fr&amp;gl=FR</code>) sur 7 jours. Compte le nombre d'articles (<code>gnews_articles_7d</code>) et de médias distincts (<code>gnews_sources_7d</code>). <b>Limite :</b> Google News RSS plafonne chaque réponse à 100 articles max.</p>
        </div>
        <div>
          <h3>Google Trends FR (0–100 normalisé)</h3>
          <p><code>pytrends</code> en France (<code>geo=FR</code>, fenêtre 3 mois), moyenne des 7 derniers jours. Pour comparer plus de 5 entités, chaque catégorie est envoyée par lots de 4 + 1 terme pivot commun (« Assemblée nationale ») : <code>ratio = entité / pivot</code>, puis renormalisation 0–100 sur la catégorie (100 = leader de la semaine). Les très petits volumes face au leader d'un lot peuvent être arrondis à 0 par Google.</p>
        </div>
        <div>
          <h3>Wikipédia FR, YouTube FR &amp; Bluesky FR</h3>
          <p><b>Wikipédia :</b> API officielle Wikimedia Pageviews (vues journalières sur 14j + cumul 7j et pic). <b>YouTube :</b> API Data v3 (<code>regionCode=FR</code>, <code>relevanceLanguage=fr</code>), cumul des vues des vidéos publiées sur 7j. <b>Bluesky :</b> API AT Protocol (posts &amp; engagement FR sur 7j, actif si <code>BLUESKY_HANDLE</code> + App Password configurés).</p>
        </div>
        <div>
          <h3>Base 100 &amp; Signaux de dynamique</h3>
          <p><b>Base 100 :</b> chaque entité démarre à 100 sur sa première date non nulle, puis moyenne par famille politique (journalier dès le jour 1 sur Wikipédia &amp; Presse, puis hebdo au-delà de 3 semaines). <b>Dynamique :</b> <code>PIC_MEDIATIQUE</code> si pic Wikipédia ≥ 2,5× la moyenne journalière ou +60 % sur 4 sem. ; <code>EN_HAUSSE</code> / <code>EN_BAISSE</code> si au moins 2 signaux varient de ±15 % sur 4 sem.</p>
        </div>
      </div>
    </details>

    <section class="kpis" id="kpis"></section>

    <div class="toolbar">
      <div class="family-legend" id="familyLegend"></div>
      <input class="search-box" id="searchInput" type="search" placeholder="Filtrer un candidat ou un parti..." />
    </div>

    <div class="channel-bar" id="channelBar">
      <span class="channel-bar-label">Canal média (RSS) :</span>
      <button class="pill active" data-channel="all">Tous les canaux (24)</button>
      <button class="pill" data-channel="presse_ecrite">Presse écrite</button>
      <button class="pill" data-channel="radio_matinales">Matinales &amp; Radio</button>
      <button class="pill" data-channel="tv_parlement">TV &amp; Parlement</button>
      <span class="channel-bar-label" style="margin-left:auto;">Média :</span>
      <select id="mediaSelect" aria-label="Filtrer par média">
        <option value="all">Tous les médias</option>
      </select>
    </div>

    <div class="col-headers">
      <div class="col-tag cand">Candidats à la présidentielle</div>
      <div class="col-tag parti">Partis politiques</div>
    </div>

    <!-- 1. Presse FR 7j -->
    <section class="section-row">
      <div class="card">
        <div class="card-head">
          <h2><span id="candPressTitle">Presse FR 7j — Candidats</span><span class="info tip-right" tabindex="0" data-tip="Mentions sur 7j dans 24 flux RSS directs (presse, TV info, parlement, matinales radio), dédupliqués quotidiennement par URL. Le % correspond à la part de voix parmi les candidats sur le canal ou média sélectionné.">i</span></h2>
        </div>
        <div id="candPressBars"></div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2><span id="partiPressTitle">Presse FR 7j — Partis</span><span class="info tip-left" tabindex="0" data-tip="Mentions sur 7j dans 24 flux RSS directs (sigles courts RN/PS/LR/LFI/PCF/UPR en casse stricte). Le % correspond à la part de voix parmi les partis sur le canal ou média sélectionné.">i</span></h2>
        </div>
        <div id="partiPressBars"></div>
      </div>
    </section>

    <!-- 1b. Répartition par canal média (24 flux RSS) -->
    <section class="section-row">
      <div class="card">
        <div class="card-head">
          <h2>Canaux médias 7j (24 flux) — Candidats<span class="info tip-right" tabindex="0" data-tip="Ventilation des mentions 7j entre Presse écrite (quotidiens & hebdos), TV & Parlement (BFMTV, CNews, Franceinfo, France 24, LCP, Public Sénat) et Radio & Matinales (France Inter 8h20, France Culture, Europe 1, RFI). Réagit aussi au filtre de recherche.">i</span></h2>
        </div>
        <div id="candChannels"></div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2>Canaux médias 7j (24 flux) — Partis<span class="info tip-left" tabindex="0" data-tip="Même ventilation Presse écrite / TV & Parlement / Radio & Matinales calculée sur les partis politiques.">i</span></h2>
        </div>
        <div id="partiChannels"></div>
      </div>
    </section>

    <!-- 2. Curiosité & Audiences 7j (Wikipédia / Trends / YouTube / GNews / Bluesky) -->
    <section class="section-row">
      <div class="card">
        <div class="card-head">
          <h2>Audiences & Curiosité 7j — Candidats<span class="info tip-right" tabindex="0" data-tip="Compare les candidats sur Wikipédia FR (API Wikimedia), Google Trends FR (normalisé 0-100 via pivot), YouTube FR (vues 7j), Google News RSS ou Bluesky FR.">i</span></h2>
          <select id="rankMetricSelect">
            <option value="wiki_views_7d">Wikipédia FR — Vues 7j</option>
            <option value="trends_score_fr">Google Trends FR (0–100)</option>
            <option value="youtube_views_7d">YouTube FR — Vues 7j</option>
            <option value="gnews_articles_7d">Google News FR — Articles 7j</option>
            <option value="bluesky_engagement_7d">Bluesky FR — Engagement 7j</option>
            <option value="bluesky_posts_7d">Bluesky FR — Posts 7j</option>
          </select>
        </div>
        <div id="candRankBars"></div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2>Audiences & Curiosité 7j — Partis<span class="info tip-left" tabindex="0" data-tip="Même indicateur que le graphique de gauche, calculé exclusivement sur les partis politiques (synchronisé avec le sélecteur).">i</span></h2>
          <span style="font-size:0.78rem;color:var(--muted);" id="partiRankMetricLabel">Wikipédia FR — Vues 7j</span>
        </div>
        <div id="partiRankBars"></div>
      </div>
    </section>

    <!-- 3. Nuage de points dynamique (X vs Y) -->
    <section class="section-row">
      <div class="card">
        <div class="card-head">
          <h2>Nuage de points — Candidats<span class="info tip-right" tabindex="0" data-tip="Croise librement deux indicateurs (Axe X vs Axe Y) sur les candidats. Clique un point pour ouvrir son détail en bas de page.">i</span></h2>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;font-size:0.78rem;color:var(--muted);">
            <span>X:</span>
            <select id="scatterXSelect">
              <option value="press_mentions_7d" selected>Presse FR (7j)</option>
              <option value="wiki_views_7d">Wikipédia FR (7j)</option>
              <option value="trends_score_fr">Google Trends FR</option>
              <option value="youtube_views_7d">YouTube FR (7j)</option>
              <option value="gnews_articles_7d">Google News (7j)</option>
              <option value="bluesky_engagement_7d">Bluesky FR (eng. 7j)</option>
            </select>
            <span>Y:</span>
            <select id="scatterYSelect">
              <option value="press_mentions_7d">Presse FR (7j)</option>
              <option value="wiki_views_7d" selected>Wikipédia FR (7j)</option>
              <option value="trends_score_fr">Google Trends FR</option>
              <option value="youtube_views_7d">YouTube FR (7j)</option>
              <option value="gnews_articles_7d">Google News (7j)</option>
              <option value="bluesky_engagement_7d">Bluesky FR (eng. 7j)</option>
            </select>
          </div>
        </div>
        <div class="chart-box" id="candScatter"></div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2>Nuage de points — Partis<span class="info tip-left" tabindex="0" data-tip="Même croisement X vs Y appliqué uniquement aux partis politiques (synchronisé avec les sélecteurs de gauche).">i</span></h2>
          <span style="font-size:0.78rem;color:var(--muted);" id="partiScatterLabel">Presse FR (7j) vs Wikipédia FR (7j)</span>
        </div>
        <div class="chart-box" id="partiScatter"></div>
      </div>
    </section>

    <!-- 4. Évolution Base 100 (journalier dès le démarrage, puis hebdo) -->
    <section class="section-row">
      <div class="card">
        <div class="card-head">
          <h2>Évolution Candidats (Base 100 par famille)<span class="info tip-right" tabindex="0" data-tip="Chaque candidat démarre à 100 sur sa première date non nulle, puis moyenne par famille. Journalier dès le démarrage sur Wikipédia FR (14j) et Presse FR, puis agrégation hebdo au-delà de 3 semaines.">i</span></h2>
          <select id="base100MetricSelect">
            <option value="wiki_base100" selected>Wikipédia FR — Vues</option>
            <option value="press_base100">Presse FR — Mentions</option>
            <option value="trends_base100">Google Trends FR</option>
            <option value="youtube_base100">YouTube FR — Vues 7j</option>
          </select>
        </div>
        <div class="chart-box" id="candBase100Chart"></div>
        <div class="legend" id="candBase100Legend"></div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2>Évolution Partis (Base 100 par famille)<span class="info tip-left" tabindex="0" data-tip="Évolution Base 100 par famille politique pour les partis (synchronisée avec le sélecteur de gauche).">i</span></h2>
          <span style="font-size:0.78rem;color:var(--muted);" id="partiBase100MetricLabel">Wikipédia FR — Vues</span>
        </div>
        <div class="chart-box" id="partiBase100Chart"></div>
        <div class="legend" id="partiBase100Legend"></div>
      </div>
    </section>

    <!-- 5. Deux baromètres côte à côte -->
    <section class="section-row">
      <div class="card">
        <div class="card-head">
          <h2>Baromètre Candidats (clique une ligne)<span class="info tip-right" tabindex="0" data-tip="Clique un en-tête pour trier, ou une ligne pour afficher l'historique détaillé et la répartition par journal en bas de page.">i</span></h2>
        </div>
        <div class="table-wrap">
          <table data-cat="candidat">
            <thead>
              <tr>
                <th data-sort="name">Candidat</th>
                <th data-sort="press_mentions_7d" class="num">Presse<span class="info" tabindex="0" data-tip="Articles distincts sur 7j (24 flux RSS FR : presse, TV, parlement, matinales radio).">i</span></th>
                <th data-sort="press_share_7d_pct" class="num">Part</th>
                <th data-sort="wiki_views_7d" class="num">Wiki 7j<span class="info" tabindex="0" data-tip="Pages vues sur fr.wikipedia.org (7 derniers jours complets).">i</span></th>
                <th data-sort="trends_score_fr" class="num">Trends<span class="info" tabindex="0" data-tip="Google Trends FR (geo=FR) normalisé 0-100 via pivot « Assemblée nationale ».">i</span></th>
                <th data-sort="youtube_views_7d" class="num">YT 7j</th>
                <th data-sort="bluesky_posts_7d" class="num">Bluesky<span class="info tip-left" tabindex="0" data-tip="Posts Bluesky FR sur 7j (AT Protocol). Actif dès que BLUESKY_HANDLE et BLUESKY_APP_PASSWORD sont renseignés dans les GitHub Secrets.">i</span></th>
                <th data-sort="momentum_signal">Signal<span class="info tip-left" tabindex="0" data-tip="PIC_MEDIATIQUE : pic Wiki ≥ 2,5× moyenne ou +60%/4s. EN_HAUSSE/EN_BAISSE : ≥ 2 signaux ±15% sur 4s.">i</span></th>
              </tr>
            </thead>
            <tbody id="candTableBody"></tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h2>Baromètre Partis (clique une ligne)<span class="info tip-left" tabindex="0" data-tip="Mêmes indicateurs calculés séparément pour les partis politiques. Cliquer une ligne ouvre son détail ci-dessous.">i</span></h2>
        </div>
        <div class="table-wrap">
          <table data-cat="parti">
            <thead>
              <tr>
                <th data-sort="name">Parti</th>
                <th data-sort="press_mentions_7d" class="num">Presse<span class="info" tabindex="0" data-tip="Articles distincts sur 7j (24 flux RSS FR : presse, TV, parlement, matinales radio).">i</span></th>
                <th data-sort="press_share_7d_pct" class="num">Part</th>
                <th data-sort="wiki_views_7d" class="num">Wiki 7j<span class="info" tabindex="0" data-tip="Pages vues sur fr.wikipedia.org (7 derniers jours complets).">i</span></th>
                <th data-sort="trends_score_fr" class="num">Trends<span class="info" tabindex="0" data-tip="Google Trends FR (geo=FR) normalisé 0-100 via pivot « Assemblée nationale ».">i</span></th>
                <th data-sort="youtube_views_7d" class="num">YT 7j</th>
                <th data-sort="bluesky_posts_7d" class="num">Bluesky<span class="info tip-left" tabindex="0" data-tip="Posts Bluesky FR sur 7j (AT Protocol). Actif dès que BLUESKY_HANDLE et BLUESKY_APP_PASSWORD sont renseignés dans les GitHub Secrets.">i</span></th>
                <th data-sort="momentum_signal">Signal<span class="info tip-left" tabindex="0" data-tip="PIC_MEDIATIQUE : pic Wiki ≥ 2,5× moyenne ou +60%/4s. EN_HAUSSE/EN_BAISSE : ≥ 2 signaux ±15% sur 4s.">i</span></th>
              </tr>
            </thead>
            <tbody id="partiTableBody"></tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- 6. Détail historique de l'entité sélectionnée -->
    <section class="card" id="detailSection">
      <div class="card-head">
        <h2 id="detailTitle">Détail historique</h2>
        <select id="detailEntitySelect"></select>
      </div>
      <div class="section-row" style="margin-bottom:0;">
        <div>
          <div id="detailWikiSubtitle" style="font-size:0.85rem;color:var(--muted);margin-bottom:6px;">Wikipédia FR (vues par jour)</div>
          <div class="chart-box" id="detailWikiChart"></div>
        </div>
        <div>
          <div id="detailPressSubtitle" style="font-size:0.85rem;color:var(--muted);margin-bottom:6px;">Presse FR (articles par jour)</div>
          <div class="chart-box" id="detailPressTrendsChart"></div>
          <div class="legend" id="detailPressTrendsLegend"></div>
        </div>
      </div>
      <div class="section-row" style="margin-top:16px;margin-bottom:0;">
        <div>
          <div style="font-size:0.85rem;color:var(--muted);margin-bottom:8px;">Répartition par journal (7 derniers jours)</div>
          <div id="detailPressSources"></div>
        </div>
        <div>
          <div style="font-size:0.85rem;color:var(--muted);margin-bottom:8px;">Derniers titres RSS sauvegardés (7j)</div>
          <div id="detailPressArticles" style="max-height:240px;overflow-y:auto;"></div>
        </div>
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
    const FAMILY_LABELS = {
      gauche: "Gauche",
      centre: "Centre",
      droite: "Droite",
      droite_nationale: "Droite nationale",
      souverainiste: "Souverainiste",
      autre: "Autre",
    };
    const CAT_LABELS = { parti: "Parti", candidat: "Candidat" };
    const CHANNEL_LABELS = {
      all: "Tous canaux",
      presse_ecrite: "Presse écrite",
      radio_matinales: "Matinales & Radio",
      tv_parlement: "TV & Parlement",
    };
    const TV_PARLEMENT_IDS = new Set(["bfmtv", "cnews", "france24", "franceinfo", "lcp", "publicsenat"]);
    const RADIO_MATINALES_IDS = new Set(["rfi", "europe1", "franceinter_8h20", "franceculture_matins"]);

    function channelOf(sourceId) {
      const sid = (sourceId || "").toLowerCase();
      if (TV_PARLEMENT_IDS.has(sid)) return "tv_parlement";
      if (RADIO_MATINALES_IDS.has(sid)) return "radio_matinales";
      return "presse_ecrite";
    }

    let searchTerm = "";
    let selectedChannel = "all";
    let selectedMedia = "all";

    const MEDIA_CATALOG = (() => {
      const map = new Map();
      Object.values(DATA.press_breakdown || {}).forEach(list => {
        list.forEach(s => {
          const sid = (s.source_id || "").toLowerCase();
          if (!sid) return;
          const prev = map.get(sid) || { id: sid, name: s.source, channel: channelOf(sid), total: 0 };
          prev.total += Number(s.mentions || 0);
          map.set(sid, prev);
        });
      });
      return [...map.values()].sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
    })();
    const MEDIA_NAME_BY_ID = Object.fromEntries(MEDIA_CATALOG.map(m => [m.id, m.name]));

    function matchesMediaFilter(sourceId) {
      const sid = (sourceId || "").toLowerCase();
      if (selectedMedia !== "all") return sid === selectedMedia;
      if (selectedChannel !== "all") return channelOf(sid) === selectedChannel;
      return true;
    }

    function activeFilterLabel() {
      if (selectedMedia !== "all") return MEDIA_NAME_BY_ID[selectedMedia] || selectedMedia;
      if (selectedChannel !== "all") return CHANNEL_LABELS[selectedChannel] || selectedChannel;
      return "";
    }

    function populateMediaSelect() {
      const sel = document.getElementById("mediaSelect");
      const list = selectedChannel === "all"
        ? MEDIA_CATALOG
        : MEDIA_CATALOG.filter(m => m.channel === selectedChannel);
      if (selectedMedia !== "all" && !list.some(m => m.id === selectedMedia)) {
        selectedMedia = "all";
      }
      const allLabel = selectedChannel === "all"
        ? `Tous les médias (${list.length})`
        : `Tous — ${CHANNEL_LABELS[selectedChannel]} (${list.length})`;
      sel.innerHTML = `<option value="all">${allLabel}</option>` +
        list.map(m => `<option value="${m.id}">${m.name} (${fmtInt(m.total)})</option>`).join("");
      sel.value = selectedMedia;
    }

    const sortState = {
      candidat: { key: "press_mentions_7d", asc: false },
      parti: { key: "press_mentions_7d", asc: false },
    };
    const defaultEntity = [...DATA.weekly].sort((a, b) => (b.press_mentions_7d || 0) - (a.press_mentions_7d || 0))[0];
    let selectedId = defaultEntity ? defaultEntity.entity_id : null;

    const detailSel = document.getElementById("detailEntitySelect");
    detailSel.innerHTML = [...DATA.weekly]
      .sort((a, b) => a.category.localeCompare(b.category) || a.name.localeCompare(b.name))
      .map(r => `<option value="${r.entity_id}">[${CAT_LABELS[r.category] || r.category}] ${r.name} (${fmtInt(r.press_mentions_7d || 0)} art.)</option>`)
      .join("");
    if (selectedId) detailSel.value = selectedId;
    detailSel.addEventListener("change", () => {
      selectedId = detailSel.value;
      renderDetail(selectedId);
      renderTables();
    });

    document.getElementById("stamp").textContent = "Mis à jour : " + DATA.generated_at;
    document.getElementById("familyLegend").innerHTML = Object.entries(FAMILY_LABELS)
      .filter(([k]) => DATA.weekly.some(r => (r.political_family || "autre") === k))
      .map(([k, lbl]) => `<span><i class="dot" style="background:${FAMILY_COLORS[k]}"></i>${lbl}</span>`)
      .join("");

    function fmtInt(v) { return (v === null || v === undefined || Number.isNaN(v)) ? "—" : Math.round(Number(v)).toLocaleString("fr-FR"); }
    function fmtNum(v, d = 1) { return (v === null || v === undefined || Number.isNaN(v)) ? "—" : Number(v).toLocaleString("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d }); }

    function withChannelMetrics(category) {
      const catRows = DATA.weekly.filter(r => r.category === category);
      if (selectedChannel === "all" && selectedMedia === "all") return catRows;
      const mapped = catRows.map(r => {
        const srcs = (DATA.press_breakdown[r.entity_id] || []).filter(s => matchesMediaFilter(s.source_id));
        const mentions = srcs.reduce((acc, s) => acc + Number(s.mentions || 0), 0);
        return { ...r, press_mentions_7d: mentions, press_sources_7d: srcs.length };
      });
      const total = mapped.reduce((acc, r) => acc + r.press_mentions_7d, 0);
      return mapped.map(r => ({
        ...r,
        press_share_7d_pct: total > 0 ? Math.round((r.press_mentions_7d / total) * 10000) / 100 : null,
      }));
    }

    function rowsFor(category) {
      return withChannelMetrics(category).filter(r => {
        if (searchTerm && !(r.name.toLowerCase().includes(searchTerm) || r.entity_id.toLowerCase().includes(searchTerm))) return false;
        return true;
      });
    }

    function renderKPIs() {
      const cands = withChannelMetrics("candidat");
      const partis = withChannelMetrics("parti");
      const candPress = cands.reduce((a, r) => a + (r.press_mentions_7d || 0), 0);
      const partiPress = partis.reduce((a, r) => a + (r.press_mentions_7d || 0), 0);
      const pics = DATA.weekly.filter(r => r.momentum_signal === "PIC_MEDIATIQUE").length;
      const lbl = activeFilterLabel();
      const chSuffix = lbl ? ` · ${lbl}` : "";
      document.getElementById("candPressTitle").textContent = `Presse FR 7j — Candidats${chSuffix}`;
      document.getElementById("partiPressTitle").textContent = `Presse FR 7j — Partis${chSuffix}`;
      document.getElementById("kpis").innerHTML = `
        <div class="kpi"><div class="kpi-label">Candidats / Partis</div><div class="kpi-val">${cands.length} / ${partis.length}</div></div>
        <div class="kpi"><div class="kpi-label">Mentions — Candidats${chSuffix}</div><div class="kpi-val" style="color:var(--accent)">${fmtInt(candPress)}</div></div>
        <div class="kpi"><div class="kpi-label">Mentions — Partis${chSuffix}</div><div class="kpi-val" style="color:var(--ok)">${fmtInt(partiPress)}</div></div>
        <div class="kpi"><div class="kpi-label">Pics médiatiques</div><div class="kpi-val" style="color:var(--warn)">${pics}</div></div>
      `;
    }

    function renderBars(rows, containerId, valueKey, formatValFn) {
      const top = [...rows].filter(r => r[valueKey] !== null && r[valueKey] !== undefined && Number(r[valueKey]) > 0)
        .sort((a, b) => Number(b[valueKey]) - Number(a[valueKey]))
        .slice(0, 10);
      const el = document.getElementById(containerId);
      if (!top.length) {
        el.innerHTML = '<div class="empty">Aucune donnée disponible sur ce signal pour le moment.</div>';
        return;
      }
      const maxVal = Number(top[0][valueKey]) || 1;
      el.innerHTML = top.map(r => `
        <div class="bar-row" data-id="${r.entity_id}">
          <div class="bar-label" title="${r.name}">${r.name}</div>
          <div class="bar-track"><div class="bar-fill" style="width:${(Number(r[valueKey]) / maxVal * 100).toFixed(1)}%;background:${FAMILY_COLORS[r.political_family] || "#60a5fa"}"></div></div>
          <div class="bar-val">${formatValFn(r)}</div>
        </div>
      `).join("");
      el.querySelectorAll(".bar-row").forEach(row => row.addEventListener("click", () => {
        selectedId = row.dataset.id;
        renderDetail(selectedId);
        renderTables();
      }));
    }

    function renderScatter(rows, containerId, xKey, yKey, xLabel, yLabel) {
      const container = document.getElementById(containerId);
      const pts = rows.filter(r => r[xKey] !== null && r[xKey] !== undefined && r[yKey] !== null && r[yKey] !== undefined && (Number(r[xKey]) > 0 || Number(r[yKey]) > 0));
      if (!pts.length) {
        container.innerHTML = '<div class="empty">Données insuffisantes pour ce couple d’indicateurs.</div>';
        return;
      }
      const W = 560, H = 260, padL = 62, padR = 24, padT = 18, padB = 38;
      const maxX = Math.max(...pts.map(p => Number(p[xKey])), 1) * 1.1;
      const maxY = Math.max(...pts.map(p => Number(p[yKey])), 1) * 1.1;
      const xPos = v => padL + (v / maxX) * (W - padL - padR);
      const yPos = v => padT + (1 - v / maxY) * (H - padT - padB);

      let grid = "";
      for (let t = 0; t <= 4; t++) {
        const yv = (maxY * t) / 4;
        const y = yPos(yv);
        grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#243054" stroke-dasharray="3,3" />`;
        grid += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="#93a3c7" font-size="10">${Math.round(yv).toLocaleString("fr-FR")}</text>`;
        const xv = (maxX * t) / 4;
        const x = xPos(xv);
        grid += `<line x1="${x}" y1="${padT}" x2="${x}" y2="${H - padB}" stroke="#243054" stroke-dasharray="3,3" />`;
        grid += `<text x="${x}" y="${H - 16}" text-anchor="middle" fill="#93a3c7" font-size="10">${Math.round(xv).toLocaleString("fr-FR")}</text>`;
      }
      grid += `<text x="${(padL + W - padR) / 2}" y="${H - 2}" text-anchor="middle" fill="#93a3c7" font-size="10">${xLabel}</text>`;
      grid += `<text x="12" y="${(padT + H - padB) / 2}" text-anchor="middle" fill="#93a3c7" font-size="10" transform="rotate(-90 12 ${(padT + H - padB) / 2})">${yLabel}</text>`;

      let dots = "";
      pts.forEach(p => {
        const cx = xPos(Number(p[xKey]));
        const cy = yPos(Number(p[yKey]));
        const color = FAMILY_COLORS[p.political_family] || "#60a5fa";
        const shortName = p.name.split(" ").slice(-1)[0];
        const anchor = cx > W - 110 ? "end" : "start";
        const dx = anchor === "end" ? -8 : 8;
        dots += `<g class="scatter-pt" data-id="${p.entity_id}" style="cursor:pointer;">`;
        dots += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="6" fill="${color}" fill-opacity="0.85" stroke="#0b1020" stroke-width="1.5"><title>${p.name} — ${xLabel}: ${fmtInt(p[xKey])}, ${yLabel}: ${fmtInt(p[yKey])}</title></circle>`;
        dots += `<text x="${(cx + dx).toFixed(1)}" y="${(cy + 3).toFixed(1)}" text-anchor="${anchor}" fill="#e8edf8" font-size="10">${shortName}</text>`;
        dots += `</g>`;
      });

      container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">${grid}${dots}</svg>`;
      container.querySelectorAll(".scatter-pt").forEach(g => g.addEventListener("click", () => {
        selectedId = g.dataset.id;
        renderDetail(selectedId);
        renderTables();
      }));
    }

    function renderScatterBoth() {
      const xSel = document.getElementById("scatterXSelect");
      const ySel = document.getElementById("scatterYSelect");
      const xKey = xSel.value, yKey = ySel.value;
      const xLbl = xSel.options[xSel.selectedIndex].text;
      const yLbl = ySel.options[ySel.selectedIndex].text;
      document.getElementById("partiScatterLabel").textContent = `${xLbl} vs ${yLbl}`;
      renderScatter(rowsFor("candidat"), "candScatter", xKey, yKey, xLbl, yLbl);
      renderScatter(rowsFor("parti"), "partiScatter", xKey, yKey, xLbl, yLbl);
    }

    function renderSVGLineChart(containerId, legendId, labels, seriesList) {
      const container = document.getElementById(containerId);
      const legend = legendId ? document.getElementById(legendId) : null;
      const valid = seriesList.filter(s => s.values.some(v => v !== null && v !== undefined));
      if (labels.length < 2 || !valid.length) {
        container.innerHTML = '<div class="empty">Courbe disponible dès 2 dates d’historique pour ce signal.</div>';
        if (legend) legend.innerHTML = "";
        return;
      }
      const W = 560, H = 225, padL = 52, padR = 16, padT = 16, padB = 34;
      const allVals = valid.flatMap(s => s.values.filter(v => v !== null && v !== undefined));
      let minV = Math.min(...allVals), maxV = Math.max(...allVals);
      if (minV === maxV) { minV *= 0.9; maxV = maxV * 1.1 || 10; }
      const range = (maxV - minV) || 1;
      const xPos = i => padL + (i / (labels.length - 1)) * (W - padL - padR);
      const yPos = v => padT + (1 - (v - minV) / range) * (H - padT - padB);

      let grid = "";
      for (let t = 0; t <= 4; t++) {
        const val = minV + (range * t) / 4;
        const y = yPos(val);
        grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#243054" stroke-dasharray="3,3" />`;
        grid += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="#93a3c7" font-size="10">${Math.round(val).toLocaleString("fr-FR")}</text>`;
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

    function renderBase100Both() {
      const sel = document.getElementById("base100MetricSelect");
      const metric = sel.value;
      document.getElementById("partiBase100MetricLabel").textContent = sel.options[sel.selectedIndex].text;
      [
        ["candidat", "candBase100Chart", "candBase100Legend"],
        ["parti", "partiBase100Chart", "partiBase100Legend"],
      ].forEach(([cat, chartId, legendId]) => {
        const rows = DATA.base100.filter(r => r.category === cat && r[metric] !== null && r[metric] !== undefined);
        const weeks = [...new Set(rows.map(r => r.week))].sort();
        const families = [...new Set(rows.map(r => r.political_family))].sort();
        const series = families.map(fam => {
          const byWeek = {};
          weeks.forEach(w => {
            const vals = rows.filter(r => r.political_family === fam && r.week === w).map(r => r[metric]);
            byWeek[w] = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
          });
          return { label: FAMILY_LABELS[fam] || fam, color: FAMILY_COLORS[fam] || "#94a3b8", values: weeks.map(w => byWeek[w]) };
        });
        renderSVGLineChart(chartId, legendId, weeks, series);
      });
    }

    function renderRankBoth() {
      const sel = document.getElementById("rankMetricSelect");
      const key = sel.value;
      document.getElementById("partiRankMetricLabel").textContent = sel.options[sel.selectedIndex].text;
      const fmtFn = key === "trends_score_fr" ? (r => fmtNum(r[key])) : (r => fmtInt(r[key]));
      renderBars(rowsFor("candidat"), "candRankBars", key, fmtFn);
      renderBars(rowsFor("parti"), "partiRankBars", key, fmtFn);
    }

    function renderTableFor(category, tbodyId) {
      const { key, asc } = sortState[category];
      const sorted = [...rowsFor(category)].sort((a, b) => {
        const va = a[key], vb = b[key];
        if (va === null || va === undefined) return 1;
        if (vb === null || vb === undefined) return -1;
        if (typeof va === "number" && typeof vb === "number") return asc ? va - vb : vb - va;
        return asc ? String(va).localeCompare(String(vb)) : String(vb).localeCompare(String(va));
      });
      const tbody = document.getElementById(tbodyId);
      tbody.innerHTML = sorted.map(r => `
        <tr data-id="${r.entity_id}" class="${r.entity_id === selectedId ? "selected" : ""}">
          <td><span class="dot" style="background:${FAMILY_COLORS[r.political_family] || "#94a3b8"};margin-right:6px;"></span>${r.name}</td>
          <td class="num">${fmtInt(r.press_mentions_7d)}</td>
          <td class="num">${r.press_share_7d_pct !== null ? fmtNum(r.press_share_7d_pct) + "%" : "—"}</td>
          <td class="num">${fmtInt(r.wiki_views_7d)}</td>
          <td class="num">${fmtNum(r.trends_score_fr)}</td>
          <td class="num">${fmtInt(r.youtube_views_7d)}</td>
          <td class="num">${fmtInt(r.bluesky_posts_7d)}</td>
          <td><span class="badge b-${r.momentum_signal}">${r.momentum_signal}</span></td>
        </tr>
      `).join("");
      tbody.querySelectorAll("tr").forEach(tr => tr.addEventListener("click", () => {
        selectedId = tr.dataset.id;
        renderDetail(selectedId);
        renderTables();
      }));
    }

    function setChannel(ch) {
      selectedChannel = ch;
      selectedMedia = "all";
      document.querySelectorAll("#channelBar .pill").forEach(btn => {
        btn.classList.toggle("active", btn.dataset.channel === selectedChannel);
      });
      populateMediaSelect();
      renderAll();
    }

    function setMedia(mediaId) {
      selectedMedia = mediaId || "all";
      if (selectedMedia !== "all") {
        const ch = channelOf(selectedMedia);
        if (selectedChannel !== "all" && selectedChannel !== ch) {
          selectedChannel = ch;
          document.querySelectorAll("#channelBar .pill").forEach(btn => {
            btn.classList.toggle("active", btn.dataset.channel === selectedChannel);
          });
        }
      }
      populateMediaSelect();
      renderAll();
    }

    function renderChannels(rows, containerId) {
      const el = document.getElementById(containerId);
      const totals = {
        presse_ecrite: { key: "presse_ecrite", label: "Presse écrite (quotidiens & hebdos)", color: "#60a5fa", mentions: 0 },
        tv_parlement: { key: "tv_parlement", label: "TV info & Parlement (LCP / Sénat)", color: "#a78bfa", mentions: 0 },
        radio_matinales: { key: "radio_matinales", label: "Matinales & Radio (Inter / Culture…)", color: "#fbbf24", mentions: 0 },
      };
      const bySource = {};
      rows.forEach(r => {
        (DATA.press_breakdown[r.entity_id] || []).forEach(s => {
          const sid = (s.source_id || "").toLowerCase();
          const ch = channelOf(sid);
          const m = Number(s.mentions || 0);
          totals[ch].mentions += m;
          if (selectedChannel === "all" || ch === selectedChannel) {
            const cur = bySource[sid] || { id: sid, name: s.source, mentions: 0 };
            cur.mentions += m;
            bySource[sid] = cur;
          }
        });
      });

      const grandTotal = totals.presse_ecrite.mentions + totals.tv_parlement.mentions + totals.radio_matinales.mentions;
      if (!grandTotal) {
        el.innerHTML = '<div class="empty">Aucune mention média sur cette sélection.</div>';
        return;
      }

      const ordered = Object.values(totals).sort((a, b) => b.mentions - a.mentions);
      const maxM = ordered[0].mentions || 1;
      const barsHtml = ordered.map(ch => {
        const pct = (ch.mentions / grandTotal * 100).toFixed(1);
        const isActive = selectedChannel === ch.key && selectedMedia === "all";
        const opacity = selectedChannel !== "all" && selectedChannel !== ch.key ? "opacity:0.42;" : "";
        const activeBg = isActive ? "background:var(--surface-2);outline:1px solid var(--accent);" : "";
        return `
          <div class="bar-row channel-click" data-channel="${ch.key}" style="${opacity}${activeBg}" title="Cliquer pour filtrer sur ${ch.label}">
            <div class="bar-label" style="width:225px;">${ch.label}</div>
            <div class="bar-track"><div class="bar-fill" style="width:${(ch.mentions / maxM * 100).toFixed(1)}%;background:${ch.color}"></div></div>
            <div class="bar-val">${fmtInt(ch.mentions)} (${pct}%)</div>
          </div>
        `;
      }).join("");

      const topSources = Object.values(bySource).sort((a, b) => b.mentions - a.mentions).slice(0, 10);
      const chipsHtml = topSources.map(src => {
        const active = selectedMedia === src.id;
        const style = active
          ? "background:var(--accent);color:#071126;border-color:var(--accent);font-weight:600;"
          : "background:var(--surface-2);color:var(--muted);border-color:var(--border);";
        const numColor = active ? "#071126" : "var(--text)";
        return `<button type="button" class="media-chip" data-media="${src.id}" style="cursor:pointer;display:inline-block;padding:3px 9px;border-radius:999px;border:1px solid;font-size:0.75rem;${style}" title="Filtrer sur ${src.name}">${src.name} · <b style="color:${numColor};">${src.mentions}</b></button>`;
      }).join(" ");

      el.innerHTML = `${barsHtml}<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;">${chipsHtml}</div>`;
      el.querySelectorAll(".channel-click").forEach(row => row.addEventListener("click", () => {
        const target = row.dataset.channel;
        setChannel(selectedChannel === target && selectedMedia === "all" ? "all" : target);
      }));
      el.querySelectorAll(".media-chip").forEach(btn => btn.addEventListener("click", () => {
        const target = btn.dataset.media;
        setMedia(selectedMedia === target ? "all" : target);
      }));
    }

    function renderTables() {
      renderTableFor("candidat", "candTableBody");
      renderTableFor("parti", "partiTableBody");
    }

    function renderDetail(eid) {
      const ent = DATA.weekly.find(r => r.entity_id === eid);
      if (!ent) return;
      document.getElementById("detailEntitySelect").value = eid;
      const lbl = activeFilterLabel();
      const chBadge = lbl ? ` — ${lbl}` : "";
      document.getElementById("detailTitle").textContent = `Détail — [${CAT_LABELS[ent.category] || ent.category}] ${ent.name}${chBadge}`;
      const h = DATA.histories[eid] || {};

      const wikiDaily = h.wiki_daily || [];
      const wikiWeekly = h.wiki || [];
      if (wikiDaily.length >= 2) {
        document.getElementById("detailWikiSubtitle").textContent = "Wikipédia FR — vues par jour";
        renderSVGLineChart("detailWikiChart", null, wikiDaily.map(p => p.date), [{ label: "Wikipédia / jour", color: "#34d399", values: wikiDaily.map(p => p.value) }]);
      } else {
        document.getElementById("detailWikiSubtitle").textContent = "Wikipédia FR (vues 7j)";
        renderSVGLineChart("detailWikiChart", null, wikiWeekly.map(p => p.date), [{ label: "Wikipédia 7j", color: "#34d399", values: wikiWeekly.map(p => p.value) }]);
      }

      const pressDaily = h.press_daily || [];
      const press = h.press || [];
      const trends = h.trends || [];
      if (trends.length >= 2) {
        document.getElementById("detailPressSubtitle").textContent = "Presse FR (mentions 7j) & Google Trends FR";
        const dates = [...new Set([...press.map(p => p.date), ...trends.map(t => t.date)])].sort();
        const pMap = Object.fromEntries(press.map(p => [p.date, p.value]));
        const tMap = Object.fromEntries(trends.map(t => [t.date, t.value]));
        renderSVGLineChart("detailPressTrendsChart", "detailPressTrendsLegend", dates, [
          { label: "Presse RSS (mentions 7j)", color: "#60a5fa", values: dates.map(d => pMap[d] ?? null) },
          { label: "Google Trends FR (0-100)", color: "#fbbf24", values: dates.map(d => tMap[d] ?? null) },
        ]);
      } else if (pressDaily.length >= 2) {
        document.getElementById("detailPressSubtitle").textContent = "Presse FR — articles par jour";
        renderSVGLineChart("detailPressTrendsChart", "detailPressTrendsLegend", pressDaily.map(p => p.date), [
          { label: "Presse RSS (articles / jour)", color: "#60a5fa", values: pressDaily.map(p => p.value) },
        ]);
      } else {
        document.getElementById("detailPressSubtitle").textContent = "Presse FR (mentions 7j) & Google Trends FR";
        const dates = [...new Set([...press.map(p => p.date), ...trends.map(t => t.date)])].sort();
        const pMap = Object.fromEntries(press.map(p => [p.date, p.value]));
        const tMap = Object.fromEntries(trends.map(t => [t.date, t.value]));
        renderSVGLineChart("detailPressTrendsChart", "detailPressTrendsLegend", dates, [
          { label: "Presse RSS (mentions 7j)", color: "#60a5fa", values: dates.map(d => pMap[d] ?? null) },
          { label: "Google Trends FR (0-100)", color: "#fbbf24", values: dates.map(d => tMap[d] ?? null) },
        ]);
      }

      const rawSources = DATA.press_breakdown[eid] || [];
      const sources = rawSources.filter(s => matchesMediaFilter(s.source_id));
      const srcEl = document.getElementById("detailPressSources");
      if (!sources.length) {
        srcEl.innerHTML = '<div style="color:var(--muted);font-size:0.85rem;">Aucune mention sur ce média/canal sur les 7 derniers jours.</div>';
      } else {
        const maxM = sources[0].mentions || 1;
        srcEl.innerHTML = sources.map(s => `
          <div class="bar-row" style="cursor:pointer;" data-media="${(s.source_id || "").toLowerCase()}" title="Filtrer toute la page sur ${s.source}">
            <div class="bar-label">${s.source}</div>
            <div class="bar-track"><div class="bar-fill" style="width:${(s.mentions / maxM * 100).toFixed(1)}%"></div></div>
            <div class="bar-val">${s.mentions} art.</div>
          </div>
        `).join("");
        srcEl.querySelectorAll(".bar-row[data-media]").forEach(row => row.addEventListener("click", () => {
          const target = row.dataset.media;
          if (target) setMedia(selectedMedia === target ? "all" : target);
        }));
      }

      const rawArticles = (DATA.press_articles || {})[eid] || [];
      const articles = rawArticles.filter(a => matchesMediaFilter(a.source_id)).slice(0, 15);
      const artEl = document.getElementById("detailPressArticles");
      if (!articles.length) {
        artEl.innerHTML = '<div style="color:var(--muted);font-size:0.85rem;">Aucun titre RSS sur ce média/canal sur les 7 derniers jours.</div>';
      } else {
        const esc = s => String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
        artEl.innerHTML = articles.map(a => `
          <div style="padding:6px 0;border-bottom:1px solid var(--border);font-size:0.82rem;">
            <span style="color:var(--muted);">${esc(a.date)} · <b>${esc(a.source)}</b></span><br/>
            <a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--text);text-decoration:none;">${esc(a.title)}</a>
          </div>
        `).join("");
      }
    }

    function renderAll() {
      const cands = rowsFor("candidat");
      const partis = rowsFor("parti");
      renderKPIs();
      renderBars(cands, "candPressBars", "press_mentions_7d", r => `${fmtInt(r.press_mentions_7d)} (${fmtNum(r.press_share_7d_pct)}%)`);
      renderBars(partis, "partiPressBars", "press_mentions_7d", r => `${fmtInt(r.press_mentions_7d)} (${fmtNum(r.press_share_7d_pct)}%)`);
      renderChannels(cands, "candChannels");
      renderChannels(partis, "partiChannels");
      renderRankBoth();
      renderScatterBoth();
      renderBase100Both();
      renderTables();
      if (selectedId) renderDetail(selectedId);
    }

    document.querySelectorAll("#channelBar .pill").forEach(btn => btn.addEventListener("click", () => setChannel(btn.dataset.channel)));
    document.getElementById("mediaSelect").addEventListener("change", e => setMedia(e.target.value));
    document.getElementById("rankMetricSelect").addEventListener("change", renderRankBoth);
    document.getElementById("scatterXSelect").addEventListener("change", renderScatterBoth);
    document.getElementById("scatterYSelect").addEventListener("change", renderScatterBoth);
    document.getElementById("base100MetricSelect").addEventListener("change", renderBase100Both);
    document.getElementById("searchInput").addEventListener("input", e => { searchTerm = e.target.value.trim().toLowerCase(); renderAll(); });
    document.querySelectorAll("table[data-cat] th[data-sort]").forEach(th => th.addEventListener("click", e => {
      if (e.target.classList.contains("info")) return;
      const cat = th.closest("table").dataset.cat;
      const k = th.dataset.sort;
      if (sortState[cat].key === k) sortState[cat].asc = !sortState[cat].asc;
      else { sortState[cat].key = k; sortState[cat].asc = false; }
      renderTables();
    }));

    populateMediaSelect();
    renderAll();
  </script>
</body>
</html>
"""
