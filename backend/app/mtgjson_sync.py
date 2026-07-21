"""
Pulls card/set/keyword/type reference data from https://mtgjson.com and
loads it into the local database.

Files used (see https://mtgjson.com/data-models/ for schemas):
  - Meta.json         -> current MTGJSON build version/date (used to decide
                          whether a re-sync is needed at all)
  - AtomicCards.json  -> one entry per unique card name: rules text, mana
                          cost, types, keywords, legalities, printings, etc.
  - SetList.json      -> metadata for every set (name, release date, type)
  - Keywords.json     -> the canonical list of ability words / keyword
                          abilities / keyword actions
  - CardTypes.json    -> the canonical list of card types + their valid
                          subtypes/supertypes (used for UI dropdowns)

AtomicCards.json is large (100-200MB), so it is streamed and parsed
incrementally with `ijson` rather than loaded fully into memory, and rows
are written to the DB in batches.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx
import ijson
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Card, CardTypeRef, Keyword, SetInfo, SyncMeta

logger = logging.getLogger("mtg_manager.mtgjson_sync")

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "mtgjson_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

BATCH_SIZE = 500


def _download(url: str, dest: Path, client: httpx.Client) -> Path:
    """Stream a URL to disk, overwriting any previous copy."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    with client.stream("GET", url, timeout=120.0) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in resp.iter_bytes(chunk_size=1 << 20):
                f.write(chunk)
    tmp.replace(dest)
    return dest


def fetch_meta(base_url: str, client: httpx.Client | None = None) -> dict:
    owns_client = client is None
    client = client or httpx.Client()
    try:
        resp = client.get(f"{base_url}/Meta.json", timeout=30.0)
        resp.raise_for_status()
        return resp.json().get("meta", {})
    finally:
        if owns_client:
            client.close()


def get_sync_meta(db: Session) -> SyncMeta:
    row = db.query(SyncMeta).first()
    if row is None:
        row = SyncMeta(status="idle")
        db.add(row)
        db.commit()
    return row


def needs_sync(db: Session, force: bool = False) -> tuple[bool, dict]:
    """Decides whether a sync should run, based on remote version + how
    recently we last checked. Returns (should_sync, remote_meta)."""
    settings = get_settings()
    row = get_sync_meta(db)

    if not force and row.last_synced_at is not None:
        min_gap = timedelta(hours=settings.mtgjson_sync_min_interval_hours)
        if datetime.now(timezone.utc) - row.last_synced_at < min_gap:
            return False, {}

    try:
        remote = fetch_meta(settings.mtgjson_base_url)
    except httpx.HTTPError as exc:
        logger.warning("Could not reach MTGJSON to check version: %s", exc)
        return False, {}

    if force or row.mtgjson_version != remote.get("version") or row.cards_loaded in (None, 0):
        return True, remote
    return False, remote


# ---------------------------------------------------------------------------
# Field mapping helpers (pure functions -- unit-testable without a DB)
# ---------------------------------------------------------------------------
def pick_canonical_entry(entries: list[dict]) -> dict:
    """AtomicCards maps a name to a list of near-duplicate entries (usually
    just one, but errata/legality changes over time can produce more than
    one). We use the last entry as the canonical representative, since
    MTGJSON orders these chronologically, but union list-valued fields
    across all entries so we don't lose printings/keywords."""
    canonical = dict(entries[-1])
    union_printings: set[str] = set()
    union_keywords: set[str] = set()
    for e in entries:
        union_printings.update(e.get("printings") or [])
        union_keywords.update(e.get("keywords") or [])
    canonical["printings"] = sorted(union_printings)
    canonical["keywords"] = sorted(union_keywords)
    return canonical


def atomic_entry_to_card_kwargs(name: str, entries: list[dict]) -> dict[str, Any]:
    e = pick_canonical_entry(entries)
    identifiers = e.get("identifiers") or {}
    return dict(
        name=name,
        ascii_name=e.get("asciiName"),
        face_name=e.get("faceName"),
        mana_cost=e.get("manaCost"),
        mana_value=e.get("manaValue", e.get("convertedManaCost")),
        colors=e.get("colors") or [],
        color_identity=e.get("colorIdentity") or [],
        type_line=e.get("type"),
        types=e.get("types") or [],
        subtypes=e.get("subtypes") or [],
        supertypes=e.get("supertypes") or [],
        keywords=e.get("keywords") or [],
        text=e.get("text"),
        power=e.get("power"),
        toughness=e.get("toughness"),
        loyalty=e.get("loyalty"),
        defense=e.get("defense"),
        layout=e.get("layout"),
        side=e.get("side"),
        printings=e.get("printings") or [],
        legalities=e.get("legalities") or {},
        leadership_skills=e.get("leadershipSkills") or {},
        is_reserved=bool(e.get("isReserved", False)),
        is_game_changer=bool(e.get("isGameChanger", False)),
        has_alternative_deck_limit=bool(e.get("hasAlternativeDeckLimit", False)),
        edhrec_rank=e.get("edhrecRank"),
        edhrec_saltiness=e.get("edhrecSaltiness"),
        scryfall_oracle_id=identifiers.get("scryfallOracleId"),
        rulings=e.get("rulings") or [],
    )


