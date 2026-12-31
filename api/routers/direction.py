"""Direction reads and explicit owner configuration/reading decisions."""
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from api.analytics import direction, direction_computed
from api.analytics.direction_state.fast import SOURCES as FAST_SOURCES
from api.analytics.direction_state.start_model import START_MODEL, StartModel
from api.analytics.trading_policy import trading_allowed
from api.data import direction_computed_store
from api.data.direction_store import HistoryError, RevisionConflict
from api.models.direction import ConfigureRequest, DirectionComputed, FastSettingsAnswer, InputDecision, RevisionRequest, SaveFastSettings
from api.routers.freshness import attach_freshness_headers

router = APIRouter(prefix='/api/direction', tags=['direction'])


@contextmanager
def _errors():
    try:
        yield
    except RevisionConflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except HistoryError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


def _query(request: Request, allowed=frozenset()):
    if any(key not in allowed or len(request.query_params.getlist(key)) != 1 for key in request.query_params):
        raise HTTPException(422, detail='Invalid direction query')


def _json(request: Request):
    _query(request)
    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
        raise HTTPException(415, detail='Direction decisions require application/json')


def _attach_trading_allowed(snap: dict) -> dict:
    """Attach `trading_allowed` at API serialization time outside digested source dicts so source tokens never change."""
    out = dict(snap)
    if isinstance(out.get('catalogue'), list):
        out['catalogue'] = [{**s, 'trading_allowed': trading_allowed(s['id'])} for s in out['catalogue']]
    if isinstance(out.get('inputs'), list):
        out['inputs'] = [
            {**item, 'source': {**item['source'], 'trading_allowed': trading_allowed(item['source']['id'])}}
            if isinstance(item.get('source'), dict) else item
            for item in out['inputs']
        ]
    return out


@router.get('')
def get_snapshot(request: Request):
    _query(request)
    with _errors():
        return _attach_trading_allowed(direction.snapshot())


@router.get('/history')
def get_history(request: Request, before: int | None = Query(None, ge=1), limit: int = Query(20, ge=1, le=50)):
    _query(request, frozenset({'before', 'limit'}))
    with _errors():
        return direction.history(before, limit)


@router.get('/start-model')
def get_start_model(request: Request) -> StartModel:
    """A draft for the editor. Saving it goes through `/config`, like every other model."""
    _query(request)
    return START_MODEL


@router.get('/computed')
def get_computed(request: Request) -> DirectionComputed:
    """What the saved rules said at the last evaluation. Apart from the confirmed readings of `GET /api/direction`."""
    _query(request)
    return direction_computed.computed()


@router.get('/fast-settings')
def get_fast_settings(request: Request) -> FastSettingsAnswer:
    _query(request)
    with _errors():
        version, settings = direction_computed_store.fast_settings()
    return FastSettingsAnswer.model_validate({'version': version, 'settings': settings})


@router.post('/fast-settings', dependencies=[Depends(_json)])
def save_fast_settings(body: SaveFastSettings, response: Response) -> FastSettingsAnswer:
    """The fast lane has no confirmation: saving it is the owner's only decision about it."""
    with _errors():
        if unknown := {i.source_id for i in body.settings.inputs} - set(FAST_SOURCES):
            raise ValueError(f'Unknown fast source: {", ".join(sorted(unknown))}')
        version = direction_computed_store.save_fast_settings(body.expected_version, body.settings.model_dump())
    attach_freshness_headers(response, dataset_id="direction_state", reason="direction_fast_settings")
    return FastSettingsAnswer(version=version, settings=body.settings)


@router.post('/config', dependencies=[Depends(_json)])
def configure(body: ConfigureRequest, response: Response):
    with _errors():
        out = direction.mutate('configure', body)
    attach_freshness_headers(response, dataset_id="direction_state", reason="direction_configure")
    attach_freshness_headers(response, dataset_id="direction_workbench", reason="direction_configure")
    return out


@router.post('/refresh', dependencies=[Depends(_json)])
def refresh(body: RevisionRequest, response: Response):
    with _errors():
        out = direction.mutate('refresh', body)
    attach_freshness_headers(response, dataset_id="direction_workbench", reason="direction_refresh")
    return out


@router.post('/inputs/{input_id}/reading', dependencies=[Depends(_json)])
def decide(input_id: str, body: InputDecision, response: Response):
    with _errors():
        out = direction.mutate(body.action, body, input_id)
    attach_freshness_headers(response, dataset_id="direction_workbench", reason="direction_decision")
    return out
