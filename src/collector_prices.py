"""Collecteur de prix modulaire (Scryfall API pour Magic + import CSV manuel)."""

from __future__ import annotations

import csv
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol, Sequence

import requests

from src.collector_trends import CollectionResult
from src.config import DB_PATH, MANUAL_PRICES_CSV_PATH, get_float_env, today_iso
from src.db import (
    Item,
    get_active_items,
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
            # Repli sur une édition papier (ex. cartes Reserved List dont la dernière édition est digitale)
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
) -> tuple[int, int, int]:
    """Ingère config/manual_prices.csv sans dupliquer les relevés déjà enregistrés.

    Retourne (inserted, skipped_duplicate_or_comment, errors).
    """
    path = Path(csv_path)
    if not path.exists():
        logger.info("[Prices/Manual] Aucun fichier %s trouvé — étape ignorée.", path)
        return 0, 0, 0

    inserted = 0
    skipped = 0
    errors = 0

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        # Filtre les lignes commentées commençant par '#'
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
    adapters: Sequence[PriceAdapter] | None = None,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionResult:
    """Exécute tous les adaptateurs automatiques + l'import CSV manuel."""
    result = CollectionResult(source="prices")
    active_items = list(items) if items is not None else get_active_items(db_path)
    ts = collected_at or today_iso()

    active_adapters: list[PriceAdapter] = (
        list(adapters)
        if adapters is not None
        else [ScryfallAdapter(session=session, sleep_fn=sleep_fn)]
    )

    # 1. Adaptateurs automatiques (ex. Scryfall pour Magic)
    for item in active_items:
        matching = [adapter for adapter in active_adapters if adapter.supports(item)]
        if not matching:
            result.skipped += 1
            continue

        for adapter in matching:
            result.processed += 1
            try:
                record = adapter.fetch(item)
                if record is None:
                    result.skipped += 1
                    continue
                if not dry_run:
                    insert_price_snapshot(
                        collected_at=record.collected_at or ts,
                        item_id=record.item_id,
                        source=record.source,
                        currency=record.currency,
                        price_type=record.price_type,
                        price_value=record.price_value,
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
                    record.price_value,
                    record.currency,
                    " (dry-run)" if dry_run else "",
                )
            except Exception as exc:  # noqa: BLE001
                result.failed += 1
                logger.error("[Prices/%s] Erreur sur %s : %s", adapter.name, item.item_id, exc)

    # 2. Import hybride CSV manuel (Sneakers / Pokémon / One Piece / Labubu)
    valid_ids = {item.item_id for item in active_items}
    m_inserted, m_skipped, m_errors = import_manual_prices_csv(
        csv_path=manual_csv_path,
        db_path=db_path,
        valid_item_ids=valid_ids if valid_ids else None,
        dry_run=dry_run,
    )
    result.processed += m_inserted + m_errors
    result.succeeded += m_inserted
    result.rows_inserted += m_inserted
    result.failed += m_errors
    result.notes = f"manual_csv: +{m_inserted} insérés, {m_skipped} déjà présents"

    return result
