"""
USD card pricing, backed by Scryfall's per-card lookup.

Scryfall's "named card" response (already used by image_cache for art) carries
a ``prices`` object with ``usd`` / ``usd_foil`` / ``usd_etched`` / ``eur`` /
``tix``. We capture ``usd`` (falling back to ``usd_foil`` for foil-only cards)
onto the Card row plus a ``price_updated_at`` timestamp, and lazily refresh any
price older than 24h the same way images are cached — no new external service,
same rate-limit etiquette (throttle + backoff) as image_cache.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from . import image_cache
from .models import Card, DeckCard, InventoryItem

logger = logging.getLogger("mtg_manager.pricing")

PRICE_MAX_AGE = timedelta(hours=24)


def fetch_scryfall_prices(name: str) -> dict | None:
    """Return Scryfall's ``prices`` dict for a card, or None on any failure.

    Reuses image_cache's throttle/backoff/headers so pricing respects the exact
    same Scryfall rate-limit etiquette as image caching. Never raises."""
    try:
        with httpx.Client(
            headers=image_cache._HEADERS, timeout=30.0, follow_redirects=True
        ) as client:
            resp = image_cache._get_with_backoff(
                client, image_cache.SCRYFALL_NAMED_URL, params={"exact": name}
            )
            if resp.status_code != 200:
                logger.info("Scryfall price lookup for %r returned %s", name, resp.status_code)
                return None
            return resp.json().get("prices") or {}
    except Exception:  # noqa: BLE001 - a price failure must never break the UI
        logger.warning("Failed to fetch price for %r", name, exc_info=True)
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_stale(card: Card) -> bool:
    if card.price_updated_at is None:
        return True
    updated = card.price_updated_at
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    return (_now() - updated) > PRICE_MAX_AGE


def effective_price(card: Card | None) -> float | None:
    """The price used for value math: regular USD, else foil fallback."""
    if card is None:
        return None
    raw = card.price_usd or card.price_usd_foil
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def refresh_card_price(db: Session, card: Card, *, commit: bool = True) -> None:
    """Fetch and store the latest prices for one card. On a fetch failure the
    existing cached values and timestamp are left untouched so a transient
    network error doesn't blank out good data or stop future retries."""
    prices = fetch_scryfall_prices(card.name)
    if prices is None:
        return
    card.price_usd = prices.get("usd")
    card.price_usd_foil = prices.get("usd_foil")
    card.price_updated_at = _now()
    if commit:
        db.commit()


def get_price(db: Session, name: str, *, allow_refresh: bool = True) -> float | None:
    """Return the effective USD price for ``name``, lazily refreshing from
    Scryfall if the cached value is missing or older than 24h."""
    card = db.get(Card, name)
    if card is None:
        return None
    if allow_refresh and is_stale(card):
        refresh_card_price(db, card)
    return effective_price(card)


def price_map(db: Session, names: list[str], *, allow_refresh: bool = True) -> dict[str, float | None]:
    """Effective prices for many cards, lazily refreshing stale ones in one
    pass (single commit) so a table render doesn't commit per row."""
    if not names:
        return {}
    cards = {c.name: c for c in db.query(Card).filter(Card.name.in_(list(set(names)))).all()}
    refreshed = False
    if allow_refresh:
        for card in cards.values():
            if is_stale(card):
                refresh_card_price(db, card, commit=False)
                refreshed = True
    if refreshed:
        db.commit()
    return {name: effective_price(cards.get(name)) for name in names}


def refresh_all_prices(db: Session) -> dict:
    """Force-refresh every card that already has a cached price (used by the
    manual 'Refresh Prices' action). Returns a small summary."""
    cards = db.query(Card).filter(Card.price_updated_at.isnot(None)).all()
    refreshed = 0
    for card in cards:
        prices = fetch_scryfall_prices(card.name)
        if prices is None:
            continue
        card.price_usd = prices.get("usd")
        card.price_usd_foil = prices.get("usd_foil")
        card.price_updated_at = _now()
        refreshed += 1
    db.commit()
    return {"cached": len(cards), "refreshed": refreshed}


def available_from_inventory(
    db: Session, names: list[str], exclude_deck_id: int | None = None
) -> dict[str, int]:
    """Owned copies still free to assign, per card, using the same
    owned-minus-allocated logic as GET /api/inventory/availability. When
    ``exclude_deck_id`` is given, that deck's own allocation is NOT counted as
    'used' (so a deck's own saved copies count toward its cost-to-complete)."""
    if not names:
        return {}
    uniq = list(set(names))
    owned: dict[str, int] = {
        n: int(q or 0)
        for n, q in db.query(InventoryItem.card_name, func.sum(InventoryItem.quantity))
        .filter(InventoryItem.card_name.in_(uniq))
        .group_by(InventoryItem.card_name)
        .all()
    }
    alloc_q = db.query(DeckCard.card_name, func.sum(DeckCard.quantity)).filter(
        DeckCard.card_name.in_(uniq)
    )
    if exclude_deck_id is not None:
        alloc_q = alloc_q.filter(DeckCard.deck_id != exclude_deck_id)
    allocated: dict[str, int] = {
        n: int(q or 0) for n, q in alloc_q.group_by(DeckCard.card_name).all()
    }
    return {n: max(0, owned.get(n, 0) - allocated.get(n, 0)) for n in uniq}


def cost_to_complete(
    db: Session,
    needed: dict[str, int],
    exclude_deck_id: int | None = None,
) -> dict:
    """Given {card_name: needed_qty}, compute the real cost to acquire the
    copies not already covered by free inventory:

        sum over cards of price * max(0, needed - available_from_inventory)

    Cards fully covered by owned inventory contribute $0. Cards with unknown
    price are excluded from the total and counted in ``unknown_priced``."""
    names = list(needed)
    available = available_from_inventory(db, names, exclude_deck_id=exclude_deck_id)
    prices = price_map(db, names)

    total = 0.0
    unknown = 0
    for name, need in needed.items():
        short = max(0, need - available.get(name, 0))
        if short <= 0:
            continue
        price = prices.get(name)
        if price is None:
            unknown += 1
            continue
        total += price * short
    return {"cost_to_complete": round(total, 2), "unknown_priced": unknown}
