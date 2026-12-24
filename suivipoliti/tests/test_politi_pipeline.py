"""Tests unitaires et d'intégration pour SuiviPoliti."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from common.types import CollectionResult
from suivipoliti.main import main as cli_main
from suivipoliti.main import seed_demo_database
from suivipoliti.src.analyzer import run_analysis
from suivipoliti.src.collector_press import (
    _compile_entity_patterns,
    collect_gnews_rss,
    collect_press_rss,
    match_entities_in_text,
)
from suivipoliti.src.collector_trends import collect_trends_fr
from suivipoliti.src.collector_wikipedia import collect_wikipedia
from suivipoliti.src.collector_youtube import collect_youtube_fr
from suivipoliti.src.config import ENTITIES_CSV_PATH
from suivipoliti.src.db import (
    Entity,
    get_active_entities,
    get_connection,
    init_db,
    sync_entities_from_csv,
)
from suivipoliti.src.notifier import write_digest_and_notify


class _FakeResponse:
    def __init__(self, *, content: bytes = b"", payload: dict | None = None, status_code: int = 200) -> None:
        self.content = content
        self._payload = payload or {}
        self.status_code = status_code
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, responder) -> None:
        self._responder = responder
        self.posts: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        return self._responder(url, **kwargs)

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs.get("json") or {}))
        return _FakeResponse(payload={"ok": True})


class _FakeTrendsClient:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str]] = []

    def build_payload(self, kw_list, **kwargs):
        self.calls.append((list(kw_list), str(kwargs.get("geo", ""))))

    def interest_over_time(self):
        kw_list, _ = self.calls[-1]
        dates = pd.date_range("2026-12-01", periods=10, freq="D")
        data = {}
        for idx, kw in enumerate(kw_list):
            # Le pivot (idx 0) vaut 20, les autres valent 20*(idx+1)
            data[kw] = [20.0 * (idx + 1)] * 10
        data["isPartial"] = [False] * 10
        return pd.DataFrame(data, index=dates)


class _FakeYouTubeClient:
    def __init__(self) -> None:
        self.search_kwargs_seen: list[dict] = []

    def search(self):
        def _list(**kwargs):
            self.search_kwargs_seen.append(kwargs)
            return SimpleNamespace(
                execute=lambda: {
                    "items": [{"id": {"videoId": "v1"}}, {"id": {"videoId": "v2"}}]
                }
            )

        return SimpleNamespace(list=_list)

    def videos(self):
        return SimpleNamespace(
            list=lambda **_kwargs: SimpleNamespace(
                execute=lambda: {
                    "items": [
                        {"statistics": {"viewCount": "4000"}},
                        {"statistics": {"viewCount": "6000"}},
                    ]
                }
            )
        )


def test_db_init_and_sync_entities(tmp_path: Path) -> None:
    db_path = tmp_path / "politi.db"
    init_db(db_path)
    count = sync_entities_from_csv(ENTITIES_CSV_PATH, db_path)
    assert count >= 20

    entities = get_active_entities(db_path)
    ids = {e.entity_id for e in entities}
    assert "cand_asselineau" in ids
    assert "cand_lisnard" in ids
    assert "parti_upr" in ids
    assert {e.category for e in entities} == {"parti", "candidat"}


def test_acronym_matching_avoids_false_positives() -> None:
    entities = [
        Entity(entity_id="parti_ps", category="parti", name="Parti socialiste", aliases="Parti socialiste|PS"),
        Entity(entity_id="parti_rn", category="parti", name="Rassemblement national", aliases="Rassemblement national|RN"),
        Entity(entity_id="cand_asselineau", category="candidat", name="François Asselineau", aliases="François Asselineau|Asselineau"),
    ]
    patterns = _compile_entity_patterns(entities)

    # "ps" en minuscule ne doit PAS matcher le Parti socialiste
    assert match_entities_in_text("Un post-scriptum (ps) sur le temps qu'il fait", patterns) == []
    # "PS" en majuscule doit matcher
    assert match_entities_in_text("Le PS réunit son bureau national", patterns) == ["parti_ps"]
    # Nom insensible à la casse
    assert match_entities_in_text("Débat avec françois asselineau ce soir", patterns) == ["cand_asselineau"]


def test_collect_press_rss_dedup_and_gnews(tmp_path: Path) -> None:
    db_path = tmp_path / "press.db"
    init_db(db_path)
    sync_entities_from_csv(ENTITIES_CSV_PATH, db_path)
    entities = get_active_entities(db_path)

    feeds_csv = tmp_path / "feeds.csv"
    feeds_csv.write_text(
        "source_id,name,rss_url,active\n"
        "lemonde,Le Monde,https://fake.rss/lemonde.xml,1\n"
        "lefigaro,Le Figaro,https://fake.rss/figaro.xml,1\n",
        encoding="utf-8",
    )

    rss_lm = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Jordan Bardella et Marine Le Pen en meeting</title>
        <link>https://lemonde.fr/art1</link>
        <pubDate>Mon, 21 Dec 2026 08:00:00 +0000</pubDate>
      </item>
      <item>
        <title>La meteo de demain en France</title>
        <link>https://lemonde.fr/art2</link>
        <pubDate>Mon, 21 Dec 2026 09:00:00 +0000</pubDate>
      </item>
    </channel></rss>"""

    rss_fig = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Jordan Bardella repond au PS</title>
        <link>https://lefigaro.fr/art1</link>
        <pubDate>Mon, 21 Dec 2026 10:00:00 +0000</pubDate>
      </item>
    </channel></rss>"""

    gnews_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Article GNews 1</title>
        <link>https://news.google.com/a1</link>
        <source url="https://lemonde.fr">Le Monde</source>
      </item>
      <item>
        <title>Article GNews 2</title>
        <link>https://news.google.com/a2</link>
        <source url="https://lefigaro.fr">Le Figaro</source>
      </item>
    </channel></rss>"""

    def responder(url, **_kwargs):
        if "lemonde" in url:
            return _FakeResponse(content=rss_lm)
        if "figaro" in url:
            return _FakeResponse(content=rss_fig)
        if "news.google.com" in url:
            return _FakeResponse(content=gnews_xml)
        raise AssertionError(f"URL inattendue: {url}")

    session = _FakeSession(responder)
    res = collect_press_rss(
        db_path=db_path,
        entities=entities,
        feeds_csv_path=feeds_csv,
        collected_at="2026-12-21",
        session=session,
        sleep_fn=lambda _: None,
    )
    assert res.succeeded == 2
    assert res.failed == 0

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT metric_name, metric_value FROM attention_snapshots "
            "WHERE entity_id='cand_bardella' AND platform='press_rss'"
        ).fetchall()
    metrics = {r["metric_name"]: r["metric_value"] for r in row}
    assert metrics["mentions_7d"] == 2.0
    assert metrics["sources_7d"] == 2.0

    # Deuxième passage le même jour : les articles sont dédupliqués
    res2 = collect_press_rss(
        db_path=db_path,
        entities=entities,
        feeds_csv_path=feeds_csv,
        collected_at="2026-12-21",
        session=session,
        sleep_fn=lambda _: None,
    )
    assert "0 nouveaux articles" in res2.notes

    # Google News RSS sur 1 entité
    gn_res = collect_gnews_rss(
        db_path=db_path,
        entities=entities[:1],
        collected_at="2026-12-21",
        session=session,
        sleep_fn=lambda _: None,
    )
    assert gn_res.succeeded == 1
    assert gn_res.rows_inserted == 2


