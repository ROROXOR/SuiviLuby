"""Collecteur de prix modulaire (Scryfall Magic, Pokémon TCG API, CSV manuel, FX EUR, anomalies)."""

from __future__ import annotations

import csv
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol, Sequence

import requests

from common.types import CollectionResult
from suiviluby.src.config import DB_PATH, MANUAL_PRICES_CSV_PATH, get_float_env, today_iso
from suiviluby.src.db import (
    Item,
    get_active_items,
    get_latest_price_for_item,
    insert_price_snapshot,
    price_snapshot_exists,
)

logger = logging.getLogger("suiviluby.prices")


@dataclass(frozen=True)
class PriceRecord:
    item_id: str
    source: str
    currency: str
    price_type: str
    price_value: float
    collected_at: str | None = None
    active_listings_count: int | None = None
    sold_30d_count: int | None = None


class PriceAdapter(Protocol):
    """Interface pour brancher facilement de nouvelles sources de prix."""

    name: str

    def supports(self, item: Item) -> bool: ...

    def fetch(self, item: Item) -> PriceRecord | None: ...


class FXConverter:
    """Convertisseur léger vers EUR via api.frankfurter.app (BCE, gratuit, sans clé)."""

    def __init__(self, session: requests.Session | None = None) -> None:
        self.session = session if session is not None else requests.Session()
        self._cache: dict[str, float] = {"EUR": 1.0}

    def get_rate_to_eur(self, currency: str) -> float | None:
        code = currency.strip().upper()
        if code in self._cache:
            return self._cache[code]
        try:
            resp = self.session.get(
                "https://api.frankfurter.app/latest",
                params={"from": code, "to": "EUR"},
                timeout=10,
            )
            resp.raise_for_status()
            rate = (resp.json().get("rates") or {}).get("EUR")
            if rate is not None:
                self._cache[code] = float(rate)
                return self._cache[code]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Prices/FX] Conversion %s->EUR indisponible : %s", code, exc)
        return None

    def to_eur(self, amount: float, currency: str) -> tuple[float, str]:
        code = currency.strip().upper()
        if code == "EUR":
            return round(amount, 2), "EUR"
        rate = self.get_rate_to_eur(code)
        if rate is None:
            return round(amount, 2), code
        return round(amount * rate, 2), "EUR"


class ScryfallAdapter:
    """Adaptateur officiel Scryfall API (prix EUR/USD de référence pour Magic)."""

    name = "scryfall"

    def __init__(
        self,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        sleep_sec: float | None = None,
    ) -> None:
        self.session = session if session is not None else requests.Session()
        self.sleep_fn = sleep_fn
        self.sleep_sec = sleep_sec if sleep_sec is not None else get_float_env("SCRYFALL_SLEEP_SEC", 0.15)
        self.headers = {
            "User-Agent": "SuiviLuby/1.0 (local hype observatory)",
            "Accept": "application/json",
        }

    def supports(self, item: Item) -> bool:
        ref = (item.price_source_url_or_id or "").strip().lower()
        return ref.startswith("scryfall:")

    @staticmethod
    def _extract_price(data: dict) -> tuple[str, float] | None:
        prices = data.get("prices") or {}
        candidates = [
            ("EUR", prices.get("eur")),
            ("EUR", prices.get("eur_foil")),
            ("USD", prices.get("usd")),
            ("USD", prices.get("usd_foil")),
        ]
        for currency, raw_val in candidates:
            if raw_val not in (None, ""):
                return currency, float(raw_val)
        return None

    def fetch(self, item: Item) -> PriceRecord | None:
        raw = (item.price_source_url_or_id or "").strip()
        target = raw[len("scryfall:") :].strip()
        if not target:
            return None

        set_code: str | None = None
        if target.lower().startswith("id:"):
            card_id = target[3:].strip()
            url = f"https://api.scryfall.com/cards/{card_id}"
            params = None
        else:
            if "|" in target:
                target, set_code = [part.strip() for part in target.split("|", 1)]
            url = "https://api.scryfall.com/cards/named"
            params = {"exact": target}
            if set_code:
                params["set"] = set_code

        resp = self.session.get(url, headers=self.headers, params=params, timeout=15)
        self.sleep_fn(self.sleep_sec)
        resp.raise_for_status()
        data = resp.json()

        found = self._extract_price(data)
        if found is None and not target.lower().startswith("id:"):
            search_resp = self.session.get(
                "https://api.scryfall.com/cards/search",
                headers=self.headers,
                params={"q": f'!"{target}" game:paper', "unique": "prints", "order": "released"},
                timeout=15,
            )
            self.sleep_fn(self.sleep_sec)
            if search_resp.status_code == 200:
                for printing in search_resp.json().get("data") or []:
                    found = self._extract_price(printing)
                    if found is not None:
                        break

        if found is not None:
            currency, val = found
            return PriceRecord(
                item_id=item.item_id,
                source="scryfall",
                currency=currency,
                price_type="trend_price",
                price_value=val,
            )

        logger.warning("[Prices/Scryfall] Aucun prix retourné pour %s (%s)", item.item_id, target)
        return None


