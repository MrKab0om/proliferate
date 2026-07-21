"""
Deck-building logic. The local Ollama model is used as a *reasoning tool*
over a candidate pool that this module builds and validates -- the model
never invents card legality/identity from memory. Concretely:

  1. Python queries the MTGJSON-derived card database + your inventory to
     build a bounded, legal, color-identity-correct candidate pool.
  2. The pool (compact, token-cheap) is handed to the model with a strict
     JSON output schema.
  3. The model's chosen cards are validated against the pool again on the
     way back (unknown names dropped, singleton/4-copy rules enforced).

This keeps the LLM's job to "which of these legal candidates make the best
deck for this strategy" rather than "recall Magic card legality from
memory", which local 12B-class models are not reliable at.
"""
from __future__ import annotations

import json
import logging
from collections import Counter

from sqlalchemy.orm import Session

from . import ollama_client
from .models import AiLog, Card, Deck, DeckCard, InventoryItem
from .schemas import AiAnalyzeResponse, AiDeckCard, AiSuggestRequest, AiSuggestResponse, DeckCardIn

logger = logging.getLogger("mtg_manager.deck_ai")

# format_key -> (deck size incl. commander/companion, singleton?, sideboard size, uses color identity?)
FORMAT_RULES: dict[str, dict] = {
    "commander": {"size": 100, "singleton": True, "sideboard": 0, "identity": True},
    "oathbreaker": {"size": 60, "singleton": True, "sideboard": 0, "identity": True},
    "brawl": {"size": 60, "singleton": True, "sideboard": 0, "identity": True},
    "standard": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "pioneer": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "modern": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "legacy": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "vintage": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "pauper": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
}

BASIC_LAND_NAMES = {"Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"}


def _is_legal(card: Card, format_key: str) -> bool:
    return (card.legalities or {}).get(format_key) == "Legal"


def _color_identity_subset(card_identity: list[str], allowed: set[str]) -> bool:
    return set(card_identity or []).issubset(allowed)


def owned_quantities(db: Session) -> dict[str, int]:
    totals: dict[str, int] = {}
    for item in db.query(InventoryItem).all():
        totals[item.card_name] = totals.get(item.card_name, 0) + item.quantity
    return totals


def resolve_color_identity(db: Session, commander_names: list[str]) -> set[str]:
    allowed: set[str] = set()
    for name in commander_names:
        card = db.get(Card, name)
        if card:
            allowed.update(card.color_identity or [])
    return allowed


def build_candidate_pool(
    db: Session,
    format_key: str,
    color_identity: set[str] | None = None,
    owned_only: bool = False,
    popularity_limit: int = 2000,
) -> list[dict]:
    """Returns a de-duplicated list of candidate card dicts, owned cards
    always included, plus up to `popularity_limit` additional popular
    legal cards (by EDHREC rank) filtered to the allowed color identity."""
    owned = owned_quantities(db)
    pool: dict[str, dict] = {}

    def add(card: Card, owned_qty: int) -> None:
        pool[card.name] = {
            "name": card.name,
            "mana_value": card.mana_value,
            "type_line": card.type_line,
            "colors": card.colors or [],
            "color_identity": card.color_identity or [],
            "keywords": card.keywords or [],
            "text": (card.text or "")[:220],
            "owned_qty": owned_qty,
            "has_alt_limit": card.has_alternative_deck_limit,
            "is_basic_land": card.name in BASIC_LAND_NAMES,
        }

    # Always-included owned cards (bounded by inventory size).
    if owned:
        for card in db.query(Card).filter(Card.name.in_(list(owned.keys()))).all():
            if not _is_legal(card, format_key):
                continue
            if color_identity is not None and not _color_identity_subset(card.color_identity, color_identity):
                continue
            add(card, owned.get(card.name, 0))

    if owned_only:
        return list(pool.values())

    # Popular legal cards to round out the pool, ordered by EDHREC rank.
    query = (
        db.query(Card)
        .filter(Card.legalities[format_key].as_string() == "Legal")
        .order_by(Card.edhrec_rank.is_(None), Card.edhrec_rank.asc())
        .limit(popularity_limit)
    )
    for card in query.all():
        if card.name in pool:
            continue
        if color_identity is not None and not _color_identity_subset(card.color_identity, color_identity):
            continue
        add(card, owned.get(card.name, 0))

    return list(pool.values())


