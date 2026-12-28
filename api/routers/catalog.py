"""Which series the site holds, and their values with calculations (Step 2 spec (a)). Read-only; no page calls it before Step 3."""
from __future__ import annotations

import json
from typing import NoReturn

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from api.analytics.catalog import registry
from api.models.catalog import MAX_BODY_BYTES, CatalogQuery, CatalogQueryResponse, CatalogSeriesList, VintageClass

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


def _refuse(e: registry.CatalogQueryError, status: int = 422) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": e.code, "field": e.field, "message": str(e)})


def _no_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not a number")


def _question(raw: bytes) -> CatalogQuery:
    try:
        return CatalogQuery.model_validate(json.loads(raw.decode("utf-8"), parse_constant=_no_constant))
    except ValidationError as e:
        first = e.errors(include_context=False, include_input=False, include_url=False)[0]
        raise registry.CatalogQueryError("validation-error", ".".join(map(str, first["loc"])), first["msg"]) from e
    except (ValueError, RecursionError) as e:
        raise registry.CatalogQueryError("validation-error", "", "Expected a JSON object in UTF-8.") from e


def _answer(raw: bytes) -> CatalogQueryResponse:
    from api.analytics.catalog import query                      # loads the calculations: only when they are asked for

    return query.answer(_question(raw), raw)


@router.post("/query", response_model=CatalogQueryResponse)
async def post_query(request: Request) -> CatalogQueryResponse:
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY_BYTES:
            raise _refuse(registry.CatalogQueryError("body-too-large", "", f"A question is at most {MAX_BODY_BYTES} bytes."), 413)
    try:
        return await run_in_threadpool(_answer, bytes(raw))
    except registry.CatalogQueryError as e:
        raise _refuse(e) from e


@router.get("/series", response_model=CatalogSeriesList)
def get_series(
    q: str | None = Query(None, max_length=64, description="Part of an id or a name"),
    domain: str | None = Query(None, max_length=32),
    vintage_class: VintageClass | None = Query(None),
    family: str | None = Query(None, pattern=r"^[a-z0-9_]{1,32}$"),
    limit: int = Query(registry.DEFAULT_LIMIT, ge=1, le=registry.MAX_LIMIT),
    cursor: str | None = Query(None, max_length=400),
    ids: str | None = Query(None, max_length=8000, description="Ids, separated by commas; answered in this order"),
) -> CatalogSeriesList:
    try:
        if domain is not None and domain not in registry.CATALOG_DOMAINS:
            raise registry.CatalogQueryError("unknown-domain", "domain", f"Use one of {', '.join(registry.CATALOG_DOMAINS)}.")
        return registry.list_series(q=q, domain=domain, vintage_class=vintage_class, family=family, limit=limit, cursor=cursor,
                                    ids=None if ids is None else [i for i in ids.split(",") if i])
    except registry.CatalogQueryError as e:
        raise _refuse(e) from e