def test_collect_wikipedia_trends_and_youtube(tmp_path: Path) -> None:
    db_path = tmp_path / "signals.db"
    init_db(db_path)
    sync_entities_from_csv(ENTITIES_CSV_PATH, db_path)
    entities = get_active_entities(db_path, categories=["candidat"])[:5]

    def wiki_responder(url, **_kwargs):
        if "404" in url:
            return _FakeResponse(status_code=404)
        return _FakeResponse(
            payload={"items": [{"views": 1000}, {"views": 3500}, {"views": 1500}]}
        )

    w_res = collect_wikipedia(
        db_path=db_path,
        entities=entities[:2],
        collected_at="2026-12-21",
        session=_FakeSession(wiki_responder),
        sleep_fn=lambda _: None,
    )
    assert w_res.succeeded == 2
    assert w_res.rows_inserted == 4

    with get_connection(db_path) as conn:
        w_metrics = {
            r["metric_name"]: r["metric_value"]
            for r in conn.execute(
                "SELECT metric_name, metric_value FROM attention_snapshots "
                "WHERE entity_id=? AND platform='wikipedia'",
                (entities[0].entity_id,),
            ).fetchall()
        }
    assert w_metrics["views_7d"] == 6000.0
    assert w_metrics["peak_day_views_7d"] == 3500.0

    # Trends FR par lots de 4 + 1 pivot (5 entités -> 2 lots)
    fake_trends = _FakeTrendsClient()
    t_res = collect_trends_fr(
        db_path=db_path,
        entities=entities,
        collected_at="2026-12-21",
        client=fake_trends,
        sleep_fn=lambda _: None,
    )
    assert t_res.succeeded == 5
    assert len(fake_trends.calls) == 2
    assert all(geo == "FR" for _, geo in fake_trends.calls)
    assert len(fake_trends.calls[0][0]) == 5  # 1 pivot + 4 entités

    # YouTube FR
    fake_yt = _FakeYouTubeClient()
    yt_res = collect_youtube_fr(
        db_path=db_path,
        entities=entities[:1],
        collected_at="2026-12-21",
        client=fake_yt,
    )
    assert yt_res.succeeded == 1
    assert fake_yt.search_kwargs_seen[0]["regionCode"] == "FR"
    assert fake_yt.search_kwargs_seen[0]["relevanceLanguage"] == "fr"