def format_pool_for_prompt(pool: list[dict]) -> str:
    lines = ["Name | ManaValue | Type | Colors | Keywords | OwnedQty"]
    for c in pool:
        lines.append(
            f"{c['name']} | {c['mana_value']} | {c['type_line']} | "
            f"{','.join(c['colors'])} | {','.join(c['keywords'][:4])} | {c['owned_qty']}"
        )
    return "\n".join(lines)


def build_suggest_prompt(
    format_key: str,
    theme: str | None,
    commander_names: list[str],
    deck_size: int,
    pool: list[dict],
) -> tuple[str, str]:
    system = (
        "You are an expert Magic: The Gathering deckbuilder helping optimize a real deck. "
        "You may ONLY choose cards from the candidate list you are given -- never invent "
        "card names. Respond with ONLY valid JSON matching this schema, no prose outside "
        'the JSON: {"cards": [{"name": string, "quantity": integer, "board": '
        '"commander"|"main"}], "notes": string}. "notes" should briefly explain the '
        "game plan and curve in 2-4 sentences."
    )
    lines = [
        f"Format: {format_key}",
        f"Target total deck size (including commander(s) if any): {deck_size}",
    ]
    if commander_names:
        lines.append(f"Commander(s): {', '.join(commander_names)} (put these on board=\"commander\")")
    if theme:
        lines.append(f"Requested theme/strategy: {theme}")
    lines.append(
        "Prefer cards with OwnedQty > 0 when they fit the strategy well, to minimize the "
        "cards the player needs to acquire, but include strong unowned cards when they "
        "clearly improve the deck. Respect singleton/copy limits implicitly (owned "
        "quantity is not a copy limit)."
    )
    lines.append("\nCandidate pool:\n" + format_pool_for_prompt(pool))
    return system, "\n".join(lines)


def _extract_json(raw_text: str) -> dict:
    text = raw_text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in model response")
    return json.loads(text[start : end + 1])


def suggest_deck(db: Session, req: AiSuggestRequest) -> AiSuggestResponse:
    format_key = req.format.lower()
    if format_key not in FORMAT_RULES:
        raise ValueError(f"Unknown/unsupported format '{req.format}'. Supported: {list(FORMAT_RULES)}")
    rules = FORMAT_RULES[format_key]

    color_identity: set[str] | None = None
    if rules["identity"]:
        if req.commander_names:
            color_identity = resolve_color_identity(db, req.commander_names)
        elif req.colors is not None:
            color_identity = set(req.colors)

    deck_size = req.deck_size or rules["size"]
    pool = build_candidate_pool(
        db, format_key, color_identity=color_identity, owned_only=req.owned_only
    )
    pool_names = {c["name"] for c in pool}

    system, user = build_suggest_prompt(format_key, req.theme, req.commander_names, deck_size, pool)

    warnings: list[str] = []
    raw = ollama_client.chat(system, user, json_mode=True)

    try:
        parsed = _extract_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        warnings.append(f"Could not parse model output as JSON: {exc}")
        parsed = {"cards": [], "notes": raw[:500]}

    result_cards: list[DeckCardIn] = []
    seen_names: set[str] = set()
    total_qty = 0

    for entry in parsed.get("cards", []):
        name = str(entry.get("name", "")).strip()
        qty = int(entry.get("quantity", 1) or 1)
        board = entry.get("board", "main")

        if name in seen_names:
            continue
        if name not in pool_names and name not in req.commander_names:
            warnings.append(f"Dropped '{name}': not in the legal candidate pool.")
            continue

        card_info = next((c for c in pool if c["name"] == name), None)
        is_basic = name in BASIC_LAND_NAMES
        has_alt_limit = card_info["has_alt_limit"] if card_info else False

        if rules["singleton"] and not is_basic and not has_alt_limit:
            if qty > 1:
                warnings.append(f"Clamped '{name}' to 1 copy (singleton format).")
            qty = 1
        elif not rules["singleton"] and not is_basic and not has_alt_limit:
            if qty > 4:
                warnings.append(f"Clamped '{name}' to 4 copies (standard copy limit).")
            qty = min(qty, 4)

        seen_names.add(name)
        total_qty += qty
        result_cards.append(DeckCardIn(card_name=name, quantity=qty, board=board))

    if req.commander_names and not any(c.card_name in req.commander_names for c in result_cards):
        for cname in req.commander_names:
            result_cards.insert(0, DeckCardIn(card_name=cname, quantity=1, board="commander"))
            total_qty += 1

    if total_qty != deck_size:
        warnings.append(
            f"Model returned {total_qty} cards; target was {deck_size}. "
            "Review and adjust the list before saving."
        )

    db.add(
        AiLog(
            deck_id=req.deck_id,
            kind="suggest",
            request_summary=json.dumps(req.model_dump()),
            response_text=raw,
            warnings=warnings,
        )
    )
    db.commit()

    # Enrich each suggested card with type info (joined from the Card table)
    # so the frontend compare view can render the type-grouped layout without
    # extra round-trips.
    names = [c.card_name for c in result_cards]
    type_info: dict[str, tuple[str | None, list]] = {}
    if names:
        for card in db.query(Card.name, Card.type_line, Card.types).filter(Card.name.in_(names)).all():
            type_info[card.name] = (card.type_line, card.types or [])
    enriched = []
    for c in result_cards:
        tl, types = type_info.get(c.card_name, (None, []))
        enriched.append(
            AiDeckCard(
                card_name=c.card_name, quantity=c.quantity, board=c.board,
                type_line=tl, types=types,
            )
        )

    return AiSuggestResponse(deck=enriched, warnings=warnings, raw_ai_text=parsed.get("notes", ""))


