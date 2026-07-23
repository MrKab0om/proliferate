import html as html_lib
import logging
import threading
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session

from . import mtgjson_sync, pricing
from .config import get_settings
from .db import Base, SessionLocal, engine, get_db
from .models import Card
from .routers import ai, cards, decks, inventory, prices, sync

logging.basicConfig(level=get_settings().log_level)
logger = logging.getLogger("mtg_manager")

app = FastAPI(title="MTG Deck Manager", version="0.1.0")

app.include_router(cards.router)
app.include_router(inventory.router)
app.include_router(decks.router)
app.include_router(ai.router)
app.include_router(prices.router)
app.include_router(sync.router)

FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR / "static")), name="static")

    @app.get("/")
    def index():
        return FileResponse(str(FRONTEND_DIR / "index.html"))


def _detail_page_html(title_html: str, body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{title_html} — MTG Deck Manager</title>
<link rel="stylesheet" href="/static/css/style.css" />
</head>
<body>
  <main class="card-detail">
    {body_html}
  </main>
</body>
</html>"""


def _card_detail_body(card: Card) -> str:
    name = card.name
    img_src = f"/api/cards/{quote(name, safe='')}/image"
    rows = []

    def add(label: str, value: str | None) -> None:
        if value:
            rows.append(
                f'<div class="cd-row"><span class="cd-label">{html_lib.escape(label)}</span>'
                f'<span class="cd-value">{html_lib.escape(value)}</span></div>'
            )

    add("Mana cost", card.mana_cost)
    add("Type", card.type_line)
    if card.power is not None and card.toughness is not None:
        add("Power / Toughness", f"{card.power} / {card.toughness}")
    add("Loyalty", card.loyalty)
    add("Defense", card.defense)
    if card.price_usd:
        add("Price (USD)", f"${card.price_usd}")
    elif card.price_usd_foil:
        add("Price (USD, foil)", f"${card.price_usd_foil}")
    else:
        add("Price (USD)", "—")

    oracle = ""
    if card.text:
        oracle = (
            '<div class="cd-oracle">'
            + html_lib.escape(card.text).replace("\n", "<br/>")
            + "</div>"
        )

    return f"""
    <a class="cd-back" href="/">&larr; Back to app</a>
    <div class="cd-card">
      <img class="cd-image" src="{html_lib.escape(img_src)}" alt="{html_lib.escape(name)}" />
      <div class="cd-info">
        <h1 class="cd-name">{html_lib.escape(name)}</h1>
        {''.join(rows)}
        {oracle}
      </div>
    </div>
    """


def _card_not_found_body(name: str) -> str:
    return f"""
    <a class="cd-back" href="/">&larr; Back to app</a>
    <div class="cd-card">
      <div class="cd-info">
        <h1 class="cd-name">Card not found</h1>
        <p class="muted">No card named "{html_lib.escape(name)}" is in the local
        database yet. Try re-syncing MTGJSON from the Settings tab.</p>
      </div>
    </div>
    """


@app.get("/card/{name:path}", response_class=HTMLResponse)
def card_detail(name: str, db: Session = Depends(get_db)):
    """Standalone server-rendered card detail page (opened in a new tab from
    card-name links). Uses a :path param because split/DFC names contain '//'."""
    name = name.strip()
    card = db.get(Card, name)
    if card is None:
        card = db.query(Card).filter(func.lower(Card.name) == name.lower()).first()
    if card is None:
        return HTMLResponse(
            _detail_page_html(html_lib.escape(name), _card_not_found_body(name)),
            status_code=404,
        )
    if pricing.is_stale(card):
        pricing.refresh_card_price(db, card)
    return HTMLResponse(
        _detail_page_html(html_lib.escape(card.name), _card_detail_body(card))
    )


def _startup_sync() -> None:
    settings = get_settings()
    if not settings.mtgjson_auto_sync:
        return
    db = SessionLocal()
    try:
        result = mtgjson_sync.run_sync(db, force=False)
        logger.info("Startup MTGJSON sync result: %s", result)
    except Exception:  # noqa: BLE001
        logger.exception("Startup MTGJSON sync failed")
    finally:
        db.close()


def _migrate_price_columns() -> None:
    """Add the price columns to a pre-existing ``cards`` table. ``create_all``
    only creates missing tables, not missing columns, so a database from an
    earlier version needs these added explicitly. Idempotent via IF NOT EXISTS."""
    from sqlalchemy import text

    stmts = [
        "ALTER TABLE cards ADD COLUMN IF NOT EXISTS price_usd VARCHAR(20)",
        "ALTER TABLE cards ADD COLUMN IF NOT EXISTS price_usd_foil VARCHAR(20)",
        "ALTER TABLE cards ADD COLUMN IF NOT EXISTS price_updated_at TIMESTAMP WITH TIME ZONE",
    ]
    try:
        with engine.begin() as conn:
            for stmt in stmts:
                conn.execute(text(stmt))
    except Exception:  # noqa: BLE001 - non-Postgres backends / perms shouldn't crash startup
        logger.warning("Price-column migration skipped", exc_info=True)


@app.on_event("startup")
def on_startup() -> None:
    Base.metadata.create_all(bind=engine)
    _migrate_price_columns()
    # Run the (potentially slow, first-time-large) sync in a background
    # thread so the API/UI is usable immediately; card search will simply
    # return no results until the first sync completes.
    threading.Thread(target=_startup_sync, daemon=True).start()


@app.get("/api/health")
def health():
    return {"status": "ok"}
