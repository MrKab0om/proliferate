"""
CSV inventory import/export. Tolerant of common header variants used by
Deckbox, ManaBox, and generic spreadsheet exports.
"""
import csv
import io

from ..schemas import InventoryItemIn

# canonical field -> accepted header names (lowercased, spaces/underscores stripped)
_HEADER_ALIASES: dict[str, list[str]] = {
    "card_name": ["name", "cardname", "card"],
    "set_code": ["setcode", "edition", "set", "editioncode"],
    "collector_number": ["collectornumber", "cardnumber", "number", "cn"],
    "quantity": ["quantity", "qty", "count"],
    "foil": ["foil", "printing", "isfoil"],
    "condition": ["condition", "cond"],
    "language": ["language", "lang"],
    "notes": ["notes", "note", "comment", "comments"],
}


def _normalize_header(h: str) -> str:
    return h.strip().lower().replace(" ", "").replace("_", "").replace("-", "")


def _build_header_index(fieldnames: list[str]) -> dict[str, str]:
    """Maps canonical field name -> actual CSV column name present."""
    normalized = {_normalize_header(f): f for f in fieldnames}
    index: dict[str, str] = {}
    for canonical, aliases in _HEADER_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                index[canonical] = normalized[alias]
                break
    return index


def _parse_foil(value: str | None) -> bool:
    if not value:
        return False
    v = value.strip().lower()
    return v in ("true", "yes", "y", "1", "foil")


def parse_csv(text: str) -> tuple[list[InventoryItemIn], list[str]]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], ["CSV has no header row."]

    header_index = _build_header_index(reader.fieldnames)
    warnings: list[str] = []
    if "card_name" not in header_index:
        return [], ["Could not find a card name column (expected one of: Name, Card, Card Name)."]

    items: list[InventoryItemIn] = []
    for row_num, row in enumerate(reader, start=2):
        name = (row.get(header_index["card_name"]) or "").strip()
        if not name:
            continue
        try:
            qty_raw = row.get(header_index.get("quantity", ""), "1") or "1"
            quantity = int(float(qty_raw))
        except ValueError:
            warnings.append(f"Row {row_num}: invalid quantity, defaulted to 1.")
            quantity = 1

        items.append(
            InventoryItemIn(
                card_name=name,
                set_code=(row.get(header_index.get("set_code", "")) or "").strip() or None,
                collector_number=(row.get(header_index.get("collector_number", "")) or "").strip() or None,
                quantity=quantity,
                foil=_parse_foil(row.get(header_index.get("foil", ""))),
                condition=(row.get(header_index.get("condition", "")) or "NM").strip() or "NM",
                language=(row.get(header_index.get("language", "")) or "English").strip() or "English",
                notes=(row.get(header_index.get("notes", "")) or "").strip() or None,
            )
        )
    return items, warnings


def export_csv(items: list[InventoryItemIn]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Name", "Set Code", "Collector Number", "Quantity", "Foil", "Condition", "Language", "Notes"])
    for it in items:
        writer.writerow(
            [
                it.card_name,
                it.set_code or "",
                it.collector_number or "",
                it.quantity,
                "true" if it.foil else "false",
                it.condition or "",
                it.language,
                it.notes or "",
            ]
        )
    return buf.getvalue()
