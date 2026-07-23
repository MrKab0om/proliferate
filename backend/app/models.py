"""
SQLAlchemy ORM models.

Card / Set / Keyword / CardType / SyncMeta mirror data pulled from MTGJSON
(https://mtgjson.com) on startup. Inventory / Deck / DeckCard / AiLog are
this app's own data, created and edited locally.
"""
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# MTGJSON-derived reference data
# ---------------------------------------------------------------------------
class Card(Base):
    """One row per unique card name (MTGJSON 'Atomic' card)."""

    __tablename__ = "cards"

    name: Mapped[str] = mapped_column(String(255), primary_key=True)
    ascii_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    face_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    mana_cost: Mapped[str | None] = mapped_column(String(100), nullable=True)
    mana_value: Mapped[float | None] = mapped_column(Float, nullable=True)

    colors: Mapped[list] = mapped_column(JSON, default=list)
    color_identity: Mapped[list] = mapped_column(JSON, default=list)

    type_line: Mapped[str | None] = mapped_column(String(255), nullable=True)
    types: Mapped[list] = mapped_column(JSON, default=list)
    subtypes: Mapped[list] = mapped_column(JSON, default=list)
    supertypes: Mapped[list] = mapped_column(JSON, default=list)

    keywords: Mapped[list] = mapped_column(JSON, default=list)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)

    power: Mapped[str | None] = mapped_column(String(10), nullable=True)
    toughness: Mapped[str | None] = mapped_column(String(10), nullable=True)
    loyalty: Mapped[str | None] = mapped_column(String(10), nullable=True)
    defense: Mapped[str | None] = mapped_column(String(10), nullable=True)

    layout: Mapped[str | None] = mapped_column(String(50), nullable=True)
    side: Mapped[str | None] = mapped_column(String(5), nullable=True)

    printings: Mapped[list] = mapped_column(JSON, default=list)
    legalities: Mapped[dict] = mapped_column(JSON, default=dict)
    leadership_skills: Mapped[dict] = mapped_column(JSON, default=dict)

    is_reserved: Mapped[bool] = mapped_column(Boolean, default=False)
    is_game_changer: Mapped[bool] = mapped_column(Boolean, default=False)
    has_alternative_deck_limit: Mapped[bool] = mapped_column(Boolean, default=False)

    edhrec_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    edhrec_saltiness: Mapped[float | None] = mapped_column(Float, nullable=True)

    scryfall_oracle_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rulings: Mapped[list] = mapped_column(JSON, default=list)

    # USD pricing, fetched lazily from Scryfall (same per-card lookup used for
    # images) and cached here. ``price_usd`` is the regular USD price;
    # ``price_usd_foil`` is used as a fallback for foil-only cards and shown on
    # the detail page. ``price_updated_at`` drives the 24h lazy-refresh.
    price_usd: Mapped[str | None] = mapped_column(String(20), nullable=True)
    price_usd_foil: Mapped[str | None] = mapped_column(String(20), nullable=True)
    price_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_cards_mana_value", "mana_value"),
    )


class SetInfo(Base):
    __tablename__ = "sets"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    release_date: Mapped[str | None] = mapped_column(String(20), nullable=True)
    type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    block: Mapped[str | None] = mapped_column(String(100), nullable=True)
    base_set_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_set_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    keyrune_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    parent_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    languages: Mapped[list] = mapped_column(JSON, default=list)


class Keyword(Base):
    __tablename__ = "keywords"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(30))  # abilityWord | keywordAbility | keywordAction

    __table_args__ = (UniqueConstraint("name", "category", name="uq_keyword_name_category"),)


class CardTypeRef(Base):
    """Reference data from MTGJSON's CardTypes.json (for UI dropdowns/validation)."""

    __tablename__ = "card_type_refs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(String(30))  # artifact, creature, land, ...
    subtypes: Mapped[list] = mapped_column(JSON, default=list)
    supertypes: Mapped[list] = mapped_column(JSON, default=list)

    __table_args__ = (UniqueConstraint("category", name="uq_card_type_category"),)


class SyncMeta(Base):
    """Tracks the last MTGJSON version/date we ingested, and last sync time."""

    __tablename__ = "sync_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mtgjson_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    mtgjson_date: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cards_loaded: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str | None] = mapped_column(String(20), nullable=True)  # idle | syncing | error
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


# ---------------------------------------------------------------------------
# User-owned data
# ---------------------------------------------------------------------------
class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    card_name: Mapped[str] = mapped_column(String(255), index=True)
    set_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    collector_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    foil: Mapped[bool] = mapped_column(Boolean, default=False)
    condition: Mapped[str | None] = mapped_column(String(10), nullable=True)  # NM/LP/MP/HP/DMG
    language: Mapped[str] = mapped_column(String(30), default="English")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_inventory_card_set", "card_name", "set_code"),
    )


class Deck(Base):
    __tablename__ = "decks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255))
    format: Mapped[str] = mapped_column(String(30), default="commander")
    commander_names: Mapped[list] = mapped_column(JSON, default=list)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    cards: Mapped[list["DeckCard"]] = relationship(
        "DeckCard", back_populates="deck", cascade="all, delete-orphan"
    )


class DeckCard(Base):
    __tablename__ = "deck_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    deck_id: Mapped[int] = mapped_column(ForeignKey("decks.id"), index=True)
    card_name: Mapped[str] = mapped_column(String(255), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    board: Mapped[str] = mapped_column(String(15), default="main")  # main | side | commander | maybe

    deck: Mapped["Deck"] = relationship("Deck", back_populates="cards")

    __table_args__ = (
        UniqueConstraint("deck_id", "card_name", "board", name="uq_deck_card_board"),
    )


class AiLog(Base):
    """History of AI deck-building requests/responses, for reference/debugging."""

    __tablename__ = "ai_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    deck_id: Mapped[int | None] = mapped_column(
        ForeignKey("decks.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(20))  # suggest | analyze
    request_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
