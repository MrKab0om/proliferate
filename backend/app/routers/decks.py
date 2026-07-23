from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import pricing
from ..db import get_db
from ..importers.decklist import export_decklist, merge_duplicates, parse_decklist
from ..models import Card, Deck, DeckCard, InventoryItem
from ..schemas import (
    DeckCardIn,
    DeckCardOut,
    DeckImportRequest,
    DeckIn,
    DeckOut,
    DeckPricingCard,
    DeckPricingResponse,
)

router = APIRouter(prefix="/api/decks", tags=["decks"])


def _allocation_conflicts(
    db: Session, merged_cards: list[DeckCardIn], exclude_deck_id: int | None
) -> list[dict]:
    """Inventory allocation check: a physical copy can only be checked out by
    one deck at a time. For each *owned* card (inventory qty > 0), the total
    quantity allocated across all decks must not exceed the owned quantity.
    Cards with zero owned copies are unrestricted (theorycraft/wishlist).

    ``exclude_deck_id`` is the deck being written; its current allocation is
    excluded from "used elsewhere" so re-saving a deck doesn't conflict with
    itself. Returns a list of conflict dicts (empty if the write is allowed).
    """
    requested: dict[str, int] = {}
    for c in merged_cards:
        requested[c.card_name] = requested.get(c.card_name, 0) + c.quantity
    names = list(requested)
    if not names:
        return []

    owned: dict[str, int] = {}
    for name, qty in (
        db.query(InventoryItem.card_name, func.sum(InventoryItem.quantity))
        .filter(InventoryItem.card_name.in_(names))
        .group_by(InventoryItem.card_name)
        .all()
    ):
        owned[name] = int(qty or 0)

    other = db.query(DeckCard.card_name, func.sum(DeckCard.quantity)).filter(
        DeckCard.card_name.in_(names)
    )
    if exclude_deck_id is not None:
        other = other.filter(DeckCard.deck_id != exclude_deck_id)
    allocated_other: dict[str, int] = {
        name: int(qty or 0) for name, qty in other.group_by(DeckCard.card_name).all()
    }

    conflicts: list[dict] = []
    for name, req in requested.items():
        own = owned.get(name, 0)
        if own <= 0:
            continue  # unrestricted: don't require ownership to add a card
        used = allocated_other.get(name, 0)
        available = own - used
        if req > available:
            rows = (
                db.query(Deck.name, func.sum(DeckCard.quantity))
                .join(DeckCard, DeckCard.deck_id == Deck.id)
                .filter(DeckCard.card_name == name)
            )
            if exclude_deck_id is not None:
                rows = rows.filter(DeckCard.deck_id != exclude_deck_id)
            decks = [
                {"deck": dn, "quantity": int(q or 0)}
                for dn, q in rows.group_by(Deck.name).all()
            ]
            conflicts.append(
                {
                    "card_name": name,
                    "requested": req,
                    "owned": own,
                    "used_elsewhere": used,
                    "decks": decks,
                }
            )
    return conflicts


def _allocation_error(conflicts: list[dict]) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "message": "Not enough owned copies — some cards are already "
            "allocated to other decks.",
            "conflicts": conflicts,
        },
    )


def _add_cards_to_inventory(db: Session, merged_cards: list[DeckCardIn]) -> None:
    """Import-flow only: fold a deck's cards (all boards) into inventory,
    matching on card_name alone. Increments the first existing row for that
    name, otherwise creates a plain NM/English row."""
    totals: dict[str, int] = {}
    for c in merged_cards:
        totals[c.card_name] = totals.get(c.card_name, 0) + c.quantity
    for name, qty in totals.items():
        if qty <= 0:
            continue
        row = (
            db.query(InventoryItem)
            .filter(InventoryItem.card_name == name)
            .order_by(InventoryItem.id)
            .first()
        )
        if row:
            row.quantity += qty
        else:
            db.add(
                InventoryItem(
                    card_name=name, quantity=qty, condition="NM", language="English"
                )
            )


def _deck_out(deck: Deck, db: Session) -> DeckOut:
    """Serialize a deck, joining each card against the Card table so the
    response carries type info for the frontend's type-grouped layout."""
    names = [c.card_name for c in deck.cards]
    type_lines: dict[str, tuple[str | None, list]] = {}
    if names:
        for card in db.query(Card.name, Card.type_line, Card.types).filter(Card.name.in_(names)).all():
            type_lines[card.name] = (card.type_line, card.types or [])
    cards = []
    for c in deck.cards:
        tl, types = type_lines.get(c.card_name, (None, []))
        cards.append(
            DeckCardOut(
                id=c.id, card_name=c.card_name, quantity=c.quantity, board=c.board,
                type_line=tl, types=types,
            )
        )
    return DeckOut(
        id=deck.id, name=deck.name, format=deck.format,
        commander_names=deck.commander_names, description=deck.description,
        created_at=deck.created_at, updated_at=deck.updated_at, cards=cards,
    )


@router.get("", response_model=list[DeckOut])
def list_decks(db: Session = Depends(get_db)):
    rows = db.query(Deck).order_by(Deck.updated_at.desc()).all()
    return [_deck_out(r, db) for r in rows]


@router.get("/{deck_id}", response_model=DeckOut)
def get_deck(deck_id: int, db: Session = Depends(get_db)):
    deck = db.get(Deck, deck_id)
    if not deck:
        raise HTTPException(404, "Deck not found")
    return _deck_out(deck, db)


