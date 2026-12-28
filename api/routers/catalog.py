"""`GET /api/catalog/series`: which series the site holds (Step 2 spec (a)). Read-only; no page calls it before Step 3."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.analytics.catalog import registry
from api.models.catalog import CatalogSeriesList, VintageClass

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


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
        raise HTTPException(status_code=422, detail={"code": e.code, "field": e.field, "message": str(e)}) from e
