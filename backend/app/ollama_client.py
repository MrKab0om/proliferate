"""Thin wrapper around a local Ollama server's chat API."""
from __future__ import annotations

import logging

import httpx

from .config import get_settings

logger = logging.getLogger("mtg_manager.ollama")


class OllamaError(RuntimeError):
    pass


def chat(system: str, user: str, json_mode: bool = False, temperature: float = 0.4) -> str:
    """Sends a single-turn chat request to the local Ollama server and
    returns the assistant's text content.

    Requires Ollama to be running locally (default: http://localhost:11434)
    with the configured model already pulled, e.g.:
        ollama pull gemma4:12b
    """
    settings = get_settings()
    payload: dict = {
        "model": settings.ollama_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "options": {"temperature": temperature},
    }
    if json_mode:
        payload["format"] = "json"

    url = f"{settings.ollama_host}/api/chat"
    try:
        resp = httpx.post(url, json=payload, timeout=settings.ollama_timeout_seconds)
        resp.raise_for_status()
    except httpx.ConnectError as exc:
        raise OllamaError(
            f"Could not reach Ollama at {settings.ollama_host}. "
            "Make sure `ollama serve` is running and OLLAMA_HOST is set correctly."
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise OllamaError(
            f"Ollama returned an error ({exc.response.status_code}). "
            f"Check that the model '{settings.ollama_model}' is pulled (`ollama pull {settings.ollama_model}`)."
        ) from exc

    data = resp.json()
    message = data.get("message") or {}
    content = message.get("content", "")
    if not content:
        raise OllamaError("Ollama returned an empty response.")
    return content


def check_health() -> dict:
    """Quick check used by the /api/settings/ollama-status endpoint."""
    settings = get_settings()
    try:
        resp = httpx.get(f"{settings.ollama_host}/api/tags", timeout=5.0)
        resp.raise_for_status()
        models = [m.get("name") for m in resp.json().get("models", [])]
        return {
            "reachable": True,
            "configured_model": settings.ollama_model,
            "model_available": settings.ollama_model in models,
            "installed_models": models,
        }
    except httpx.HTTPError as exc:
        return {"reachable": False, "error": str(exc), "configured_model": settings.ollama_model}
