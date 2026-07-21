"""
Plain-text / Arena-style decklist import & export.

Handles the format used by MTG Arena, and understood by Moxfield,
Archidekt, TappedOut, Cockatrice ("SB:" prefix), etc:

    Commander
    1 Atraxa, Praetors' Voice

    Deck
    1 Sol Ring
    4 Lightning Bolt (STA) 42
    ...

    Sideboard
    2 Negate

Section headers ("Commander", "Deck"/"Mainboard", "Sideboard", "Companion")
are optional and case-insensitive; a bare list with no headers is treated
as the mainboard. Lines may optionally end with a set code in parens and a
collector number (both ignored on import beyond being stripped, since this
app matches cards by name against the MTGJSON database).
"""
import re

from ..schemas import DeckCardIn

_LINE_RE = re.compile(
    r"^\s*(?:SB:\s*)?(\d+)x?\s+(.+?)(?:\s+\(([A-Za-z0-9]{2,6})\)\s*([A-Za-z0-9\-★]+)?)?\s*$"
)

_HEADER_MAP = {
    "commander": "commander",
    "commanders": "commander",
    "companion": "commander",  # tracked alongside commander-ish extras; treated as main on export
    "deck": "main",
    "mainboard": "main",
    "maindeck": "main",
    "main": "main",
    "sideboard": "side",
    "sb": "side",
    "maybeboard": "maybe",
    "maybe": "maybe",
}


def parse(text: str) -> list[DeckCardIn]:
    board = "main"
    results: list[DeckCardIn] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        header_key = line.rstrip(":").lower()
        if header_key in _HEADER_MAP:
            board = _HEADER_MAP[header_key]
            continue
        is_sideboard_line = line.upper().startswith("SB:")
        m = _LINE_RE.match(line)
        if not m:
            continue
        qty, name, _set_code, _collector = m.groups()
        results.append(
            DeckCardIn(
                card_name=name.strip(),
                quantity=int(qty),
                board="side" if is_sideboard_line else board,
            )
        )
    return results


def export_plaintext(cards: list[DeckCardIn]) -> str:
    """Simple text export (no set codes), grouped by board section."""
    sections = {"commander": [], "main": [], "side": [], "maybe": []}
    for c in cards:
        sections.setdefault(c.board, []).append(c)

    out: list[str] = []
    if sections["commander"]:
        out.append("Commander")
        out += [f"{c.quantity} {c.card_name}" for c in sections["commander"]]
        out.append("")
    out.append("Deck")
    out += [f"{c.quantity} {c.card_name}" for c in sections["main"]]
    if sections["side"]:
        out.append("")
        out.append("Sideboard")
        out += [f"{c.quantity} {c.card_name}" for c in sections["side"]]
    if sections["maybe"]:
        out.append("")
        out.append("Maybeboard")
        out += [f"{c.quantity} {c.card_name}" for c in sections["maybe"]]
    return "\n".join(out) + "\n"


def export_arena(cards: list[DeckCardIn], printings: dict[str, tuple[str, str]] | None = None) -> str:
    """Arena-style export. `printings` optionally maps card_name -> (set_code,
    collector_number) to include on each line, matching Arena's exact style."""
    printings = printings or {}

    def fmt(c: DeckCardIn) -> str:
        info = printings.get(c.card_name)
        if info and info[0] and info[1]:
            return f"{c.quantity} {c.card_name} ({info[0].upper()}) {info[1]}"
        return f"{c.quantity} {c.card_name}"

    sections = {"commander": [], "main": [], "side": [], "maybe": []}
    for c in cards:
        sections.setdefault(c.board, []).append(c)

    out: list[str] = []
    if sections["commander"]:
        out.append("Commander")
        out += [fmt(c) for c in sections["commander"]]
        out.append("")
    out.append("Deck")
    out += [fmt(c) for c in sections["main"]]
    if sections["side"]:
        out.append("")
        out.append("Sideboard")
        out += [fmt(c) for c in sections["side"]]
    return "\n".join(out) + "\n"
