"""`/api/research/direction`: how the calculated states occurred, and the request to calculate it."""
from fastapi import APIRouter, HTTPException

from api.analytics import research_direction
from api.data.direction_store import HistoryError
from api.models.research_direction import ResearchDirection

router = APIRouter(prefix='/api/research/direction', tags=['research'])


@router.get('')
def get_research_direction() -> ResearchDirection:
    try:
        return research_direction.answer()
    except HistoryError as exc:
        raise HTTPException(503, detail=str(exc)) from exc


@router.post('/replay')
def ask_for_replay() -> ResearchDirection:
    try:
        return research_direction.ask()
    except HistoryError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
