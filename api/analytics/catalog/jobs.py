"""Diagnostics of the catalog: put to the research worker, and read back (Step 2 spec (a), amendment A2).

The site never calculates one itself. It hands over the numbers and later reads the answer from a file.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pyarrow as pa

from api.analytics.catalog import registry
from api.data import dataset_registry, experiments_queue as queue
from api.models.catalog import RETROSPECTIVE, CatalogJob, Extras, SeriesAnswer
from api.models.screener import ChartHealth

FRESH = timedelta(seconds=60)
# Codes that say something about the numbers, not about the job.
NO_ANSWER = ("flat-series", "too-few-points", "dependency-unavailable")


def worker_problem() -> str | None:
    """Why no job would be done now."""
    if not dataset_registry.resolve_system_states()[queue.WORKER_ID].enabled:
        return "research_worker_off"
    beat = queue.last_beat(queue.WORKER_NAME)
    if beat is None or datetime.now(timezone.utc) - datetime.fromisoformat(beat["beat_utc"].replace("Z", "+00:00")) > FRESH:
        return "research_worker_offline"
    return None


def packed(t_ms: np.ndarray, roles: Mapping[str, np.ndarray], about: Mapping[str, Any]) -> bytes:
    """The input as an Arrow file. `about` is part of it, so equal numbers of two series are two questions."""
    text = json.dumps(dict(about), sort_keys=True, separators=(",", ":"), allow_nan=False)
    table = pa.table({"t_ms": pa.array(t_ms, pa.int64()), **{k: pa.array(v, pa.float64()) for k, v in roles.items()}},
                     metadata={"question": text})
    out = pa.BufferOutputStream()
    with pa.ipc.new_file(out, table.schema) as writer:
        writer.write_table(table)
    return out.getvalue().to_pybytes()


def ask(data: bytes, *, op: str, version: int, params: Mapping[str, Any], step_ms: int | None, from_ms: int, dataset_id: str,
        known_until: str | None, series: Mapping[str, Any], ingest_cutoff: int | None) -> queue.Job:
    digest = hashlib.sha256(data).hexdigest()
    question = json.dumps([op, version, dict(params), digest], sort_keys=True, separators=(",", ":"), allow_nan=False)
    return queue.submit({"op": op, "version": version, "params": dict(params), "step_ms": step_ms, "from_ms": from_ms,
                         "dataset_id": dataset_id, "known_until": known_until, "input_sha256": digest, "series": dict(series)},
                        hashlib.sha256(question.encode()).hexdigest(), data, ingest_cutoff=ingest_cutoff)


def _with_reason(health: ChartHealth, reason: str) -> ChartHealth:
    return health.model_copy(update={"state": "unavailable", "reason": reason, "reasons": [*health.reasons, reason]})


def series_of(job: queue.Job, series: Mapping[str, Any], health: ChartHealth) -> SeriesAnswer:
    """`series`: what was asked (names, interval, chain). The answer is in `extras.static`; the line itself is not repeated."""
    base: dict[str, Any] = dict(series) | {"job_id": job.job_id, "causal": False, "badge": RETROSPECTIVE}
    if job.status in ("pending_input", "queued", "claimed"):
        return SeriesAnswer(**base, state="queued", chart_health=health)
    if job.status != "done":
        reason = job.error_code or job.status
        return SeriesAnswer(**base, state="unavailable" if reason in NO_ANSWER else "failed", chart_health=_with_reason(health, reason))
    try:
        answer = pa.ipc.open_file(pa.BufferReader(queue.read_file(job.job_id, "out"))).read_all().to_pylist()[0]
    except queue.FileDamaged:
        return SeriesAnswer(**base, state="failed", chart_health=_with_reason(health, "answer_damaged"))
    static = answer | {"causal": False, "badge": RETROSPECTIVE, "cost_class": "worker",
                       "input_sha256": job.params["input_sha256"], "known_until": job.params["known_until"]}
    return SeriesAnswer(**base, state="ok", extras=Extras(aligned={}, static=static), chart_health=health)


def look_up(job_id: str) -> CatalogJob | None:
    job = queue.get(job_id)
    if job is None or job.kind != queue.DIAGNOSTIC:
        return None
    dataset = job.params["dataset_id"]
    health = registry.health({dataset}).get(dataset, ChartHealth(state="unavailable"))
    status = {"pending_input": "queued", "claimed": "running"}.get(job.status, job.status)
    return CatalogJob(job_id=job.job_id, status=status, series=series_of(job, job.params["series"], health))
