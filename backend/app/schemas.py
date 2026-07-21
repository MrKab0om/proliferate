"""Pydantic request/response models for the API."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class CardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    mana_cost: str | None = None
    mana_value: float | None = None
    colors: list[str] = []
    color_identity: list[str] = []
    type_line: str | None = None
    types: list[str] = []
    subtypes: list[str] = []
    supertypes: list[str] = []
    keywords: list[str] = []
    text: str | None = None
    power: str | None = None
    toughness: str | None = None
    loyalty: str | None = None
    printings: list[str] = []
    legalities: dict = {}
    edhrec_rank: int | None = None
    is_game_changer: bool = False
    has_alternative_deck_limit: bool = False


class CardSearchResult(BaseModel):
    total: int
    results: list[CardOut]


class InventoryItemIn(BaseModel):
    card_name: str
    set_code: str | None = None
    collector_number: str | None = None
    quantity: int = 1
    foil: bool = False
    condition: str | None = "NM"
    language: str = "English"
    notes: str | None = None


class InventoryItemOut(InventoryItemIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
    updated_at: datetime


class InventorySummary(BaseModel):
    total_items: int
    total_quantity: int
    unique_cards: int


class InventoryAvailabilityItem(BaseModel):
    """Per-card ownership vs. deck-allocation, so the Inventory tab can show
    how many owned copies are still free to assign to a deck."""
    card_name: str
    owned_qty: int
    allocated_qty: int
    available_qty: int


class DeckCardIn(BaseModel):
    card_name: str
    quantity: int = 1
    board: str = "main"


class DeckCardOut(DeckCardIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    # Card type data joined from the Card table so the frontend can group the
    # deck by type without extra round-trips. Null/empty when the card isn't
    # in the DB yet (e.g. before the first MTGJSON sync completes).
    type_line: str | None = None
    types: list[str] = []


class DeckIn(BaseModel):
    name: str
    format: str = "commander"
    commander_names: list[str] = []
    description: str | None = None


class DeckOut(DeckIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
    updated_at: datetime
    cards: list[DeckCardOut] = []


class DeckImportRequest(BaseModel):
    text: str
    format_hint: str | None = None  # "arena" | "mtgo" | "plaintext" (auto-detected if omitted)
    deck_name: str | None = None
    deck_format: str = "commander"
    add_to_inventory: bool = False


class AiSuggestRequest(BaseModel):
    deck_id: int | None = None
    format: str = "commander"
    commander_names: list[str] = []
    theme: str | None = None
    colors: list[str] | None = None
    owned_only: bool = False
    deck_size: int | None = None  # defaults based on format


class AiDeckCard(DeckCardIn):
    """A suggested card, enriched with type info for the compare view's
    type-grouped layout."""
    type_line: str | None = None
    types: list[str] = []


class AiSuggestResponse(BaseModel):
    deck: list[AiDeckCard]
    warnings: list[str] = []
    raw_ai_text: str


class AiAnalyzeRequest(BaseModel):
    deck_id: int


class AiAnalyzeResponse(BaseModel):
    analysis: str
    curve: dict
    warnings: list[str] = []


class SyncStatus(BaseModel):
    mtgjson_version: str | None = None
    mtgjson_date: str | None = None
    last_synced_at: datetime | None = None
    cards_loaded: int | None = None
    status: str | None = None
    last_error: str | None = None
