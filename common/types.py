"""Types partagés entre les collecteurs."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CollectionResult:
    source: str
    processed: int = 0
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    rows_inserted: int = 0
    notes: str = ""
