from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import image_cache
from ..db import get_db
from ..models import Card, CardTypeRef, Keyword, SetInfo
from ..schemas import CardOut, CardSearchResult

router = APIRouter(prefix="/api/cards", tags=["cards"])


@router.get("/{name}/image")
def card_image(name: str):
    """Serve a locally-cached card image, fetching it from Scryfall on first
    request. Falls back to a placeholder image on any failure so the UI never
    breaks because of a missing image."""
    path = image_cache.get_image_path(name)
    if path is not None:
        return FileResponse(str(path), media_type="image/jpeg")
    return Response(
        content=image_cache.PLACEHOLDER_SVG,
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/search", response_model=CardSearchResult)
def search_cards(
    q: str | None = Query(None, description="Text to search in name/rules text"),
    colors: str | None = Query(None, description="Comma-separated color letters, e.g. W,U"),
    type_contains: str | None = None,
    format: str | None = Query(None, description="Only show cards legal in this format"),
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    query = db.query(Card)
    if q:
        query = query.filter(or_(Card.name.ilike(f"%{q}%"), Card.text.ilike(f"%{q}%")))
    if type_contains:
        query = query.filter(Card.type_line.ilike(f"%{type_contains}%"))
    if format:
        query = query.filter(Card.legalities[format.lower()].as_string() == "Legal")
    if colors:
        wanted = set(c.strip().upper() for c in colors.split(",") if c.strip())
        # naive but fine at this scale: filter in Python after a bounded fetch
        rows = query.order_by(Card.name).limit(max(limit * 5, 500)).all()
        filtered = [c for c in rows if set(c.colors or []) == wanted or (not wanted and not c.colors)]
        total = len(filtered)
        page = filtered[offset : offset + limit]
        return CardSearchResult(total=total, results=[CardOut.model_validate(c) for c in page])

    total = query.count()
    rows = query.order_by(Card.name).offset(offset).limit(limit).all()
    return CardSearchResult(total=total, results=[CardOut.model_validate(c) for c in rows])


@router.get("/{name}", response_model=CardOut)
def get_card(name: str, db: Session = Depends(get_db)):
    card = db.get(Card, name)
    if not card:
        from fastapi import HTTPException

        raise HTTPException(404, f"Card '{name}' not found")
    return CardOut.model_validate(card)


@router.get("/reference/keywords")
def list_keywords(db: Session = Depends(get_db)):
    rows = db.query(Keyword).order_by(Keyword.category, Keyword.name).all()
    return [{"name": r.name, "category": r.category} for r in rows]


@router.get("/reference/types")
def list_card_types(db: Session = Depends(get_db)):
    rows = db.query(CardTypeRef).order_by(CardTypeRef.category).all()
    return [{"category": r.category, "subtypes": r.subtypes, "supertypes": r.supertypes} for r in rows]


@router.get("/reference/sets")
def list_sets(db: Session = Depends(get_db)):
    rows = db.query(SetInfo).order_by(SetInfo.release_date.desc()).all()
    return [
        {"code": r.code, "name": r.name, "release_date": r.release_date, "type": r.type} for r in rows
    ]
