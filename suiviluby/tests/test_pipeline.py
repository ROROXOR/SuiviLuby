"""Tests unitaires et d'intégration pour SuiviLuby (Hype Observatory)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from common.types import CollectionResult
from suiviluby.main import main as cli_main
from suiviluby.main import seed_demo_database
from suiviluby.src.analyzer import run_analysis
from suiviluby.src.collector_prices import FXConverter, ScryfallAdapter, TCGdexAdapter, collect_prices
from suiviluby.src.collector_reddit import collect_reddit
from suiviluby.src.collector_trends import collect_trends
from suiviluby.src.collector_youtube import collect_youtube
from suiviluby.src.config import ITEMS_CSV_PATH
from suiviluby.src.db import (
    get_active_items,
    get_connection,
    init_db,
    insert_attention_snapshots_bulk,
    insert_price_snapshot,
    sync_items_from_csv,
)
from suiviluby.src.notifier import write_digest_and_notify


class _FakeTrendsClient:
    def __init__(self, fail_once_429: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.fail_once_429 = fail_once_429
        self._failed = False

    def build_payload(self, kw_list, **_kwargs):
        self.calls.append(list(kw_list))

    def interest_over_time(self):
        if self.fail_once_429 and not self._failed:
            self._failed = True
            raise RuntimeError("429 Too Many Requests")
        kw_list = self.calls[-1]
        dates = pd.date_range("2026-12-01", periods=10, freq="D")
        data = {}
        for idx, kw in enumerate(kw_list):
            data[kw] = [40 + idx * 10 + i for i in range(10)]
        data["isPartial"] = [False] * 10
        return pd.DataFrame(data, index=dates)


class _FakeYouTubeClient:
    def __init__(self) -> None:
        self.search_calls = 0

    def search(self):
        def _exec():
            self.search_calls += 1
            return {
                "items": [
                    {"id": {"videoId": "vid1"}},
                    {"id": {"videoId": "vid2"}},
                    {"id": {"videoId": "vid2"}},  # doublon volontaire
                ]
            }

        return SimpleNamespace(list=lambda **_kwargs: SimpleNamespace(execute=_exec))

    def videos(self):
        return SimpleNamespace(
            list=lambda **_kwargs: SimpleNamespace(
                execute=lambda: {
                    "items": [
                        {"statistics": {"viewCount": "1200"}},
                        {"statistics": {"viewCount": "3800"}},
                    ]
                }
            )
        )


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200, content: bytes = b"") -> None:
        self._payload = payload
        self.status_code = status_code
        self.content = content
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
        return _FakeResponse({"ok": True})


def test_db_init_and_sync_items(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    init_db(db_path)
    count = sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    assert count == 15

    items = get_active_items(db_path)
    assert len(items) == 15
    categories = {item.category for item in items}
    assert categories == {"sneakers", "pokemon", "magic", "one_piece", "labubu"}

    sheoldred = next(i for i in items if i.item_id == "mtg_sheoldred_apocalypse")
    assert sheoldred.name == "Sheoldred, the Apocalypse"
    assert sheoldred.price_source_url_or_id == "scryfall:Sheoldred, the Apocalypse"

    charizard = next(i for i in items if i.item_id == "pkmn_151_charizard_sir")
    assert charizard.price_source_url_or_id == "tcgdex:sv03.5-199"


def test_collect_trends_paired_anchor_and_skip_existing(tmp_path: Path) -> None:
    db_path = tmp_path / "trends.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    items = get_active_items(db_path, categories=["sneakers"])[:2]

    fake_client = _FakeTrendsClient(fail_once_429=True)
    sleeps: list[float] = []
    res = collect_trends(
        db_path=db_path,
        items=items,
        collected_at="2026-12-21",
        client=fake_client,
        sleep_fn=sleeps.append,
    )

    assert res.succeeded == 2
    assert res.failed == 0
    # 5 lignes ancre inter-marchés + 4 lignes paires culture/finance
    assert res.rows_inserted == 9
    assert len(fake_client.calls[0]) == 5  # ancre 5 catégories (tentative 1 -> 429)
    assert len(fake_client.calls[1]) == 5  # ancre 5 catégories (retry OK)
    assert all(len(call) == 2 for call in fake_client.calls[2:])  # paires par item

    # Deuxième passage le même jour avec skip_existing=True : 0 nouvel appel
    calls_before = len(fake_client.calls)
    res2 = collect_trends(
        db_path=db_path,
        items=items,
        collected_at="2026-12-21",
        client=fake_client,
        sleep_fn=sleeps.append,
        skip_existing=True,
    )
    assert len(fake_client.calls) == calls_before
    assert res2.skipped == 2
    assert res2.rows_inserted == 0


def test_collect_youtube_stats_and_skip_existing(tmp_path: Path) -> None:
    db_path = tmp_path / "yt.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    items = get_active_items(db_path, categories=["one_piece"])[:1]

    yt = _FakeYouTubeClient()
    res = collect_youtube(db_path=db_path, items=items, collected_at="2026-12-21", client=yt)
    assert res.succeeded == 1
    assert res.rows_inserted == 2
    assert yt.search_calls == 1

    # Re-run le même jour : ne consomme pas de quota YouTube
    res2 = collect_youtube(
        db_path=db_path, items=items, collected_at="2026-12-21", client=yt, skip_existing=True
    )
    assert res2.skipped == 1
    assert yt.search_calls == 1


def test_collect_reddit_hobby_vs_finance(tmp_path: Path) -> None:
    db_path = tmp_path / "reddit.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    items = get_active_items(db_path, categories=["pokemon"])[:1]

    recent_ts = (datetime.now(timezone.utc) - timedelta(days=2)).timestamp()
    old_ts = (datetime.now(timezone.utc) - timedelta(days=15)).timestamp()

    def responder(url, **_kwargs):
        if "PokeInvesting" in url:
            return _FakeResponse(
                {
                    "data": {
                        "children": [
                            {"data": {"id": "p1", "created_utc": recent_ts, "score": 50, "num_comments": 12}},
                            {"data": {"id": "p2", "created_utc": recent_ts, "score": 30, "num_comments": 8}},
                            {"data": {"id": "old", "created_utc": old_ts, "score": 999, "num_comments": 99}},
                        ]
                    }
                }
            )
        return _FakeResponse(
            {
                "data": {
                    "children": [
                        {"data": {"id": "h1", "created_utc": recent_ts, "score": 20, "num_comments": 5}},
                    ]
                }
            }
        )

    res = collect_reddit(
        db_path=db_path,
        items=items,
        collected_at="2026-12-21",
        session=_FakeSession(responder),
        sleep_fn=lambda _: None,
    )
    assert res.succeeded == 1
    assert res.rows_inserted == 6

    with get_connection(db_path) as conn:
        metrics = {
            r["metric_name"]: r["metric_value"]
            for r in conn.execute("SELECT metric_name, metric_value FROM attention_snapshots").fetchall()
        }
    assert metrics["posts_7d"] == 3.0
    assert metrics["finance_share_7d"] == pytest.approx(2 / 3, rel=1e-3)


def test_collect_reddit_rss_fallback_on_403(tmp_path: Path) -> None:
    db_path = tmp_path / "reddit_rss.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    items = get_active_items(db_path, categories=["sneakers"])[:1]

    recent_iso = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    old_iso = (datetime.now(timezone.utc) - timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    atom_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>t3_abc1</id><updated>{recent_iso}</updated><title>Jordan 1</title></entry>
      <entry><id>t3_old1</id><updated>{old_iso}</updated><title>Old post</title></entry>
    </feed>""".encode("utf-8")

    def responder(url, **_kwargs):
        if "search.json" in url:
            return _FakeResponse({}, status_code=403)
        if "search/.rss" in url:
            return _FakeResponse({}, status_code=200, content=atom_xml)
        raise AssertionError(f"URL inattendue: {url}")

    res = collect_reddit(
        db_path=db_path,
        items=items,
        collected_at="2026-12-21",
        session=_FakeSession(responder),
        sleep_fn=lambda _: None,
    )
    assert res.succeeded == 1
    assert res.rows_inserted == 1  # posts_7d uniquement (pas de faux 0 pour upvotes/comments)

    with get_connection(db_path) as conn:
        metrics = {
            r["metric_name"]: r["metric_value"]
            for r in conn.execute("SELECT metric_name, metric_value FROM attention_snapshots").fetchall()
        }
    assert metrics == {"posts_7d": 1.0}