@router.post("", response_model=DeckOut)
def create_deck(deck: DeckIn, db: Session = Depends(get_db)):
    row = Deck(**deck.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return _deck_out(row, db)


@router.put("/{deck_id}", response_model=DeckOut)
def update_deck(deck_id: int, deck: DeckIn, db: Session = Depends(get_db)):
    row = db.get(Deck, deck_id)
    if not row:
        raise HTTPException(404, "Deck not found")
    for k, v in deck.model_dump().items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return _deck_out(row, db)


@router.delete("/{deck_id}")
def delete_deck(deck_id: int, db: Session = Depends(get_db)):
    row = db.get(Deck, deck_id)
    if not row:
        raise HTTPException(404, "Deck not found")
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.put("/{deck_id}/cards", response_model=DeckOut)
def set_deck_cards(deck_id: int, cards: list[DeckCardIn], db: Session = Depends(get_db)):
    """Replaces the deck's full card list (used by the deck editor and by
    the AI-suggest 'apply' action)."""
    deck = db.get(Deck, deck_id)
    if not deck:
        raise HTTPException(404, "Deck not found")
    merged = merge_duplicates(cards)
    conflicts = _allocation_conflicts(db, merged, exclude_deck_id=deck_id)
    if conflicts:
        raise _allocation_error(conflicts)
    db.query(DeckCard).filter(DeckCard.deck_id == deck_id).delete()
    for c in merged:
        db.add(DeckCard(deck_id=deck_id, card_name=c.card_name, quantity=c.quantity, board=c.board))
    db.commit()
    db.refresh(deck)
    return _deck_out(deck, db)


@router.post("/import", response_model=DeckOut)
def import_deck(req: DeckImportRequest, db: Session = Depends(get_db)):
    cards = parse_decklist(req.text, req.format_hint)
    if not cards:
        raise HTTPException(400, "Could not parse any cards from the supplied decklist text.")
    name = req.deck_name or "Imported Deck"
    merged = merge_duplicates(cards)
    deck = Deck(name=name, format=req.deck_format)
    db.add(deck)
    db.flush()
    for c in merged:
        db.add(DeckCard(deck_id=deck.id, card_name=c.card_name, quantity=c.quantity, board=c.board))
    # If requested, fold these cards into inventory first so the new copies
    # count toward ownership when the allocation check runs below.
    if req.add_to_inventory:
        _add_cards_to_inventory(db, merged)
    db.flush()
    conflicts = _allocation_conflicts(db, merged, exclude_deck_id=deck.id)
    if conflicts:
        db.rollback()
        raise _allocation_error(conflicts)
    db.commit()
    db.refresh(deck)
    return _deck_out(deck, db)


class MissingCardsResponse(BaseModel):
    missing: list[dict]


@router.get("/{deck_id}/missing-from-inventory", response_model=MissingCardsResponse)
def missing_from_inventory(deck_id: int, db: Session = Depends(get_db)):
    """Shows which deck cards you don't own enough copies of yet."""
    deck = db.get(Deck, deck_id)
    if not deck:
        raise HTTPException(404, "Deck not found")
    owned: dict[str, int] = {}
    for item in db.query(InventoryItem).all():
        owned[item.card_name] = owned.get(item.card_name, 0) + item.quantity

    missing = []
    for c in deck.cards:
        if c.board == "side":
            continue
        have = owned.get(c.card_name, 0)
        if have < c.quantity:
            missing.append({"card_name": c.card_name, "needed": c.quantity, "owned": have})
    return MissingCardsResponse(missing=missing)


@router.get("/{deck_id}/pricing", response_model=DeckPricingResponse)
def deck_pricing(deck_id: int, db: Session = Depends(get_db)):
    """Per-card unit price + line value for the deck, plus total deck value and
    the real cost to complete it (needed copies not covered by free inventory,
    reusing the availability/allocation logic; this deck's own copies count as
    available). Unknown-priced cards are excluded from totals and counted."""
    deck = db.get(Deck, deck_id)
    if not deck:
        raise HTTPException(404, "Deck not found")

    # Needed per name across main/commander boards (what the deck actually runs).
    needed: dict[str, int] = {}
    for c in deck.cards:
        if c.board in ("main", "commander"):
            needed[c.card_name] = needed.get(c.card_name, 0) + c.quantity

    prices = pricing.price_map(db, list(needed))
    total_value = 0.0
    cards_out: list[DeckPricingCard] = []
    for c in deck.cards:
        unit = prices.get(c.card_name)
        line = round(unit * c.quantity, 2) if unit is not None else None
        if unit is not None and c.board in ("main", "commander"):
            total_value += unit * c.quantity
        cards_out.append(
            DeckPricingCard(
                card_name=c.card_name, quantity=c.quantity,
                unit_price=unit, line_value=line,
            )
        )

    ctc = pricing.cost_to_complete(db, needed, exclude_deck_id=deck_id)
    return DeckPricingResponse(
        cards=cards_out,
        total_value=round(total_value, 2),
        cost_to_complete=ctc["cost_to_complete"],
        unknown_priced=ctc["unknown_priced"],
    )


@router.get("/{deck_id}/export", response_class=PlainTextResponse)
def export_deck(deck_id: int, format: str = "plaintext", db: Session = Depends(get_db)):
    deck = db.get(Deck, deck_id)
    if not deck:
        raise HTTPException(404, "Deck not found")
    cards = [DeckCardIn(card_name=c.card_name, quantity=c.quantity, board=c.board) for c in deck.cards]
    return export_decklist(cards, format)
