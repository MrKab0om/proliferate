"""Top-level dispatcher: auto-detects/import & exports decklists in any of
the supported formats (Arena, MTGO .dek, plain text)."""
from ..schemas import DeckCardIn
from . import mtgo, plaintext


def detect_format(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("<?xml") or stripped.startswith("<Deck"):
        return "mtgo"
    if "Deck\n" in text or text.strip().lower().startswith("deck"):
        return "arena"
    return "plaintext"


def merge_duplicates(cards: list[DeckCardIn]) -> list[DeckCardIn]:
    """Sums quantities for repeated (card_name, board) entries.

    Decklist exports commonly list the same card on multiple lines --
    especially basic lands split across different printings/scryfall ids
    (e.g. "7 Forest" then "3 Forest" later in the same list). Since this
    app matches purely by card name (not by specific printing), those must
    be collapsed into a single row before hitting the database, which
    enforces one row per (deck, card_name, board).
    """
    merged: dict[tuple[str, str], DeckCardIn] = {}
    order: list[tuple[str, str]] = []
    for card in cards:
        key = (card.card_name, card.board)
        if key in merged:
            merged[key].quantity += card.quantity
        else:
            merged[key] = card.model_copy()
            order.append(key)
    return [merged[key] for key in order]


def parse_decklist(text: str, format_hint: str | None = None) -> list[DeckCardIn]:
    fmt = (format_hint or detect_format(text)).lower()
    if fmt == "mtgo":
        cards = mtgo.parse(text)
    else:
        # arena and plaintext share the same tolerant line-based parser
        cards = plaintext.parse(text)
    return merge_duplicates(cards)


def export_decklist(cards: list[DeckCardIn], fmt: str, printings: dict | None = None) -> str:
    fmt = fmt.lower()
    if fmt == "mtgo":
        return mtgo.export_dek(cards)
    if fmt == "arena":
        return plaintext.export_arena(cards, printings)
    return plaintext.export_plaintext(cards)