def test_prices_scryfall_tcgdex_fx_and_anomaly(tmp_path: Path) -> None:
    db_path = tmp_path / "prices.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    items = get_active_items(db_path)

    # Ancien prix pour déclencher une anomalie (+105%) sur snk_aj1_lost_found
    insert_price_snapshot(
        collected_at="2026-12-14",
        item_id="snk_aj1_lost_found",
        source="manual_stockx",
        currency="EUR",
        price_type="median_sold",
        price_value=200.0,
        db_path=db_path,
    )

    manual_csv = tmp_path / "manual_prices.csv"
    manual_csv.write_text(
        "collected_at,item_id,source,currency,price_type,price_value,active_listings_count,sold_30d_count\n"
        "2026-12-21,snk_aj1_lost_found,manual_stockx,EUR,median_sold,410.0,120,45\n",
        encoding="utf-8",
    )

    attempts = {"pkmn": 0}

    def responder(url, **_kwargs):
        if "frankfurter.app" in url:
            return _FakeResponse({"rates": {"EUR": 0.9}})
        if "api.scryfall.com" in url:
            return _FakeResponse({"prices": {"usd": "100.00"}})
        if "api.tcgdex.net" in url:
            attempts["pkmn"] += 1
            if attempts["pkmn"] == 1:
                return _FakeResponse({}, status_code=502)  # test retry
            return _FakeResponse({"pricing": {"cardmarket": {"unit": "EUR", "trend": 301.5}}})
        raise AssertionError(f"URL inattendue: {url}")

    session = _FakeSession(responder)
    adapters = [
        ScryfallAdapter(session=session, sleep_fn=lambda _: None),
        TCGdexAdapter(session=session, sleep_fn=lambda _: None),
    ]
    fx = FXConverter(session=session)
    anomalies: list[str] = []

    res = collect_prices(
        db_path=db_path,
        items=items,
        manual_csv_path=manual_csv,
        collected_at="2026-12-21",
        adapters=adapters,
        fx_converter=fx,
        anomalies_out=anomalies,
    )

    # 3 Magic + 3 Pokémon + 1 manuel = 7 relevés
    assert res.rows_inserted == 7
    assert res.failed == 0
    assert len(anomalies) == 1
    assert "snk_aj1_lost_found" in anomalies[0]

    with get_connection(db_path) as conn:
        mtg_row = conn.execute(
            "SELECT price_value, currency FROM price_snapshots WHERE item_id='mtg_the_one_ring'"
        ).fetchone()
        pkmn_row = conn.execute(
            "SELECT price_value, currency FROM price_snapshots WHERE item_id='pkmn_151_charizard_sir'"
        ).fetchone()
    # 100 USD * 0.9 = 90 EUR
    assert mtg_row["currency"] == "EUR"
    assert mtg_row["price_value"] == pytest.approx(90.0)
    assert pkmn_row["currency"] == "EUR"
    assert pkmn_row["price_value"] == pytest.approx(301.5)