def compute_curve(db: Session, cards: list[dict]) -> dict:
    """cards: [{"card_name": str, "quantity": int, "board": str}, ...]"""
    buckets: Counter = Counter()
    type_counts: Counter = Counter()
    for c in cards:
        if c["board"] not in ("main", "commander"):
            continue
        card = db.get(Card, c["card_name"])
        if not card:
            continue
        mv = card.mana_value if card.mana_value is not None else 0
        bucket = "7+" if mv >= 7 else str(int(mv))
        buckets[bucket] += c["quantity"]
        for t in card.types or []:
            type_counts[t] += c["quantity"]
    return {"mana_curve": dict(buckets), "type_counts": dict(type_counts)}


def analyze_deck(db: Session, deck_id: int) -> AiAnalyzeResponse:
    deck = db.get(Deck, deck_id)
    if not deck:
        raise ValueError(f"Deck {deck_id} not found")

    card_dicts = [{"card_name": c.card_name, "quantity": c.quantity, "board": c.board} for c in deck.cards]
    curve = compute_curve(db, card_dicts)

    lines = [f"{c.quantity}x {c.card_name} ({c.board})" for c in deck.cards]
    system = (
        "You are an expert Magic: The Gathering deckbuilder. Critique the given deck: "
        "mana curve, color balance, synergy gaps, weak/replaceable cards, and 3-5 concrete "
        "improvement suggestions. Be specific and concise (plain text, no JSON)."
    )
    user = (
        f"Format: {deck.format}\n"
        f"Deck name: {deck.name}\n"
        f"Mana curve (mana value -> count): {curve['mana_curve']}\n"
        f"Type breakdown: {curve['type_counts']}\n\n"
        "Decklist:\n" + "\n".join(lines)
    )

    warnings: list[str] = []
    try:
        analysis = ollama_client.chat(system, user, json_mode=False, temperature=0.5)
    except ollama_client.OllamaError as exc:
        warnings.append(str(exc))
        analysis = "AI analysis unavailable: " + str(exc)

    db.add(AiLog(deck_id=deck_id, kind="analyze", response_text=analysis, warnings=warnings))
    db.commit()

    return AiAnalyzeResponse(analysis=analysis, curve=curve, warnings=warnings)
