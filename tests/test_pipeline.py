"""Tests unitaires et d'intégration pour SuiviLuby (Hype Observatory)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from main import main as cli_main
from main import seed_demo_database
from src.analyzer import run_analysis
from src.collector_prices import ScryfallAdapter, collect_prices
from src.collector_reddit import collect_reddit
from src.collector_trends import collect_trends
from src.collector_youtube import collect_youtube
from src.config import ITEMS_CSV_PATH
from src.db import (
    get_active_items,
    get_connection,
    init_db,
    insert_attention_snapshots_bulk,
    insert_price_snapshot,
    sync_items_from_csv,
)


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
    def search(self):
        return SimpleNamespace(
            list=lambda **_kwargs: SimpleNamespace(
                execute=lambda: {
                    "items": [
                        {"id": {"videoId": "vid1"}},
                        {"id": {"videoId": "vid2"}},
                        {"id": {"videoId": "vid2"}},  # doublon volontaire
                    ]
                }
            )
        )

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
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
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

    def get(self, url, **kwargs):
        return self._responder(url, **kwargs)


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


def test_collect_trends_paired_and_retry(tmp_path: Path) -> None:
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
    assert res.rows_inserted == 4
    # Au moins 1 backoff 429 + 1 pause entre items
    assert len(sleeps) >= 2
    # Chaque appel doit envoyer la paire (culture, finance) ensemble
    assert all(len(call) == 2 for call in fake_client.calls)

    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM attention_snapshots WHERE platform='google_trends'").fetchall()
    assert len(rows) == 4


def test_collect_youtube_stats(tmp_path: Path) -> None:
    db_path = tmp_path / "yt.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    items = get_active_items(db_path, categories=["one_piece"])[:1]

    res = collect_youtube(
        db_path=db_path,
        items=items,
        collected_at="2026-12-21",
        client=_FakeYouTubeClient(),
    )
    assert res.succeeded == 1
    assert res.rows_inserted == 2

    with get_connection(db_path) as conn:
        metrics = {
            r["metric_name"]: r["metric_value"]
            for r in conn.execute("SELECT metric_name, metric_value FROM attention_snapshots").fetchall()
        }
    assert metrics["new_videos_7d"] == 2.0
    assert metrics["views_7d"] == 5000.0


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
    assert res.rows_inserted == 6  # posts, upvotes, comments + hobby, finance, finance_share

    with get_connection(db_path) as conn:
        metrics = {
            r["metric_name"]: r["metric_value"]
            for r in conn.execute("SELECT metric_name, metric_value FROM attention_snapshots").fetchall()
        }
    assert metrics["posts_7d"] == 3.0
    assert metrics["upvotes_7d"] == 100.0
    assert metrics["comments_7d"] == 25.0
    assert metrics["posts_7d_hobby"] == 1.0
    assert metrics["posts_7d_finance"] == 2.0
    assert metrics["finance_share_7d"] == pytest.approx(2 / 3, rel=1e-3)


def test_collect_prices_scryfall_and_manual_csv_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "prices.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)
    items = get_active_items(db_path)

    manual_csv = tmp_path / "manual_prices.csv"
    manual_csv.write_text(
        "collected_at,item_id,source,currency,price_type,price_value,active_listings_count,sold_30d_count\n"
        "# commentaire ignoré\n"
        "2026-12-21,snk_aj1_lost_found,manual_stockx,EUR,median_sold,390.5,120,45\n",
        encoding="utf-8",
    )

    def scryfall_responder(_url, **_kwargs):
        return _FakeResponse({"prices": {"eur": "615.25", "usd": "680.00"}})

    adapter = ScryfallAdapter(session=_FakeSession(scryfall_responder), sleep_fn=lambda _: None)

    res1 = collect_prices(
        db_path=db_path,
        items=items,
        manual_csv_path=manual_csv,
        collected_at="2026-12-21",
        adapters=[adapter],
    )
    # 3 cartes Magic via Scryfall + 1 ligne CSV manuelle
    assert res1.rows_inserted == 4
    assert res1.failed == 0

    # Relancer ne duplique PAS la ligne CSV manuelle
    res2 = collect_prices(
        db_path=db_path,
        items=items,
        manual_csv_path=manual_csv,
        collected_at="2026-12-21",
        adapters=[],
    )
    assert res2.rows_inserted == 0


def test_analyzer_metrics_and_divergence(tmp_path: Path) -> None:
    db_path = tmp_path / "analyze.db"
    init_db(db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, db_path)

    # Construit un scénario clair de RETOURNEMENT_POTENTIEL sur lbb_fall_in_wild :
    # Prix proche du pic sur 90j, mais attention (Trends & YouTube) en chute nette sur 4 semaines
    dates = ["2026-09-21", "2026-11-21", "2026-11-28", "2026-12-05", "2026-12-12", "2026-12-21"]
    prices = [100.0, 140.0, 150.0, 160.0, 158.0, 155.0]  # proche du pic 160 (-3.1%)
    culture = [80.0, 90.0, 80.0, 70.0, 60.0, 45.0]       # -50% sur ~4 semaines
    finance = [30.0, 45.0, 44.0, 42.0, 40.0, 35.0]
    views = [100000, 95000, 90000, 85000, 80000, 40000]  # vélocité fortement négative

    for d, p, c, f, v in zip(dates, prices, culture, finance, views):
        insert_price_snapshot(
            collected_at=d,
            item_id="lbb_fall_in_wild",
            source="manual",
            currency="EUR",
            price_type="median_sold",
            price_value=p,
            db_path=db_path,
        )
        insert_attention_snapshots_bulk(
            [
                (d, "lbb_fall_in_wild", "google_trends", "score_culture", c),
                (d, "lbb_fall_in_wild", "google_trends", "score_finance", f),
                (d, "lbb_fall_in_wild", "youtube", "views_7d", float(v)),
            ],
            db_path=db_path,
        )

    weekly_csv = tmp_path / "weekly.csv"
    cat_csv = tmp_path / "cat.csv"
    out = run_analysis(db_path=db_path, weekly_export_path=weekly_csv, category_export_path=cat_csv)

    assert weekly_csv.exists()
    assert cat_csv.exists()

    row = out.weekly_df[out.weekly_df["item_id"] == "lbb_fall_in_wild"].iloc[0]
    assert row["price_delta_30d_pct"] == pytest.approx(10.71, abs=0.1)
    assert row["price_delta_90d_pct"] == pytest.approx(55.0, abs=0.1)
    assert row["trends_overheating_ratio"] == pytest.approx(35.0 / 46.0, abs=0.001)
    assert row["content_velocity_4w"] < -0.4
    assert row["divergence_signal"] == "RETOURNEMENT_POTENTIEL"


def test_seed_demo_and_cli_sources_none(tmp_path: Path) -> None:
    demo_db = tmp_path / "demo.db"
    seed_demo_database(demo_db, weeks=8)

    out = run_analysis(
        db_path=demo_db,
        weekly_export_path=tmp_path / "demo_weekly.csv",
        category_export_path=tmp_path / "demo_cat.csv",
    )
    assert len(out.weekly_df) == 15
    assert not out.categories_base100_df.empty
    assert set(out.categories_base100_df["category"]) == {
        "sneakers",
        "pokemon",
        "magic",
        "one_piece",
        "labubu",
    }

    # Vérifie que le CLI main.py fonctionne sans erreur en mode --sources none
    rc = cli_main(["--sources", "none", "--db", str(demo_db)])
    assert rc == 0