def test_politi_demo_analyzer_html_and_notifier(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "demo_politi.db"
    seed_demo_database(db_path, weeks=6)

    html_file = tmp_path / "index.html"
    report_md = tmp_path / "weekly_report.md"

    out = run_analysis(
        db_path=db_path,
        weekly_export_path=tmp_path / "weekly.csv",
        base100_export_path=tmp_path / "base100.csv",
        press_breakdown_export_path=tmp_path / "press_breakdown.csv",
        press_articles_export_path=tmp_path / "press_articles.csv",
        html_export_path=html_file,
    )
    assert len(out.weekly_df) >= 20
    assert not out.press_articles_df.empty
    assert html_file.exists()
    html_text = html_file.read_text(encoding="utf-8")
    assert "SuiviPoliti" in html_text
    assert "François Asselineau" in html_text
    assert "David Lisnard" in html_text

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:FAKE")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    fake_http = _FakeSession(lambda *_a, **_k: _FakeResponse())
    digest = write_digest_and_notify(
        weekly_df=out.weekly_df,
        results=[CollectionResult(source="press_rss", processed=10, succeeded=10, rows_inserted=50)],
        report_path=report_md,
        session=fake_http,
    )
    assert report_md.exists()
    assert "Top mentions Presse française" in digest
    assert len(fake_http.posts) == 1

    rc = cli_main(["--sources", "none", "--skip-analyze", "--db", str(db_path)])
    assert rc == 0


def test_daily_wikipedia_and_press_curves_on_day1(tmp_path: Path) -> None:
    db_path = tmp_path / "daily_day1.db"
    init_db(db_path)
    sync_entities_from_csv(ENTITIES_CSV_PATH, db_path)
    entities = get_active_entities(db_path, categories=["candidat"])[:2]

    def wiki_daily_responder(_url, **_kwargs):
        return _FakeResponse(
            payload={
                "items": [
                    {"timestamp": "2026121800", "views": 1000},
                    {"timestamp": "2026121900", "views": 1500},
                    {"timestamp": "2026122000", "views": 2000},
                    {"timestamp": "2026122100", "views": 2500},
                ]
            }
        )

    res = collect_wikipedia(
        db_path=db_path,
        entities=entities,
        collected_at="2026-12-22",
        session=_FakeSession(wiki_daily_responder),
        sleep_fn=lambda _: None,
    )
    assert res.succeeded == 2
    # 2 entités × (views_7d + peak_day + 4 daily_views) = 12 lignes
    assert res.rows_inserted == 12

    html_file = tmp_path / "index.html"
    out = run_analysis(
        db_path=db_path,
        weekly_export_path=tmp_path / "weekly.csv",
        base100_export_path=tmp_path / "base100.csv",
        press_breakdown_export_path=tmp_path / "breakdown.csv",
        press_articles_export_path=tmp_path / "articles.csv",
        html_export_path=html_file,
    )
    # 4 jours distincts immédiatement présents dans base100 dès le jour 1
    assert out.entities_base100_df["week"].nunique() == 4
    assert out.entities_base100_df["wiki_base100"].notna().all()
    assert "wiki_daily" in html_file.read_text(encoding="utf-8")


def test_collect_bluesky_fr(tmp_path: Path) -> None:
    from suivipoliti.src.collector_bluesky import collect_bluesky_fr

    db_path = tmp_path / "bsky.db"
    init_db(db_path)
    sync_entities_from_csv(ENTITIES_CSV_PATH, db_path)
    entities = get_active_entities(db_path, categories=["candidat"])[:1]

    # Sans identifiants -> skip proprement
    res_skip = collect_bluesky_fr(
        db_path=db_path,
        entities=entities,
        collected_at="2026-12-24",
        handle="",
        app_password="",
    )
    assert res_skip.skipped == 1
    assert res_skip.rows_inserted == 0

    class _FakeBskySession(_FakeSession):
        def post(self, url, **kwargs):
            self.posts.append((url, kwargs.get("json") or {}))
            return _FakeResponse(payload={"accessJwt": "jwt_fake"})

    def responder(url, **_kwargs):
        assert "app.bsky.feed.searchPosts" in url
        return _FakeResponse(
            payload={
                "posts": [
                    {"likeCount": 12, "repostCount": 4, "replyCount": 2},
                    {"likeCount": 8, "repostCount": 1, "replyCount": 3},
                ]
            }
        )

    res = collect_bluesky_fr(
        db_path=db_path,
        entities=entities,
        collected_at="2026-12-24",
        handle="user.bsky.social",
        app_password="app-password",
        session=_FakeBskySession(responder),
        sleep_fn=lambda _: None,
    )
    assert res.succeeded == 1
    assert res.rows_inserted == 4
    with get_connection(db_path) as conn:
        metrics = {
            r["metric_name"]: r["metric_value"]
            for r in conn.execute(
                "SELECT metric_name, metric_value FROM attention_snapshots WHERE platform='bluesky'"
            ).fetchall()
        }
    assert metrics["posts_7d"] == 2.0
    assert metrics["likes_7d"] == 20.0
    assert metrics["reposts_7d"] == 5.0
    assert metrics["engagement_7d"] == 30.0


