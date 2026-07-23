"""
Deck-building logic. The local Ollama model is used as a *reasoning tool*
over a candidate pool that this module builds and validates -- the model
never invents card legality/identity from memory. Concretely:

  1. Python queries the MTGJSON-derived card database + your inventory to
     build a bounded, legal, color-identity-correct candidate pool.
  2. The pool (compact, token-cheap) is handed to the model with a strict
     JSON output schema.
  3. The model's chosen cards are validated against the pool again on the
     way back (unknown names dropped, singleton/4-copy rules enforced).

This keeps the LLM's job to "which of these legal candidates make the best
deck for this strategy" rather than "recall Magic card legality from
memory", which local 12B-class models are not reliable at.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass

from sqlalchemy.orm import Session

from . import ollama_client, pricing
from .config import get_settings
from .models import AiLog, Card, Deck, DeckCard, InventoryItem
from .schemas import AiAnalyzeResponse, AiDeckCard, AiSuggestRequest, AiSuggestResponse, DeckCardIn

logger = logging.getLogger("mtg_manager.deck_ai")

# format_key -> (deck size incl. commander/companion, singleton?, sideboard size, uses color identity?)
FORMAT_RULES: dict[str, dict] = {
    "commander": {"size": 100, "singleton": True, "sideboard": 0, "identity": True},
    "oathbreaker": {"size": 60, "singleton": True, "sideboard": 0, "identity": True},
    "brawl": {"size": 60, "singleton": True, "sideboard": 0, "identity": True},
    "standard": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "pioneer": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "modern": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "legacy": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "vintage": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
    "pauper": {"size": 60, "singleton": False, "sideboard": 15, "identity": False},
}

BASIC_LAND_NAMES = {"Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"}


def _is_legal(card: Card, format_key: str) -> bool:
    return (card.legalities or {}).get(format_key) == "Legal"


def _color_identity_subset(card_identity: list[str], allowed: set[str]) -> bool:
    return set(card_identity or []).issubset(allowed)


def owned_quantities(db: Session) -> dict[str, int]:
    totals: dict[str, int] = {}
    for item in db.query(InventoryItem).all():
        totals[item.card_name] = totals.get(item.card_name, 0) + item.quantity
    return totals


def resolve_color_identity(db: Session, commander_names: list[str]) -> set[str]:
    allowed: set[str] = set()
    for name in commander_names:
        card = db.get(Card, name)
        if card:
            allowed.update(card.color_identity or [])
    return allowed


def build_candidate_pool(
    db: Session,
    format_key: str,
    color_identity: set[str] | None = None,
    owned_only: bool = False,
    popularity_limit: int = 2000,
) -> list[dict]:
    """Returns a de-duplicated list of candidate card dicts, owned cards
    always included, plus up to `popularity_limit` additional popular
    legal cards (by EDHREC rank) filtered to the allowed color identity."""
    owned = owned_quantities(db)
    pool: dict[str, dict] = {}

    def add(card: Card, owned_qty: int) -> None:
        pool[card.name] = {
            "name": card.name,
            "mana_value": card.mana_value,
            "type_line": card.type_line,
            "colors": card.colors or [],
            "color_identity": card.color_identity or [],
            "keywords": card.keywords or [],
            "text": (card.text or "")[:220],
            "owned_qty": owned_qty,
            "has_alt_limit": card.has_alternative_deck_limit,
            "is_basic_land": card.name in BASIC_LAND_NAMES,
            # Cached price only — the pool can be thousands of cards, so we do
            # NOT lazily refresh every candidate (that would hammer Scryfall).
            "price": pricing.effective_price(card),
        }

    # Always-included owned cards (bounded by inventory size).
    if owned:
        for card in db.query(Card).filter(Card.name.in_(list(owned.keys()))).all():
            if not _is_legal(card, format_key):
                continue
            if color_identity is not None and not _color_identity_subset(card.color_identity, color_identity):
                continue
            add(card, owned.get(card.name, 0))

    if owned_only:
        return list(pool.values())

    # Popular legal cards to round out the pool, ordered by EDHREC rank.
    query = (
        db.query(Card)
        .filter(Card.legalities[format_key].as_string() == "Legal")
        .order_by(Card.edhrec_rank.is_(None), Card.edhrec_rank.asc())
        .limit(popularity_limit)
    )
    for card in query.all():
        if card.name in pool:
            continue
        if color_identity is not None and not _color_identity_subset(card.color_identity, color_identity):
            continue
        add(card, owned.get(card.name, 0))

    return list(pool.values())


def format_pool_for_prompt(pool: list[dict], include_price: bool = False) -> str:
    if include_price:
        header = "Name | ManaValue | Type | Colors | Keywords | OwnedQty | PriceUSD"
    else:
        header = "Name | ManaValue | Type | Colors | Keywords | OwnedQty"
    lines = [header]
    for c in pool:
        base = (
            f"{c['name']} | {c['mana_value']} | {c['type_line']} | "
            f"{','.join(c['colors'])} | {','.join(c['keywords'][:4])} | {c['owned_qty']}"
        )
        if include_price:
            price = c.get("price")
            base += f" | {price if price is not None else '?'}"
        lines.append(base)
    return "\n".join(lines)


def build_suggest_prompt(
    format_key: str,
    theme: str | None,
    commander_names: list[str],
    deck_size: int,
    pool: list[dict],
    budget: float | None = None,
) -> tuple[str, str]:
    system = (
        "You are an expert Magic: The Gathering deckbuilder helping optimize a real deck. "
        "You may ONLY choose cards from the candidate list you are given -- never invent "
        "card names. Respond with ONLY valid JSON, no prose outside the JSON, matching "
        'this schema: {"cards": [string, ...], "notes": string}. Each item in "cards" is '
        'ONE card written as a plain string: just "Card Name", or "Nx Card Name" for '
        'multiple copies (e.g. "Sol Ring", "10x Forest", "3x Llanowar Elves"). Do NOT wrap '
        "cards in objects and do NOT add any other fields -- a flat list of strings only. "
        "Do not list the commander(s); they are already fixed. \"notes\" briefly explains "
        "the game plan and curve in 2-4 sentences."
    )
    lines = [
        f"Format: {format_key}",
        f"Target total deck size (including commander(s) if any): {deck_size}",
    ]
    if commander_names:
        lines.append(f"Commander(s): {', '.join(commander_names)} (put these on board=\"commander\")")
    if theme:
        lines.append(f"Requested theme/strategy: {theme}")
    lines.append(
        "Prefer cards with OwnedQty > 0 when they fit the strategy well, to minimize the "
        "cards the player needs to acquire, but include strong unowned cards when they "
        "clearly improve the deck. Respect singleton/copy limits implicitly (owned "
        "quantity is not a copy limit)."
    )
    if budget is not None:
        lines.append(
            f"BUDGET: The player wants to spend at most ${budget:.2f} USD acquiring cards "
            "they do not already own. The PriceUSD column is the per-copy USD price ('?' "
            "means unknown). Cards with OwnedQty > 0 are already paid for and don't count "
            "against the budget. Favor cheaper and already-owned cards so the total cost "
            "of NEW cards stays within budget, while still building a coherent deck."
        )
    lines.append(
        "\nCandidate pool:\n" + format_pool_for_prompt(pool, include_price=budget is not None)
    )
    return system, "\n".join(lines)


# --- Prompt-size / context-window planning --------------------------------
# The model's context window (num_ctx) must hold BOTH the prompt and the
# generated response. On a large synced database the candidate pool can be
# thousands of cards, producing a prompt that fills the whole window and leaves
# no room to answer (the model emits a token or two, then stops -- the "Here"
# bug). We estimate the prompt size up front, trim the pool to fit, scale the
# context window when needed, and fail fast (never sending a doomed request)
# when even a trimmed pool can't fit.

# Rough token estimate; ~4 chars/token is the usual English heuristic and needs
# no tokenizer dependency. Deliberately an over-estimate-friendly floor of 1.
_CHARS_PER_TOKEN = 4
# Slack (tokens) reserved on top of num_predict for the response envelope.
_CTX_RESPONSE_BUFFER = 256
# Never trim below this many candidates -- fewer makes suggestion pointless, so
# we fail fast with an actionable message instead.
_MIN_POOL_CARDS = 40


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // _CHARS_PER_TOKEN)


class PromptTooLargeError(ValueError):
    """Raised pre-flight when the assembled prompt can't fit the model's
    context window even after trimming the candidate pool to the floor. Carries
    structured numbers so the router/UI can show a specific, actionable message
    (distinct from a JSON-parsing failure)."""

    def __init__(
        self, message: str, *, total_candidates: int, estimated_tokens: int, token_budget: int
    ):
        super().__init__(message)
        self.total_candidates = total_candidates
        self.estimated_tokens = estimated_tokens
        self.token_budget = token_budget


@dataclass
class PromptPlan:
    system: str
    user: str
    num_ctx: int
    pool: list[dict]
    total_candidates: int
    truncated: bool
    prompt_tokens: int


def plan_suggest_request(
    *,
    format_key: str,
    theme: str | None,
    commander_names: list[str],
    deck_size: int,
    full_pool: list[dict],
    budget: float | None,
    num_predict: int,
    base_ctx: int,
    max_ctx: int,
    hard_cap_cards: int,
    min_pool_cards: int = _MIN_POOL_CARDS,
) -> PromptPlan:
    """Assemble the suggestion prompt so it fits the model's context window,
    trimming the candidate pool and scaling num_ctx as needed.

    ``full_pool`` is assumed ordered by priority (build_candidate_pool puts
    owned cards first, then popular-by-EDHREC), so trimming from the tail drops
    the least-relevant cards first. Returns a PromptPlan; raises
    PromptTooLargeError if even a floor-sized pool won't fit (so the caller
    never sends a request that can only fail)."""
    total = len(full_pool)
    reserve = num_predict + _CTX_RESPONSE_BUFFER

    # Fixed prompt overhead (everything except the candidate-pool lines), used
    # to size how many card lines can fit.
    _, empty_user = build_suggest_prompt(
        format_key, theme, commander_names, deck_size, [], budget=budget
    )
    overhead_tokens = _estimate_tokens(empty_user) + _estimate_tokens(
        build_suggest_prompt(format_key, theme, commander_names, deck_size, [], budget=budget)[0]
    )

    pool = full_pool[:hard_cap_cards] if hard_cap_cards else list(full_pool)

    while True:
        system, user = build_suggest_prompt(
            format_key, theme, commander_names, deck_size, pool, budget=budget
        )
        prompt_tokens = _estimate_tokens(system) + _estimate_tokens(user)
        needed = prompt_tokens + reserve
        num_ctx = min(max_ctx, max(base_ctx, needed))
        if needed <= num_ctx:
            return PromptPlan(
                system=system,
                user=user,
                num_ctx=num_ctx,
                pool=pool,
                total_candidates=total,
                truncated=len(pool) < total,
                prompt_tokens=prompt_tokens,
            )

        # Doesn't fit even at the max context window. Try trimming the pool.
        allowed_pool_tokens = max_ctx - reserve - overhead_tokens
        if len(pool) <= min_pool_cards or allowed_pool_tokens <= 0:
            raise PromptTooLargeError(
                "The candidate pool is too large for the model's context window: "
                f"~{total} candidate cards need ~{prompt_tokens} prompt tokens plus "
                f"~{reserve} reserved for the response, but the model's maximum "
                f"context is {max_ctx} tokens. Enable \"Only use cards I own\", "
                "narrow the theme or colors, or raise the Ollama context size "
                "(OLLAMA_NUM_CTX / OLLAMA_NUM_CTX_MAX).",
                total_candidates=total,
                estimated_tokens=needed,
                token_budget=max_ctx,
            )

        per_card = max(1, (prompt_tokens - overhead_tokens) / len(pool))
        fit_cards = int(allowed_pool_tokens / per_card)
        new_len = max(min_pool_cards, min(len(pool) - 1, fit_cards))
        pool = pool[:new_len]


# Cap raw model text echoed back to the client (for the "View AI Output" debug
# view) so a runaway response can't bloat the API payload.
RAW_TEXT_CAP = 50_000


def _cap_raw(text: str | None) -> str:
    if not text:
        return ""
    if len(text) > RAW_TEXT_CAP:
        return text[:RAW_TEXT_CAP] + "\n…[truncated]"
    return text


_QTY_PREFIX_RE = re.compile(r"^\s*(\d+)\s*[xX]\s+(.+)$")


def _normalize_cards(parsed: dict) -> list[dict]:
    """Coerce the model's ``cards`` list into uniform {name, quantity, board}
    dicts. The requested schema is now a flat list of strings ("Sol Ring" or
    "10x Forest"), but we still accept the older list-of-objects shape as
    defense in depth so a model that emits either still parses."""
    out: list[dict] = []
    for entry in parsed.get("cards", []) or []:
        if isinstance(entry, str):
            m = _QTY_PREFIX_RE.match(entry)
            if m:
                qty, name = int(m.group(1)), m.group(2).strip()
            else:
                qty, name = 1, entry.strip()
            if name:
                out.append({"name": name, "quantity": qty, "board": "main"})
        elif isinstance(entry, dict):
            name = str(entry.get("name", "")).strip()
            if not name:
                continue
            qty = int(entry.get("quantity", 1) or 1)
            board = entry.get("board", "main")
            out.append({"name": name, "quantity": qty, "board": board})
    return out


class JsonExtractError(ValueError):
    """Raised when the model's output can't be recovered as JSON.

    ``truncated`` is True when the response looks cut off mid-object (an opening
    bracket was found but never closed). ``too_short`` is True when the model
    returned almost nothing at all (e.g. just the word "Here") -- a strong
    signal the prompt consumed the whole context window, leaving no room to
    answer. Callers use these flags to give a size-specific hint rather than a
    generic 'not valid JSON' message."""

    def __init__(self, message: str, *, truncated: bool = False, too_short: bool = False):
        super().__init__(message)
        self.truncated = truncated
        self.too_short = too_short


# A no-JSON response of at most this many words is treated as an immediate
# cut-off (context-window overflow) -- the reported bug was the model emitting
# just the word "Here" and stopping. Kept tiny so genuine short refusals
# ("Sorry, I can't help with that") remain ordinary no-JSON failures.
_SHORT_RESPONSE_WORDS = 2


_FENCE_RE = re.compile(r"^```[a-zA-Z0-9]*\s*|\s*```$")


def _strip_code_fences(text: str) -> str:
    """Remove a surrounding markdown code fence (```json ... ```), if present."""
    stripped = text.strip()
    if "```" not in stripped:
        return stripped
    # Prefer the content of the first fenced block; fall back to fence removal.
    match = re.search(r"```[a-zA-Z0-9]*\s*(.*?)```", stripped, re.DOTALL)
    if match:
        return match.group(1).strip()
    return _FENCE_RE.sub("", stripped).strip()


def _find_json_span(text: str) -> tuple[int, int | None]:
    """Locate the first JSON value ({...} or [...]) by bracket-matching, so we
    ignore any prose before/after it. Returns (start_index, end_index) where
    end_index is None if the closing bracket is missing (truncated response)."""
    start = -1
    open_ch = close_ch = ""
    for i, ch in enumerate(text):
        if ch in "{[":
            start = i
            open_ch = ch
            close_ch = "}" if ch == "{" else "]"
            break
    if start == -1:
        return -1, None

    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return start, i
    return start, None


def _repair_trailing_commas(text: str) -> str:
    """Drop trailing commas before a closing } or ] (a common LLM malformation)."""
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _extract_json(raw_text: str) -> dict:
    if not raw_text or not raw_text.strip():
        raise JsonExtractError("The model returned an empty response.")

    text = _strip_code_fences(raw_text)
    start, end = _find_json_span(text)
    if start == -1:
        stripped = text.strip()
        word_count = len(stripped.split())
        if word_count <= _SHORT_RESPONSE_WORDS:
            raise JsonExtractError(
                "The model's response was cut off almost immediately (it returned "
                f"only {word_count} word(s)). This usually means the prompt was too "
                "large for the model's context window.",
                too_short=True,
            )
        raise JsonExtractError("No JSON object found in model response.")
    if end is None:
        # Opening bracket with no matching close -> almost certainly cut off.
        raise JsonExtractError(
            "The model's response was cut off before the JSON finished.",
            truncated=True,
        )

    candidate = text[start : end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        try:
            return json.loads(_repair_trailing_commas(candidate))
        except json.JSONDecodeError as exc:
            raise JsonExtractError(
                f"The model's output was not valid JSON: {exc}"
            ) from exc


_STRICT_RETRY_SUFFIX = (
    "\n\nIMPORTANT: Respond with ONLY a single valid JSON object, no other "
    "text, no markdown code fences, and do not truncate — close every bracket."
)


def _parse_with_retry(
    system: str, user: str, raw: str, num_predict: int, num_ctx: int | None = None
) -> tuple[dict, str | None, list[str]]:
    """Try to extract JSON from ``raw``; on failure retry once with a stricter
    re-prompt (and a larger token budget if the first attempt was truncated).
    The retry also uses ``format: "json"`` (belt-and-suspenders across both the
    grammar-constrained flag and the re-prompt) and the same ``num_ctx``.
    Returns (parsed, warning, attempts) where ``attempts`` is the raw text of
    every Ollama call made (for the 'View AI Output' debug view) and ``warning``
    is an actionable message or None."""
    attempts: list[str] = [raw]
    try:
        return _extract_json(raw), None, attempts
    except JsonExtractError as first_exc:
        first_truncated = getattr(first_exc, "truncated", False)
        first_too_short = getattr(first_exc, "too_short", False)
        retry_predict = num_predict * 2 if first_truncated else num_predict
        try:
            retry_raw = ollama_client.chat(
                system + _STRICT_RETRY_SUFFIX,
                user,
                json_mode=True,
                temperature=0.1,
                num_predict=retry_predict,
                num_ctx=num_ctx,
            )
            attempts.append(retry_raw)
            return _extract_json(retry_raw), None, attempts
        except JsonExtractError as retry_exc:
            too_short = getattr(retry_exc, "too_short", False) or first_too_short
            truncated = getattr(retry_exc, "truncated", False) or first_truncated
            if too_short:
                warning = (
                    "The AI's response was cut off almost immediately (it returned "
                    "almost nothing), even after a retry. This usually means the "
                    "prompt was too large for the model's context window. Try "
                    "\"Only use cards I own\", a narrower theme or colors, or increase "
                    "the Ollama context size (OLLAMA_NUM_CTX)."
                )
            elif truncated:
                warning = (
                    "The AI's response was cut off before it finished (incomplete "
                    "JSON), even after a retry. Try a smaller deck size or a more "
                    "focused theme, then run it again."
                )
            else:
                warning = (
                    "The AI did not return valid JSON, even after a stricter retry. "
                    f"No cards were applied. ({retry_exc})"
                )
            return {"cards": [], "notes": ""}, warning, attempts
        except ollama_client.OllamaError as retry_exc:
            return (
                {"cards": [], "notes": ""},
                f"The AI couldn't be reached for a retry after a parse failure: {retry_exc}",
                attempts,
            )


def suggest_deck(db: Session, req: AiSuggestRequest) -> AiSuggestResponse:
    format_key = req.format.lower()
    if format_key not in FORMAT_RULES:
        raise ValueError(f"Unknown/unsupported format '{req.format}'. Supported: {list(FORMAT_RULES)}")
    rules = FORMAT_RULES[format_key]

    color_identity: set[str] | None = None
    if rules["identity"]:
        if req.commander_names:
            color_identity = resolve_color_identity(db, req.commander_names)
        elif req.colors is not None:
            color_identity = set(req.colors)

    deck_size = req.deck_size or rules["size"]
    full_pool = build_candidate_pool(
        db, format_key, color_identity=color_identity, owned_only=req.owned_only
    )

    # Size the token budget to the target deck so a ~100-card list isn't cut
    # off mid-JSON. Each card line is short; ~40 tokens/card + headroom for the
    # notes field, floored so small decks still get a sane minimum.
    num_predict = max(1024, deck_size * 40 + 512)

    # Pre-flight: fit the prompt to the model's context window (trim the pool,
    # scale num_ctx). Raises PromptTooLargeError -- caught by the router as a
    # clear 400 -- if even a floor-sized pool can't fit, so we never send a
    # request that could only return a near-empty "Here" response.
    settings = get_settings()
    plan = plan_suggest_request(
        format_key=format_key,
        theme=req.theme,
        commander_names=req.commander_names,
        deck_size=deck_size,
        full_pool=full_pool,
        budget=req.budget,
        num_predict=num_predict,
        base_ctx=settings.ollama_num_ctx,
        max_ctx=settings.ollama_num_ctx_max,
        hard_cap_cards=settings.ollama_max_candidates,
    )
    pool = plan.pool
    pool_names = {c["name"] for c in pool}
    system, user = plan.system, plan.user

    warnings: list[str] = []
    if plan.truncated:
        warnings.append(
            f"Candidate pool truncated to {len(pool)} of {plan.total_candidates} "
            "legal cards to fit the model's context window."
        )

    raw = ollama_client.chat(
        system, user, json_mode=True, num_predict=num_predict, num_ctx=plan.num_ctx
    )

    parsed, parse_warning, attempts = _parse_with_retry(
        system, user, raw, num_predict, num_ctx=plan.num_ctx
    )
    if parse_warning:
        warnings.append(parse_warning)

    result_cards: list[DeckCardIn] = []
    seen_names: set[str] = set()
    total_qty = 0

    for entry in _normalize_cards(parsed):
        name = entry["name"]
        qty = entry["quantity"]
        board = entry["board"]

        # Commanders are fixed server-side (inserted below from
        # req.commander_names); ignore any the model echoed into the main list.
        if name in req.commander_names:
            continue
        if name in seen_names:
            continue
        if name not in pool_names and name not in req.commander_names:
            warnings.append(f"Dropped '{name}': not in the legal candidate pool.")
            continue

        card_info = next((c for c in pool if c["name"] == name), None)
        is_basic = name in BASIC_LAND_NAMES
        has_alt_limit = card_info["has_alt_limit"] if card_info else False

        if rules["singleton"] and not is_basic and not has_alt_limit:
            if qty > 1:
                warnings.append(f"Clamped '{name}' to 1 copy (singleton format).")
            qty = 1
        elif not rules["singleton"] and not is_basic and not has_alt_limit:
            if qty > 4:
                warnings.append(f"Clamped '{name}' to 4 copies (standard copy limit).")
            qty = min(qty, 4)

        seen_names.add(name)
        total_qty += qty
        result_cards.append(DeckCardIn(card_name=name, quantity=qty, board=board))

    if req.commander_names and not any(c.card_name in req.commander_names for c in result_cards):
        for cname in req.commander_names:
            result_cards.insert(0, DeckCardIn(card_name=cname, quantity=1, board="commander"))
            total_qty += 1

    if total_qty == 0:
        # Only add the generic "empty" note if a parse failure hasn't already
        # explained (with an actionable hint) why no cards came back.
        if not parse_warning:
            warnings.append(
                f"The AI returned no usable cards (target was {deck_size}). Every "
                "suggested name was outside the legal candidate pool, or the "
                "response was empty. Try adjusting the theme and running it again."
            )
    elif total_qty != deck_size:
        warnings.append(
            f"Model returned {total_qty} cards; target was {deck_size}. "
            "Review and adjust the list before saving."
        )

    db.add(
        AiLog(
            deck_id=req.deck_id,
            kind="suggest",
            request_summary=json.dumps(req.model_dump()),
            response_text=raw,
            warnings=warnings,
        )
    )
    db.commit()

    # Enrich each suggested card with type info (joined from the Card table)
    # so the frontend compare view can render the type-grouped layout without
    # extra round-trips.
    names = [c.card_name for c in result_cards]
    type_info: dict[str, tuple[str | None, list]] = {}
    if names:
        for card in db.query(Card.name, Card.type_line, Card.types).filter(Card.name.in_(names)).all():
            type_info[card.name] = (card.type_line, card.types or [])
    enriched = []
    for c in result_cards:
        tl, types = type_info.get(c.card_name, (None, []))
        enriched.append(
            AiDeckCard(
                card_name=c.card_name, quantity=c.quantity, board=c.board,
                type_line=tl, types=types,
            )
        )

    # Independently compute the real cost to complete the suggested build from
    # actual price data (never trust the model's own math, consistent with how
    # legality is validated). This deck's own current copies count as owned.
    needed: dict[str, int] = {}
    for c in result_cards:
        needed[c.card_name] = needed.get(c.card_name, 0) + c.quantity
    ctc = pricing.cost_to_complete(db, needed, exclude_deck_id=req.deck_id)
    estimated_cost = ctc["cost_to_complete"]
    unknown_priced = ctc["unknown_priced"]

    over_budget = False
    if req.budget is not None and result_cards:
        over_budget = estimated_cost > req.budget
        if over_budget:
            overage = estimated_cost - req.budget
            msg = (
                f"Suggested build costs ~${estimated_cost:.2f} to complete — "
                f"${overage:.2f} over your ${req.budget:.2f} budget."
            )
            if unknown_priced:
                msg += f" ({unknown_priced} suggested card(s) have unknown pricing and are excluded.)"
            warnings.append(msg)

    return AiSuggestResponse(
        deck=enriched,
        warnings=warnings,
        raw_ai_text=parsed.get("notes", ""),
        ai_attempts=[_cap_raw(a) for a in attempts],
        estimated_cost=estimated_cost,
        budget=req.budget,
        over_budget=over_budget,
        unknown_priced=unknown_priced,
    )


def compute_curve(db: Session, cards: list[dict]) -> dict:
    """cards: [{"card_name": str, "quantity": int, "board": str}, ...]"""
    buckets: Counter = Counter()
    type_counts: Counter = Counter()
    for c in cards:
        if c["board"] not in ("main", "commander"):
            continue
        card = db.get(Card, c["card_name"])
        if not card:
            continue
        mv = card.mana_value if card.mana_value is not None else 0
        bucket = "7+" if mv >= 7 else str(int(mv))
        buckets[bucket] += c["quantity"]
        for t in card.types or []:
            type_counts[t] += c["quantity"]
    return {"mana_curve": dict(buckets), "type_counts": dict(type_counts)}


def analyze_deck(db: Session, deck_id: int) -> AiAnalyzeResponse:
    deck = db.get(Deck, deck_id)
    if not deck:
        raise ValueError(f"Deck {deck_id} not found")

    card_dicts = [{"card_name": c.card_name, "quantity": c.quantity, "board": c.board} for c in deck.cards]
    curve = compute_curve(db, card_dicts)

    lines = [f"{c.quantity}x {c.card_name} ({c.board})" for c in deck.cards]
    system = (
        "You are an expert Magic: The Gathering deckbuilder. Critique the given deck: "
        "mana curve, color balance, synergy gaps, weak/replaceable cards, and 3-5 concrete "
        "improvement suggestions. Be specific and concise (plain text, no JSON)."
    )
    user = (
        f"Format: {deck.format}\n"
        f"Deck name: {deck.name}\n"
        f"Mana curve (mana value -> count): {curve['mana_curve']}\n"
        f"Type breakdown: {curve['type_counts']}\n\n"
        "Decklist:\n" + "\n".join(lines)
    )

    warnings: list[str] = []
    try:
        analysis = ollama_client.chat(
            system, user, json_mode=False, temperature=0.5,
            num_ctx=get_settings().ollama_num_ctx,
        )
    except ollama_client.OllamaError as exc:
        warnings.append(str(exc))
        analysis = "AI analysis unavailable: " + str(exc)

    db.add(AiLog(deck_id=deck_id, kind="analyze", response_text=analysis, warnings=warnings))
    db.commit()

    return AiAnalyzeResponse(
        analysis=analysis,
        curve=curve,
        warnings=warnings,
        ai_attempts=[_cap_raw(analysis)],
    )