class TCGdexAdapter:
    """Adaptateur API TCGdex (gratuit, sans clé, prix Cardmarket EUR + TCGplayer USD)."""

    name = "tcgdex"

    def __init__(
        self,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        sleep_sec: float | None = None,
        lang: str = "en",
        max_retries: int = 3,
    ) -> None:
        self.session = session if session is not None else requests.Session()
        self.sleep_fn = sleep_fn
        self.sleep_sec = sleep_sec if sleep_sec is not None else get_float_env("TCGDEX_SLEEP_SEC", 0.25)
        self.lang = lang
        self.max_retries = max_retries
        self.headers = {
            "User-Agent": "SuiviLuby/1.0 (local hype observatory)",
            "Accept": "application/json",
        }

    def supports(self, item: Item) -> bool:
        ref = (item.price_source_url_or_id or "").strip().lower()
        return ref.startswith("tcgdex:")

    @staticmethod
    def _extract_price(card_data: dict) -> tuple[str, str, float] | None:
        pricing = card_data.get("pricing") or {}

        cm = pricing.get("cardmarket") or {}
        cm_currency = str(cm.get("unit") or "EUR").upper()
        for field, ptype in [
            ("trend", "trend_price"),
            ("avg30", "median_sold"),
            ("avg7", "median_sold"),
            ("avg", "median_sold"),
            ("low", "low_ask"),
        ]:
            val = cm.get(field)
            if val not in (None, "", 0, 0.0):
                return cm_currency, ptype, float(val)

        tcgp = pricing.get("tcgplayer") or {}
        tcgp_currency = str(tcgp.get("unit") or "USD").upper()
        for variant in ("holofoil", "reverse-holofoil", "normal", "1st-edition-holofoil", "unlimited-holofoil"):
            vprices = tcgp.get(variant) or {}
            if not isinstance(vprices, dict):
                continue
            for field, ptype in [("marketPrice", "trend_price"), ("midPrice", "median_sold"), ("lowPrice", "low_ask")]:
                val = vprices.get(field)
                if val not in (None, "", 0, 0.0):
                    return tcgp_currency, ptype, float(val)
        return None

    def fetch(self, item: Item) -> PriceRecord | None:
        raw = (item.price_source_url_or_id or "").strip()
        card_id = raw[len("tcgdex:") :].strip()
        if not card_id:
            return None

        url = f"https://api.tcgdex.net/v2/{self.lang}/cards/{card_id}"
        last_exc: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(url, headers=self.headers, timeout=15)
                if resp.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    backoff = 2.0 * attempt
                    logger.warning(
                        "[Prices/TCGdex] HTTP %d sur %s (tentative %d/%d) — pause %.1fs",
                        resp.status_code,
                        card_id,
                        attempt,
                        self.max_retries,
                        backoff,
                    )
                    self.sleep_fn(backoff)
                    continue
                resp.raise_for_status()
                self.sleep_fn(self.sleep_sec)
                card_data = resp.json() or {}
                found = self._extract_price(card_data)
                if found is None:
                    logger.warning("[Prices/TCGdex] Aucun prix retourné pour %s (%s)", item.item_id, card_id)
                    return None
                currency, price_type, val = found
                return PriceRecord(
                    item_id=item.item_id,
                    source="tcgdex",
                    currency=currency,
                    price_type=price_type,
                    price_value=val,
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self.max_retries:
                    self.sleep_fn(2.0 * attempt)
                    continue
                break

        raise RuntimeError(f"Échec TCGdex pour {card_id}: {last_exc}") from last_exc


class OPTCGAdapter:
    """Adaptateur API OPTCG (optcgapi.com — gratuit, sans clé, prix marché One Piece TCG USD)."""

    name = "optcg"

    def __init__(
        self,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        sleep_sec: float | None = None,
        max_retries: int = 3,
    ) -> None:
        self.session = session if session is not None else requests.Session()
        self.sleep_fn = sleep_fn
        self.sleep_sec = sleep_sec if sleep_sec is not None else get_float_env("OPTCG_SLEEP_SEC", 0.3)
        self.max_retries = max_retries
        self.headers = {
            "User-Agent": "SuiviLuby/1.0 (local hype observatory)",
            "Accept": "application/json",
        }

    def supports(self, item: Item) -> bool:
        ref = (item.price_source_url_or_id or "").strip().lower()
        return ref.startswith("optcg:")

    def fetch(self, item: Item) -> PriceRecord | None:
        raw = (item.price_source_url_or_id or "").strip()
        target = raw[len("optcg:") :].strip()
        if not target:
            return None

        variant_id: str | None = None
        if "|" in target:
            card_id, variant_id = [p.strip() for p in target.split("|", 1)]
        else:
            card_id = target

        url = f"https://optcgapi.com/api/sets/card/{card_id}/"
        last_exc: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(url, headers=self.headers, timeout=15)
                if resp.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    self.sleep_fn(2.0 * attempt)
                    continue
                resp.raise_for_status()
                self.sleep_fn(self.sleep_sec)
                variants = resp.json() or []
                if not isinstance(variants, list) or not variants:
                    return None

                chosen = None
                if variant_id:
                    for v in variants:
                        if str(v.get("card_image_id") or "").lower() == variant_id.lower():
                            chosen = v
                            break
                if chosen is None:
                    chosen = variants[0]

                price_val = chosen.get("market_price") or chosen.get("inventory_price")
                if price_val in (None, "", 0, 0.0):
                    logger.warning("[Prices/OPTCG] Aucun prix retourné pour %s (%s)", item.item_id, target)
                    return None

                return PriceRecord(
                    item_id=item.item_id,
                    source="optcg",
                    currency="USD",
                    price_type="trend_price",
                    price_value=float(price_val),
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self.max_retries:
                    self.sleep_fn(2.0 * attempt)
                    continue
                break

        raise RuntimeError(f"Échec OPTCG pour {target}: {last_exc}") from last_exc


class EbayBrowseAdapter:
    """Adaptateur officiel eBay Browse API (optionnel : requiert EBAY_CLIENT_ID + EBAY_CLIENT_SECRET)."""

    name = "ebay_browse"

    def __init__(
        self,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        client_id: str | None = None,
        client_secret: str | None = None,
        marketplace_id: str = "EBAY_FR",
    ) -> None:
        self.session = session if session is not None else requests.Session()
        self.sleep_fn = sleep_fn
        self.client_id = (client_id if client_id is not None else os.getenv("EBAY_CLIENT_ID", "")).strip()
        self.client_secret = (
            client_secret if client_secret is not None else os.getenv("EBAY_CLIENT_SECRET", "")
        ).strip()
        self.marketplace_id = os.getenv("EBAY_MARKETPLACE_ID", marketplace_id).strip() or marketplace_id
        self._token: str | None = None

    def supports(self, item: Item) -> bool:
        ref = (item.price_source_url_or_id or "").strip().lower()
        return ref.startswith("ebay:")

    def _get_token(self) -> str | None:
        if self._token:
            return self._token
        if not self.client_id or not self.client_secret:
            return None
        resp = self.session.post(
            "https://api.ebay.com/identity/v1/oauth2/token",
            auth=(self.client_id, self.client_secret),
            data={
                "grant_type": "client_credentials",
                "scope": "https://api.ebay.com/oauth/api_scope",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=15,
        )
        resp.raise_for_status()
        self._token = str(resp.json().get("access_token") or "") or None
        return self._token

    def fetch(self, item: Item) -> PriceRecord | None:
        raw = (item.price_source_url_or_id or "").strip()
        query = raw[len("ebay:") :].strip()
        if not query:
            return None

        token = self._get_token()
        if not token:
            logger.info("[Prices/eBay] EBAY_CLIENT_ID/SECRET absents — %s ignoré.", item.item_id)
            return None

        resp = self.session.get(
            "https://api.ebay.com/buy/browse/v1/item_summary/search",
            params={"q": query, "limit": "20", "sort": "price"},
            headers={
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": self.marketplace_id,
            },
            timeout=15,
        )
        resp.raise_for_status()
        self.sleep_fn(0.3)
        data = resp.json() or {}
        summaries = data.get("itemSummaries") or []
        prices: list[tuple[float, str]] = []
        for s in summaries:
            p = s.get("price") or {}
            if p.get("value"):
                try:
                    prices.append((float(p["value"]), str(p.get("currency") or "EUR").upper()))
                except ValueError:
                    pass
        if not prices:
            return None

        # Médiane des 5 annonces les plus basses pour lisser les accessoires hors-sujet
        top_low = sorted(prices, key=lambda x: x[0])[:5]
        mid_price, mid_cur = top_low[len(top_low) // 2]
        total_listings = int(data.get("total") or len(summaries))
        return PriceRecord(
            item_id=item.item_id,
            source="ebay_browse",
            currency=mid_cur,
            price_type="low_ask",
            price_value=mid_price,
            active_listings_count=total_listings,
        )


def _check_price_anomaly(
    *,
    item_id: str,
    new_price_eur: float,
    collected_at: str,
    db_path: Path | str,
    threshold_pct: float,
) -> str | None:
    """Détecte un saut de prix suspect (> threshold_pct %) par rapport au dernier relevé."""
    prev = get_latest_price_for_item(item_id, before_date=collected_at, db_path=db_path)
    if prev is None:
        return None
    prev_date, prev_val, prev_cur = prev
    if prev_val <= 0 or prev_cur != "EUR":
        return None
    delta_pct = ((new_price_eur - prev_val) / prev_val) * 100.0
    if abs(delta_pct) >= threshold_pct:
        msg = (
            f"{item_id} : variation inhabituelle de {delta_pct:+.1f}% "
            f"({prev_val:.2f} EUR le {prev_date} -> {new_price_eur:.2f} EUR le {collected_at})"
        )
        logger.warning("[Prices/Anomalie] %s", msg)
        return msg
    return None


def _parse_optional_int(value: str | None) -> int | None:
    if value is None or value.strip() == "":
        return None
    return int(float(value.strip()))


def import_manual_prices_csv(
    *,
    csv_path: Path | str = MANUAL_PRICES_CSV_PATH,
    db_path: Path | str = DB_PATH,
    valid_item_ids: set[str] | None = None,
    dry_run: bool = False,
    fx: FXConverter | None = None,
    anomaly_threshold_pct: float | None = None,
    anomalies_out: list[str] | None = None,
) -> tuple[int, int, int]:
    """Ingère config/manual_prices.csv sans dupliquer les relevés déjà enregistrés."""
    path = Path(csv_path)
    if not path.exists():
        logger.info("[Prices/Manual] Aucun fichier %s trouvé — étape ignorée.", path)
        return 0, 0, 0

    inserted = 0
    skipped = 0
    errors = 0
    threshold = (
        anomaly_threshold_pct
        if anomaly_threshold_pct is not None
        else get_float_env("PRICE_ANOMALY_THRESHOLD_PCT", 50.0)
    )

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        clean_lines = [line for line in handle if not line.lstrip().startswith("#")]

    if len(clean_lines) <= 1:
        return 0, 0, 0

    reader = csv.DictReader(clean_lines)
    for row_idx, row in enumerate(reader, start=2):
        item_id = (row.get("item_id") or "").strip()
        if not item_id:
            skipped += 1
            continue
        if valid_item_ids is not None and item_id not in valid_item_ids:
            logger.warning("[Prices/Manual] Ligne %d : item_id inconnu '%s' ignoré.", row_idx, item_id)
            errors += 1
            continue

        collected_at = (row.get("collected_at") or today_iso()).strip()
        source = (row.get("source") or "manual").strip()
        currency = (row.get("currency") or "EUR").strip().upper()
        price_type = (row.get("price_type") or "median_sold").strip()
        raw_price = (row.get("price_value") or "").strip()

        if not raw_price:
            errors += 1
            continue

        try:
            price_value = float(raw_price.replace(",", "."))
            active_listings = _parse_optional_int(row.get("active_listings_count"))
            sold_30d = _parse_optional_int(row.get("sold_30d_count"))
        except ValueError as exc:
            logger.warning("[Prices/Manual] Ligne %d invalide pour %s : %s", row_idx, item_id, exc)
            errors += 1
            continue

        if price_snapshot_exists(
            collected_at=collected_at,
            item_id=item_id,
            source=source,
            price_type=price_type,
            db_path=db_path,
        ):
            skipped += 1
            continue

        if fx is not None and currency != "EUR":
            price_value, currency = fx.to_eur(price_value, currency)

        if currency == "EUR":
            anomaly = _check_price_anomaly(
                item_id=item_id,
                new_price_eur=price_value,
                collected_at=collected_at,
                db_path=db_path,
                threshold_pct=threshold,
            )
            if anomaly and anomalies_out is not None:
                anomalies_out.append(anomaly)

        if not dry_run:
            insert_price_snapshot(
                collected_at=collected_at,
                item_id=item_id,
                source=source,
                currency=currency,
                price_type=price_type,
                price_value=price_value,
                active_listings_count=active_listings,
                sold_30d_count=sold_30d,
                db_path=db_path,
            )
        inserted += 1
        logger.info(
            "[Prices/Manual] %s (%s) -> %.2f %s [%s]%s",
            item_id,
            collected_at,
            price_value,
            currency,
            price_type,
            " (dry-run)" if dry_run else "",
        )

    return inserted, skipped, errors


def collect_prices(
    *,
    db_path: Path | str = DB_PATH,
    items: Sequence[Item] | None = None,
    manual_csv_path: Path | str = MANUAL_PRICES_CSV_PATH,
    collected_at: str | None = None,
    dry_run: bool = False,
    skip_existing: bool = True,
    adapters: Sequence[PriceAdapter] | None = None,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    fx_converter: FXConverter | None = None,
    anomalies_out: list[str] | None = None,
) -> CollectionResult:
    """Exécute les adaptateurs automatiques (Scryfall, Pokémon TCG) + import CSV manuel."""
    result = CollectionResult(source="prices")
    active_items = list(items) if items is not None else get_active_items(db_path)
    ts = collected_at or today_iso()
    threshold = get_float_env("PRICE_ANOMALY_THRESHOLD_PCT", 50.0)
    fx = fx_converter if fx_converter is not None else FXConverter(session=session)

    active_adapters: list[PriceAdapter] = (
        list(adapters)
        if adapters is not None
        else [
            ScryfallAdapter(session=session, sleep_fn=sleep_fn),
            TCGdexAdapter(session=session, sleep_fn=sleep_fn),
            OPTCGAdapter(session=session, sleep_fn=sleep_fn),
            EbayBrowseAdapter(session=session, sleep_fn=sleep_fn),
        ]
    )

    for item in active_items:
        matching = [adapter for adapter in active_adapters if adapter.supports(item)]
        if not matching:
            result.skipped += 1
            continue

        for adapter in matching:
            if skip_existing and price_snapshot_exists(
                collected_at=ts,
                item_id=item.item_id,
                source=adapter.name,
                db_path=db_path,
            ):
                logger.info("[Prices/%s] %s déjà collecté le %s — ignoré.", adapter.name, item.item_id, ts)
                result.skipped += 1
                continue

            result.processed += 1
            try:
                record = adapter.fetch(item)
                if record is None:
                    result.skipped += 1
                    continue

                rec_date = record.collected_at or ts
                price_val, currency = fx.to_eur(record.price_value, record.currency)
                if currency == "EUR":
                    anomaly = _check_price_anomaly(
                        item_id=record.item_id,
                        new_price_eur=price_val,
                        collected_at=rec_date,
                        db_path=db_path,
                        threshold_pct=threshold,
                    )
                    if anomaly and anomalies_out is not None:
                        anomalies_out.append(anomaly)

                if not dry_run:
                    insert_price_snapshot(
                        collected_at=rec_date,
                        item_id=record.item_id,
                        source=record.source,
                        currency=currency,
                        price_type=record.price_type,
                        price_value=price_val,
                        active_listings_count=record.active_listings_count,
                        sold_30d_count=record.sold_30d_count,
                        db_path=db_path,
                    )
                    result.rows_inserted += 1
                result.succeeded += 1
                logger.info(
                    "[Prices/%s] %s -> %.2f %s%s",
                    adapter.name,
                    item.item_id,
                    price_val,
                    currency,
                    " (dry-run)" if dry_run else "",
                )
            except Exception as exc:  # noqa: BLE001
                result.failed += 1
                logger.error("[Prices/%s] Erreur sur %s : %s", adapter.name, item.item_id, exc)

    valid_ids = {item.item_id for item in active_items}
    m_inserted, m_skipped, m_errors = import_manual_prices_csv(
        csv_path=manual_csv_path,
        db_path=db_path,
        valid_item_ids=valid_ids if valid_ids else None,
        dry_run=dry_run,
        fx=fx,
        anomaly_threshold_pct=threshold,
        anomalies_out=anomalies_out,
    )
    result.processed += m_inserted + m_errors
    result.succeeded += m_inserted
    result.rows_inserted += m_inserted
    result.failed += m_errors
    result.notes = f"manual_csv: +{m_inserted} insérés, {m_skipped} déjà présents"

    return result