def test_analyzer_html_and_notifier(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "demo.db"
    seed_demo_database(db_path, weeks=8)

    weekly_csv = tmp_path / "weekly.csv"
    cat_csv = tmp_path / "cat.csv"
    mt_csv = tmp_path / "mt.csv"
    html_file = tmp_path / "index.html"
    report_md = tmp_path / "weekly_report.md"

    out = run_analysis(
        db_path=db_path,
        weekly_export_path=weekly_csv,
        category_export_path=cat_csv,
        market_trends_export_path=mt_csv,
        html_export_path=html_file,
    )

    assert len(out.weekly_df) == 15
    assert not out.market_trends_df.empty
    assert html_file.exists()
    html_text = html_file.read_text(encoding="utf-8")
    assert "SuiviLuby" in html_text
    assert "lbb_fall_in_wild" in html_text

    # Test notifier Telegram simulé
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:FAKE_TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999999")
    fake_http = _FakeSession(lambda *_a, **_k: _FakeResponse({}))

    digest = write_digest_and_notify(
        weekly_df=out.weekly_df,
        results=[CollectionResult(source="google_trends", processed=15, succeeded=15, rows_inserted=35)],
        anomalies=["test_item : +75.0% <alert>"],
        report_path=report_md,
        session=fake_http,
    )
    assert report_md.exists()
    assert "RETOURNEMENT_POTENTIEL" in digest
    assert "Anomalies de prix" in digest
    assert len(fake_http.posts) == 1
    assert "api.telegram.org/bot123456:FAKE_TOKEN/sendMessage" in fake_http.posts[0][0]
    tg_payload = fake_http.posts[0][1]
    assert tg_payload["parse_mode"] == "HTML"
    assert "<pre>" in tg_payload["text"]
    assert "&lt;alert&gt;" in tg_payload["text"]

    # Vérifie que le CLI main.py fonctionne sans erreur en mode --sources none --skip-analyze
    rc = cli_main(["--sources", "none", "--skip-analyze", "--db", str(db_path)])
    assert rc == 0


def test_optcg_and_ebay_adapters(tmp_path: Path) -> None:
    from suiviluby.src.collector_prices import EbayBrowseAdapter, OPTCGAdapter
    from suiviluby.src.db import Item

    db_path = tmp_path / "optcg_ebay.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)

    def responder(url, **_kwargs):
        if "frankfurter.app" in url:
            return _FakeResponse({"rates": {"EUR": 0.9}})
        if "optcgapi.com" in url:
            return _FakeResponse(
                [
                    {"card_image_id": "OP05-119", "market_price": 20.0},
                    {"card_image_id": "OP05-119_p2", "market_price": 4000.0},
                ]
            )
        if "api.ebay.com/buy/browse" in url:
            return _FakeResponse(
                {
                    "total": 42,
                    "itemSummaries": [
                        {"price": {"value": "100.0", "currency": "EUR"}},
                        {"price": {"value": "110.0", "currency": "EUR"}},
                        {"price": {"value": "120.0", "currency": "EUR"}},
                    ],
                }
            )
        raise AssertionError(f"URL inattendue: {url}")

    class _FakeEbaySession(_FakeSession):
        def post(self, url, **kwargs):
            self.posts.append((url, kwargs.get("data") or {}))
            return _FakeResponse({"access_token": "ebay_tok"})

    sess = _FakeEbaySession(responder)
    items = [
        Item(
            item_id="op_luffy_manga_op05",
            category="one_piece",
            name="Luffy Manga OP05-119",
            price_source_url_or_id="optcg:OP05-119|OP05-119_p2",
        ),
        Item(
            item_id="snk_aj1_lost_found",
            category="sneakers",
            name="Air Jordan 1 Lost & Found",
            price_source_url_or_id="ebay:Jordan 1 Lost and Found",
        ),
    ]
    res = collect_prices(
        db_path=db_path,
        items=items,
        manual_csv_path=tmp_path / "missing.csv",
        collected_at="2026-12-24",
        adapters=[
            OPTCGAdapter(session=sess, sleep_fn=lambda _: None),
            EbayBrowseAdapter(
                session=sess,
                sleep_fn=lambda _: None,
                client_id="cid",
                client_secret="csec",
            ),
        ],
        fx_converter=FXConverter(session=sess),
    )
    assert res.rows_inserted == 2
    assert res.failed == 0
    with get_connection(db_path) as conn:
        op_row = conn.execute(
            "SELECT price_value, currency, source FROM price_snapshots WHERE item_id='op_luffy_manga_op05'"
        ).fetchone()
        eb_row = conn.execute(
            "SELECT price_value, active_listings_count, source FROM price_snapshots WHERE item_id='snk_aj1_lost_found'"
        ).fetchone()
    # 4000 USD * 0.9 = 3600 EUR
    assert op_row["source"] == "optcg"
    assert op_row["currency"] == "EUR"
    assert op_row["price_value"] == pytest.approx(3600.0)
    assert eb_row["source"] == "ebay_browse"
    assert eb_row["price_value"] == pytest.approx(110.0)
    assert eb_row["active_listings_count"] == 42