def set_entry_to_kwargs(e: dict) -> dict[str, Any]:
    return dict(
        code=e.get("code"),
        name=e.get("name"),
        release_date=e.get("releaseDate"),
        type=e.get("type"),
        block=e.get("block"),
        base_set_size=e.get("baseSetSize"),
        total_set_size=e.get("totalSetSize"),
        keyrune_code=e.get("keyruneCode"),
        parent_code=e.get("parentCode"),
        languages=e.get("languages") or [],
    )


def iter_atomic_cards(path: Path) -> Iterator[tuple[str, list[dict]]]:
    with open(path, "rb") as f:
        yield from ijson.kvitems(f, "data")


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------
def sync_cards(db: Session, path: Path) -> int:
    count = 0
    for name, entries in iter_atomic_cards(path):
        if not entries:
            continue
        kwargs = atomic_entry_to_card_kwargs(name, entries)
        db.merge(Card(**kwargs))
        count += 1
        if count % BATCH_SIZE == 0:
            db.commit()
            logger.info("Synced %s cards...", count)
    db.commit()
    return count


def sync_sets(db: Session, path: Path) -> int:
    import json

    with open(path, "rb") as f:
        payload = json.load(f)
    data = payload.get("data") or []
    count = 0
    for e in data:
        db.merge(SetInfo(**set_entry_to_kwargs(e)))
        count += 1
    db.commit()
    return count


def sync_keywords(db: Session, path: Path) -> int:
    import json

    with open(path, "rb") as f:
        payload = json.load(f)
    data = payload.get("data") or {}
    mapping = {
        "abilityWords": "abilityWord",
        "keywordAbilities": "keywordAbility",
        "keywordActions": "keywordAction",
    }
    db.query(Keyword).delete()
    count = 0
    for src_key, category in mapping.items():
        for kw in data.get(src_key, []):
            db.add(Keyword(name=kw, category=category))
            count += 1
    db.commit()
    return count


def sync_card_types(db: Session, path: Path) -> int:
    import json

    with open(path, "rb") as f:
        payload = json.load(f)
    data = payload.get("data") or {}
    db.query(CardTypeRef).delete()
    count = 0
    for category, info in data.items():
        db.add(
            CardTypeRef(
                category=category,
                subtypes=info.get("subTypes") or [],
                supertypes=info.get("superTypes") or [],
            )
        )
        count += 1
    db.commit()
    return count


def run_sync(db: Session, force: bool = False) -> dict:
    """Runs a full sync if needed. Returns a status dict."""
    settings = get_settings()
    should_sync, remote_meta = needs_sync(db, force=force)
    row = get_sync_meta(db)

    if not should_sync:
        return {"synced": False, "reason": "up to date or checked too recently"}

    row.status = "syncing"
    row.last_error = None
    db.commit()

    try:
        with httpx.Client() as client:
            base = settings.mtgjson_base_url
            atomic_path = _download(f"{base}/AtomicCards.json", CACHE_DIR / "AtomicCards.json", client)
            setlist_path = _download(f"{base}/SetList.json", CACHE_DIR / "SetList.json", client)
            keywords_path = _download(f"{base}/Keywords.json", CACHE_DIR / "Keywords.json", client)
            cardtypes_path = _download(f"{base}/CardTypes.json", CACHE_DIR / "CardTypes.json", client)

        cards_loaded = sync_cards(db, atomic_path)
        sync_sets(db, setlist_path)
        sync_keywords(db, keywords_path)
        sync_card_types(db, cardtypes_path)

        row.mtgjson_version = remote_meta.get("version")
        row.mtgjson_date = remote_meta.get("date")
        row.last_synced_at = datetime.now(timezone.utc)
        row.cards_loaded = cards_loaded
        row.status = "idle"
        db.commit()
        return {
            "synced": True,
            "cards_loaded": cards_loaded,
            "version": row.mtgjson_version,
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("MTGJSON sync failed")
        row.status = "error"
        row.last_error = str(exc)
        db.commit()
        return {"synced": False, "error": str(exc)}
