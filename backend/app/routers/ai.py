from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import deck_ai, ollama_client
from ..db import get_db
from ..schemas import AiAnalyzeRequest, AiAnalyzeResponse, AiSuggestRequest, AiSuggestResponse

router = APIRouter(prefix="/api/ai", tags=["ai"])


@router.get("/status")
def ollama_status():
    return ollama_client.check_health()


@router.post("/suggest-deck", response_model=AiSuggestResponse)
def suggest_deck(req: AiSuggestRequest, db: Session = Depends(get_db)):
    try:
        return deck_ai.suggest_deck(db, req)
    except ollama_client.OllamaError as exc:
        raise HTTPException(502, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/analyze-deck", response_model=AiAnalyzeResponse)
def analyze_deck(req: AiAnalyzeRequest, db: Session = Depends(get_db)):
    try:
        return deck_ai.analyze_deck(db, req.deck_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
