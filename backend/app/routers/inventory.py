from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import pricing
from ..db import get_db
from ..importers import csv_inventory
from ..models import DeckCard, InventoryItem
from ..schemas import (
    InventoryAvailabilityItem,
    InventoryItemIn,
    InventoryItemOut,
    InventorySummary,
)

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("", response_model=list[InventoryItemOut])
def list_inventory(q: str | None = None, db: Session = Depends(get_db)):
    query = db.query(InventoryItem)
    if q:
        query = query.filter(InventoryItem.card_name.ilike(f"%{q}%"))
    rows = query.order_by(InventoryItem.card_name).all()
    prices = pricing.price_map(db, [r.card_name for r in rows])
    out = []
    for r in rows:
        item = InventoryItemOut.model_validate(r)
        item.unit_price = prices.get(r.card_name)
        item.line_value = (
            round(item.unit_price * r.quantity, 2) if item.unit_price is not None else None
        )
        out.append(item)
    return out


@router.get("/summary", response_model=InventorySummary)
def inventory_summary(db: Session = Depends(get_db)):
    rows = db.query(InventoryItem).all()
    prices = pricing.price_map(db, [r.card_name for r in rows])
    total_value = 0.0
    unknown_names: set[str] = set()
    for r in rows:
        p = prices.get(r.card_name)
        if p is None:
            unknown_names.add(r.card_name)
        else:
            total_value += p * r.quantity
    return InventorySummary(
        total_items=len(rows),
        total_quantity=sum(r.quantity for r in rows),
        unique_cards=len({r.card_name for r in rows}),
        total_value=round(total_value, 2),
        unknown_priced=len(unknown_names),
    )


@router.get("/availability", response_model=list[InventoryAvailabilityItem])
def inventory_availability(db: Session = Depends(get_db)):
    """Per owned card: how many copies are allocated to decks and how many
    remain free. Read-only — never enforces the allocation constraint, so
    pre-existing over-allocated decks still show up (available clamped at 0)."""
    owned: dict[str, int] = {
        name: int(qty or 0)
        for name, qty in db.query(
            InventoryItem.card_name, func.sum(InventoryItem.quantity)
        )
        .group_by(InventoryItem.card_name)
        .all()
    }
    allocated: dict[str, int] = {
        name: int(qty or 0)
        for name, qty in db.query(DeckCard.card_name, func.sum(DeckCard.quantity))
        .group_by(DeckCard.card_name)
        .all()
    }
    out = [
        InventoryAvailabilityItem(
            card_name=name,
            owned_qty=own,
            allocated_qty=allocated.get(name, 0),
            available_qty=max(0, own - allocated.get(name, 0)),
        )
        for name, own in owned.items()
    ]
    out.sort(key=lambda x: x.card_name)
    return out


@router.post("", response_model=InventoryItemOut)
def add_item(item: InventoryItemIn, db: Session = Depends(get_db)):
    row = InventoryItem(**item.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return InventoryItemOut.model_validate(row)


@router.put("/{item_id}", response_model=InventoryItemOut)
def update_item(item_id: int, item: InventoryItemIn, db: Session = Depends(get_db)):
    row = db.get(InventoryItem, item_id)
    if not row:
        raise HTTPException(404, "Inventory item not found")
    for k, v in item.model_dump().items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return InventoryItemOut.model_validate(row)


@router.delete("/{item_id}")
def delete_item(item_id: int, db: Session = Depends(get_db)):
    row = db.get(InventoryItem, item_id)
    if not row:
        raise HTTPException(404, "Inventory item not found")
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.post("/import-csv")
async def import_csv(file: UploadFile, db: Session = Depends(get_db)):
    text = (await file.read()).decode("utf-8-sig")
    items, warnings = csv_inventory.parse_csv(text)
    for item in items:
        db.add(InventoryItem(**item.model_dump()))
    db.commit()
    return {"imported": len(items), "warnings": warnings}


@router.get("/export-csv", response_class=PlainTextResponse)
def export_csv(db: Session = Depends(get_db)):
    rows = db.query(InventoryItem).order_by(InventoryItem.card_name).all()
    items = [InventoryItemIn.model_validate(r, from_attributes=True) for r in rows]
    return csv_inventory.export_csv(items)
