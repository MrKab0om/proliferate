"""
On-demand card image cache backed by Scryfall.

MTGJSON's AtomicCards model has no image URL field, so card art is fetched
lazily from Scryfall the first time a given card image is requested, saved
under data/card_images/<sanitized-name>.jpg, and served from disk on every
subsequent request. Nothing is bulk pre-fetched.

Scryfall API etiquette (https://scryfall.com/docs/api): we send a descriptive
User-Agent and Accept header, and throttle outbound requests to <=10/sec with
a small delay + backoff on 429/5xx so importing a large deck doesn't hammer
their servers.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

import httpx

logger = logging.getLogger("mtg_manager.image_cache")

IMAGE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "card_images"
IMAGE_DIR.mkdir(parents=True, exist_ok=True)

SCRYFALL_NAMED_URL = "https://api.scryfall.com/cards/named"
_HEADERS = {
    "User-Agent": "MTGDeckManager/1.0 (personal use)",
    "Accept": "application/json",
}
_IMAGE_HEADERS = {"User-Agent": _HEADERS["User-Agent"]}

# Throttle outbound Scryfall calls: ~100ms apart => <=10 requests/sec.
_MIN_INTERVAL_SECONDS = 0.1
_MAX_RETRIES = 3

_rate_lock = threading.Lock()
_last_request_at = 0.0

# A simple, dependency-free SVG placeholder returned whenever an image can't
# be fetched (offline, unknown card, Scryfall error), so the UI never breaks.
PLACEHOLDER_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="244" height="340" '
    'viewBox="0 0 244 340">'
    '<rect width="244" height="340" rx="12" fill="#262432" stroke="#34313f"/>'
    '<text x="122" y="170" fill="#9d97ad" font-family="sans-serif" '
    'font-size="16" text-anchor="middle">No image</text>'
    "</svg>"
).encode("utf-8")


def _sanitize(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")
    return safe or "card"


def cache_path(name: str) -> Path:
    return IMAGE_DIR / f"{_sanitize(name)}.jpg"


def _throttle() -> None:
    """Block just long enough to keep outbound calls under the rate limit."""
    global _last_request_at
    with _rate_lock:
        wait = _MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.monotonic()


def _get_with_backoff(client: httpx.Client, url: str, **kwargs) -> httpx.Response:
    """GET with basic exponential backoff on 429/5xx responses."""
    delay = 0.2
    last_exc: Exception | None = None
    for attempt in range(_MAX_RETRIES):
        _throttle()
        try:
            resp = client.get(url, **kwargs)
        except httpx.HTTPError as exc:  # network error: retry then give up
            last_exc = exc
            time.sleep(delay)
            delay *= 2
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            retry_after = resp.headers.get("Retry-After")
            time.sleep(float(retry_after) if retry_after else delay)
            delay *= 2
            continue
        return resp
    if last_exc:
        raise last_exc
    raise httpx.HTTPError(f"Gave up after {_MAX_RETRIES} retries: {url}")


def _resolve_image_url(data: dict) -> str | None:
    uris = data.get("image_uris") or {}
    url = uris.get("normal")
    if url:
        return url
    # Double-faced / modal cards have per-face image_uris instead.
    faces = data.get("card_faces") or []
    if faces and isinstance(faces[0], dict):
        return (faces[0].get("image_uris") or {}).get("normal")
    return None


def get_image_path(name: str) -> Path | None:
    """Return the path to the cached JPEG for `name`, fetching and caching it
    from Scryfall on first request. Returns None on any failure so the caller
    can serve a placeholder instead of erroring."""
    path = cache_path(name)
    if path.exists() and path.stat().st_size > 0:
        return path
    try:
        with httpx.Client(headers=_HEADERS, timeout=30.0, follow_redirects=True) as client:
            meta = _get_with_backoff(client, SCRYFALL_NAMED_URL, params={"exact": name})
            if meta.status_code != 200:
                logger.info("Scryfall lookup for %r returned %s", name, meta.status_code)
                return None
            image_url = _resolve_image_url(meta.json())
            if not image_url:
                logger.info("No image_uris for card %r", name)
                return None
            img = _get_with_backoff(client, image_url, headers=_IMAGE_HEADERS)
            if img.status_code != 200 or not img.content:
                return None
            tmp = path.with_suffix(".part")
            tmp.write_bytes(img.content)
            tmp.replace(path)
            return path
    except Exception:  # noqa: BLE001 - never let an image failure break the UI
        logger.warning("Failed to fetch image for %r", name, exc_info=True)
        return None
