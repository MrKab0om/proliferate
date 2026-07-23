from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import pricing
from ..db import get_db

router = APIRouter(prefix="/api/prices", tags=["prices"])


@router.post("/refresh")
def refresh_prices(db: Session = Depends(get_db)):
    """Force-refresh every card that already has a cached price from Scryfall
    (the manual 'Refresh Prices' action in Settings)."""
    return pricing.refresh_all_prices(db)
