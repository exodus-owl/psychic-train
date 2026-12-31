"""Append-only, hash-chained JSONL store for drawings, observations, and pictures (Step F slice F-2).

Storage layout under `<SCREENER_DATA_ROOT>/observations/`:
- `observations/drawings/<study>.jsonl`
- `observations/notes/observations.jsonl`
- `observations/pictures/<observation_id>.<ext>`

All writes are atomic (`cache._atomic_write_bytes`) under a process lock, fail closed on symlinks or
broken hash chains, and never auto-delete or auto-compact history.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import struct
import threading
from typing import Any, Callable
import uuid

import pandas as pd

from api.analytics.indicators.rsi import compute_rsi
from api.data import cache
from api.data.revision_guard import (
    RevisionConflictError,
    RevisionOverflowError,
    RevisionValidationError,
    check_revision,
)
from api.models.observations import (
    DrawingCreate,
    DrawingRecord,
    DrawingUpdate,
    IntegrityIssue,
    ObservationCreate,
    ObservationRecord,
    ObservationsResponse,
    ObservationUpdate,
    PictureMime,
    RunningBarSnapshot,
    SLUG_RE,
    StudyResponse,
    StudySummary,
)

MAX_ACTIVE_DRAWINGS = 500
MAX_STUDY_BYTES = 2 * 1024 * 1024                # 2 MB per study
MAX_NOTEBOOK_BYTES = 8 * 1024 * 1024             # 8 MB for observations.jsonl
MAX_PICTURE_BYTES = 8 * 1024 * 1024              # 8 MB per picture
MAX_PICTURES_TOTAL_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB total pictures folder
MAX_PICTURE_DIM = 8000                           # 8,000 px max width or height
RUNNING_BAR_MAX_AGE_SECONDS = 1800               # 30 minutes
NEAR_LIMIT_RATIO = 0.80

_LOCK = threading.Lock()
logger = logging.getLogger(__name__)

BarReader = Callable[[str, str], tuple[pd.DataFrame | None, datetime | None]]

# Explicit map from per-row `source` values written by the Screener cache to canonical drawing `source_id`s (P4, 31-12-26).
# Coins fetched from a fallback provider are stored under `<TICKER>@<PROVIDER>`, so plain-ticker lookups return `None`.
CACHE_SOURCE_TO_ID: dict[str, str] = {
    "hyperliquid": "hyperliquid-perp",
    "gate": "gate-spot",
    "mexc": "mexc-spot",
    "bigone": "bigone-spot",
    "bitfinex": "bitfinex-spot",
}

_MIME_TO_EXT: dict[PictureMime, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}

_JPEG_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
})


class ObservationsError(Exception):
    """Domain error mapped cleanly to HTTP status codes by the router."""

    def __init__(self, code: str, message: str, status_code: int = 400, *, current: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.current = current


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso_ms(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _canonical_digest(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "sha256"}
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _validate_slug(study: str) -> str:
    if not isinstance(study, str) or not SLUG_RE.fullmatch(study):
        raise ObservationsError("validation-error", "study must match ^[a-z0-9][a-z0-9_-]{0,63}$", 422)
    return study


def _assert_not_symlink(path: Path) -> None:
    try:
        if path.is_symlink():
            raise ObservationsError("storage-unavailable", "Refusing symlinked storage path.", 503)
    except OSError as exc:
        raise ObservationsError("storage-unavailable", "Storage path could not be inspected.", 503) from exc


def _observations_root() -> Path:
    root = cache.data_root() / "observations"
    _assert_not_symlink(root)
    return root


def _drawings_dir() -> Path:
    d = _observations_root() / "drawings"
    _assert_not_symlink(d)
    return d


def _notes_path() -> Path:
    d = _observations_root() / "notes"
    _assert_not_symlink(d)
    p = d / "observations.jsonl"
    _assert_not_symlink(p)
    return p


def _pictures_dir() -> Path:
    d = _observations_root() / "pictures"
    _assert_not_symlink(d)
    return d


def _study_path(study: str) -> Path:
    slug = _validate_slug(study)
    p = _drawings_dir() / f"{slug}.jsonl"
    _assert_not_symlink(p)
    return p


def _default_bar_reader(instrument: str, timeframe: str) -> tuple[pd.DataFrame | None, datetime | None]:
    """Read Screener's local Binance-spot OHLCV cache and its fetched_at timestamp (never calls network)."""
    df = cache.read_ohlcv(instrument, timeframe)
    if df is None or df.empty:
        return None, None
    meta_path = cache.ohlcv_meta_path(instrument, timeframe)
    if not meta_path.exists():
        return df, None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        fetched_raw = meta.get("fetched_at")
        if not isinstance(fetched_raw, str):
            return df, None
        fetched_dt = datetime.fromisoformat(fetched_raw.replace("Z", "+00:00"))
        if fetched_dt.tzinfo is None:
            fetched_dt = fetched_dt.replace(tzinfo=timezone.utc)
        return df, fetched_dt.astimezone(timezone.utc)
    except (OSError, ValueError, TypeError):
        return df, None


def compute_running_bar_at_save(
    *,
    instrument: str,
    source_id: str,
    timeframe: str,
    target: str,
    created_utc: datetime,
    bar_reader: BarReader | None = None,
) -> RunningBarSnapshot | None:
    """Compute server-side running bar snapshot iff last row's mapped `source` matches `source_id` and cache is <= 30 min old (P4)."""
    reader = bar_reader or _default_bar_reader
    try:
        df, fetched_at = reader(instrument, timeframe)
    except Exception:
        return None
    if df is None or df.empty or fetched_at is None:
        return None
    age = (created_utc - fetched_at).total_seconds()
    if age < 0 or age > RUNNING_BAR_MAX_AGE_SECONDS:
        return None

    if "source" not in df.columns or "timestamp" not in df.columns:
        return None
    raw_source = df["source"].iloc[-1]
    if not isinstance(raw_source, str):
        return None
    mapped_source = CACHE_SOURCE_TO_ID.get(raw_source.strip().lower())
    if mapped_source is None or mapped_source != source_id:
        return None

    step_s = 86_400 if timeframe == "1d" else 7 * 86_400
    raw_ts = df["timestamp"].iloc[-1]
    try:
        ts = pd.Timestamp(raw_ts)
    except Exception:
        return None
    if pd.isna(ts):
        return None
    bar_dt = ts.tz_localize("UTC").to_pydatetime() if ts.tzinfo is None else ts.tz_convert("UTC").to_pydatetime()
    offset = (created_utc - bar_dt).total_seconds()
    if offset < 0 or offset >= step_s:
        return None

    if target == "price":
        try:
            close_v = float(df["close"].iloc[-1])
            high_v = float(df["high"].iloc[-1])
            low_v = float(df["low"].iloc[-1])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
        if not (pd.notna(close_v) and pd.notna(high_v) and pd.notna(low_v)):
            return None
        return RunningBarSnapshot(
            bar_start_utc=_iso_ms(bar_dt),
            fetched_at_utc=_iso_ms(fetched_at),
            source_id=mapped_source,
            value=close_v,
            high=high_v,
            low=low_v,
        )

    if target == "rsi14":
        try:
            rsi_series = compute_rsi(df, length=14)
            last_rsi = float(rsi_series.iloc[-1])
        except Exception:
            return None
        if not pd.notna(last_rsi):
            return None
        return RunningBarSnapshot(
            bar_start_utc=_iso_ms(bar_dt),
            fetched_at_utc=_iso_ms(fetched_at),
            source_id=mapped_source,
            value=last_rsi,
            high=None,
            low=None,
        )
    return None


def parse_and_validate_picture(data: bytes) -> tuple[PictureMime, int, int, str]:
    """Pure-stdlib magic-byte & dimension parser for PNG, JPEG, and WebP (P7).

    Returns `(mime, width, height, sha256_hex)`. Raises `ObservationsError` on size/format violation.
    """
    if len(data) == 0:
        raise ObservationsError("invalid-picture", "Picture payload is empty.", 422)
    if len(data) > MAX_PICTURE_BYTES:
        raise ObservationsError("payload-too-large", "Picture exceeds 8 MB limit.", 413)

    mime: PictureMime
    width: int
    height: int

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        if len(data) < 24 or data[12:16] != b"IHDR":
            raise ObservationsError("invalid-picture", "Truncated or invalid PNG header.", 422)
        width, height = struct.unpack(">II", data[16:24])
        mime = "image/png"
    elif data.startswith(b"\xff\xd8"):
        width, height = _parse_jpeg_dimensions(data)
        mime = "image/jpeg"
    elif len(data) >= 16 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        width, height = _parse_webp_dimensions(data)
        mime = "image/webp"
    else:
        raise ObservationsError("invalid-picture", "Only valid PNG, JPEG, and WebP images are accepted.", 422)

    if width <= 0 or height <= 0 or width > MAX_PICTURE_DIM or height > MAX_PICTURE_DIM:
        raise ObservationsError("invalid-picture", f"Image dimensions must be 1..{MAX_PICTURE_DIM} px per side.", 422)

    return mime, width, height, hashlib.sha256(data).hexdigest()


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    pos = 2
    n = len(data)
    while pos < n:
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            continue
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            break
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                break
            height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
            return width, height
        pos += seg_len
    raise ObservationsError("invalid-picture", "Could not read JPEG dimensions.", 422)


def _parse_webp_dimensions(data: bytes) -> tuple[int, int]:
    chunk = data[12:16]
    if chunk == b"VP8 " and len(data) >= 30:
        if data[23:26] != b"\x9d\x01\x2a":
            raise ObservationsError("invalid-picture", "Invalid WebP VP8 frame header.", 422)
        raw_w, raw_h = struct.unpack("<HH", data[26:30])
        return raw_w & 0x3FFF, raw_h & 0x3FFF
    if chunk == b"VP8L" and len(data) >= 25:
        if data[20] != 0x2F:
            raise ObservationsError("invalid-picture", "Invalid WebP VP8L header.", 422)
        bits = struct.unpack("<I", data[21:25])[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X" and len(data) >= 30:
        w = int.from_bytes(data[24:27], "little") + 1
        h = int.from_bytes(data[27:30], "little") + 1
        return w, h
    raise ObservationsError("invalid-picture", "Unsupported or truncated WebP header.", 422)


def _read_jsonl_chain(
    path: Path,
    model_cls: type[DrawingRecord] | type[ObservationRecord],
    id_field: str,
) -> tuple[list[Any], dict[str, Any], int, int, list[IntegrityIssue], bytes]:
    """Read and verify a hash-chained JSONL file.

    Returns `(all_valid_records, latest_by_id, revision_line_count, file_bytes, integrity_errors, raw_bytes)`.
    """
    _assert_not_symlink(path)
    if not path.exists():
        return [], {}, 0, 0, [], b""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ObservationsError("storage-unavailable", "Could not read observations store.", 503) from exc

    if not raw:
        return [], {}, 0, 0, [], b""

    lines = raw.splitlines()
    records: list[Any] = []
    latest: dict[str, Any] = {}
    errors: list[IntegrityIssue] = []

    for idx, line_bytes in enumerate(lines, start=1):
        try:
            obj = json.loads(line_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(IntegrityIssue(line=idx, reason=f"corrupt json: {exc}"))
            continue
        if not isinstance(obj, dict):
            errors.append(IntegrityIssue(line=idx, reason="line is not a JSON object"))
            continue
        try:
            rec = model_cls.model_validate(obj)
        except Exception as exc:
            errors.append(IntegrityIssue(line=idx, reason=f"schema mismatch: {exc}"))
            continue

        expected_sha = _canonical_digest(obj)
        if rec.sha256 != expected_sha:
            errors.append(IntegrityIssue(line=idx, reason="sha256 mismatch"))
            continue

        rec_id = getattr(rec, id_field)
        prev = latest.get(rec_id)
        if prev is None:
            if rec.rev != 1 or rec.prev_sha256 is not None:
                errors.append(IntegrityIssue(line=idx, reason="first version must have rev=1 and prev_sha256=null"))
                continue
        else:
            if rec.rev != prev.rev + 1 or rec.prev_sha256 != prev.sha256:
                errors.append(IntegrityIssue(line=idx, reason="broken prev_sha256/rev chain"))
                continue

        records.append(rec)
        latest[rec_id] = rec

    return records, latest, len(lines), len(raw), errors, raw


def _serialize_line(record: DrawingRecord | ObservationRecord) -> bytes:
    return (json.dumps(record.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _atomic_append(path: Path, existing_raw: bytes, new_line: bytes) -> None:
    _assert_not_symlink(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if existing_raw and not existing_raw.endswith(b"\n"):
        payload = existing_raw + b"\n" + new_line
    else:
        payload = existing_raw + new_line
    try:
        cache._atomic_write_bytes(payload, path)
    except OSError as exc:
        raise ObservationsError("storage-unavailable", "Could not persist observations file.", 503) from exc


def _check_cas(expected: int, current_rev: int, current_payload: Any) -> None:
    try:
        check_revision(expected, current_rev)
    except RevisionValidationError as exc:
        raise ObservationsError("validation-error", str(exc), 422) from exc
    except RevisionConflictError as exc:
        raise ObservationsError(
            "revision-conflict",
            "State changed elsewhere; review current state before resubmitting.",
            409,
            current=current_payload,
        ) from exc
    except RevisionOverflowError as exc:
        raise ObservationsError("storage-unavailable", str(exc), 503) from exc


def _build_study_response(
    study: str,
    records: list[DrawingRecord],
    latest: dict[str, DrawingRecord],
    revision: int,
    file_bytes: int,
    errors: list[IntegrityIssue],
    *,
    include_history: bool = False,
) -> StudyResponse:
    active = [r for r in latest.values() if not r.deleted]
    active_count = len(active)
    near_limit = file_bytes >= int(NEAR_LIMIT_RATIO * MAX_STUDY_BYTES) or active_count >= int(NEAR_LIMIT_RATIO * MAX_ACTIVE_DRAWINGS)
    drawings = records if include_history else active
    return StudyResponse(
        study=study,
        revision=revision,
        drawings=drawings,
        active_count=active_count,
        max_active=MAX_ACTIVE_DRAWINGS,
        study_bytes=file_bytes,
        max_bytes=MAX_STUDY_BYTES,
        near_limit=near_limit,
        integrity_ok=len(errors) == 0,
        integrity_errors=errors,
    )


# ---------------------------------------------------------------------------
# Drawings API
# ---------------------------------------------------------------------------


def list_studies() -> list[StudySummary]:
    with _LOCK:
        d = _drawings_dir()
        if not d.exists():
            return []
        out: list[StudySummary] = []
        for path in sorted(d.glob("*.jsonl")):
            study = path.stem
            if not SLUG_RE.fullmatch(study):
                continue
            _, latest, revision, file_bytes, errors, _ = _read_jsonl_chain(path, DrawingRecord, "drawing_id")
            active = [r for r in latest.values() if not r.deleted]
            active_count = len(active)
            near_limit = file_bytes >= int(NEAR_LIMIT_RATIO * MAX_STUDY_BYTES) or active_count >= int(NEAR_LIMIT_RATIO * MAX_ACTIVE_DRAWINGS)
            out.append(
                StudySummary(
                    study=study,
                    revision=revision,
                    active_count=active_count,
                    study_bytes=file_bytes,
                    max_bytes=MAX_STUDY_BYTES,
                    max_active=MAX_ACTIVE_DRAWINGS,
                    near_limit=near_limit,
                    retrospective_reference=any(r.retrospective_reference for r in active),
                    integrity_ok=len(errors) == 0,
                )
            )
        return out


def get_study(study: str, *, include_history: bool = False) -> StudyResponse:
    slug = _validate_slug(study)
    with _LOCK:
        path = _study_path(slug)
        records, latest, revision, file_bytes, errors, _ = _read_jsonl_chain(path, DrawingRecord, "drawing_id")
        return _build_study_response(slug, records, latest, revision, file_bytes, errors, include_history=include_history)


def create_drawing(
    study: str,
    body: DrawingCreate,
    *,
    now_fn: Callable[[], datetime] = _now_utc,
    bar_reader: BarReader | None = None,
) -> tuple[DrawingRecord, StudyResponse]:
    slug = _validate_slug(study)
    with _LOCK:
        path = _study_path(slug)
        records, latest, revision, file_bytes, errors, raw = _read_jsonl_chain(path, DrawingRecord, "drawing_id")
        if errors:
            raise ObservationsError("integrity-error", "Study file has a broken hash chain; writes are refused.", 503)
        current_resp = _build_study_response(slug, records, latest, revision, file_bytes, errors)
        _check_cas(body.revision, revision, current_resp)

        active_count = current_resp.active_count
        if active_count >= MAX_ACTIVE_DRAWINGS:
            raise ObservationsError("study-limit", f"Study already has {MAX_ACTIVE_DRAWINGS} active drawings.", 409, current=current_resp)

        created = now_fn().astimezone(timezone.utc)
        running_bar = compute_running_bar_at_save(
            instrument=body.instrument,
            source_id=body.source_id,
            timeframe=body.timeframe,
            target=body.target,
            created_utc=created,
            bar_reader=bar_reader,
        )

        fields = body.model_dump(exclude={"revision"})
        payload: dict[str, Any] = {
            **fields,
            "drawing_id": str(uuid.uuid4()),
            "rev": 1,
            "prev_sha256": None,
            "deleted": False,
            "created_utc": _iso_ms(created),
            "running_bar_at_save": running_bar.model_dump(mode="json") if running_bar else None,
            "study": slug,
        }
        payload["sha256"] = _canonical_digest(payload)
        record = DrawingRecord.model_validate(payload)
        line = _serialize_line(record)

        if file_bytes + len(line) > MAX_STUDY_BYTES:
            raise ObservationsError("study-size-limit", "Study file would exceed 2 MB limit.", 409, current=current_resp)

        _atomic_append(path, raw, line)
        records.append(record)
        latest[record.drawing_id] = record
        updated = _build_study_response(slug, records, latest, revision + 1, file_bytes + len(line), [])
        return record, updated


def update_drawing(
    study: str,
    drawing_id: str,
    body: DrawingUpdate,
    *,
    now_fn: Callable[[], datetime] = _now_utc,
    bar_reader: BarReader | None = None,
) -> tuple[DrawingRecord, StudyResponse]:
    slug = _validate_slug(study)
    with _LOCK:
        path = _study_path(slug)
        records, latest, revision, file_bytes, errors, raw = _read_jsonl_chain(path, DrawingRecord, "drawing_id")
        if errors:
            raise ObservationsError("integrity-error", "Study file has a broken hash chain; writes are refused.", 503)
        current_resp = _build_study_response(slug, records, latest, revision, file_bytes, errors)
        _check_cas(body.revision, revision, current_resp)

        prev = latest.get(drawing_id)
        if prev is None or prev.deleted:
            raise ObservationsError("not-found", "Drawing not found.", 404)

        created = now_fn().astimezone(timezone.utc)
        running_bar = compute_running_bar_at_save(
            instrument=body.instrument,
            source_id=body.source_id,
            timeframe=body.timeframe,
            target=body.target,
            created_utc=created,
            bar_reader=bar_reader,
        )

        fields = body.model_dump(exclude={"revision"})
        payload: dict[str, Any] = {
            **fields,
            "drawing_id": drawing_id,
            "rev": prev.rev + 1,
            "prev_sha256": prev.sha256,
            "deleted": False,
            "created_utc": _iso_ms(created),
            "running_bar_at_save": running_bar.model_dump(mode="json") if running_bar else None,
            "study": slug,
        }
        payload["sha256"] = _canonical_digest(payload)
        record = DrawingRecord.model_validate(payload)
        line = _serialize_line(record)

        if file_bytes + len(line) > MAX_STUDY_BYTES:
            raise ObservationsError("study-size-limit", "Study file would exceed 2 MB limit.", 409, current=current_resp)

        _atomic_append(path, raw, line)
        records.append(record)
        latest[drawing_id] = record
        updated = _build_study_response(slug, records, latest, revision + 1, file_bytes + len(line), [])
        return record, updated


def delete_drawing(
    study: str,
    drawing_id: str,
    revision_expected: int,
    *,
    now_fn: Callable[[], datetime] = _now_utc,
) -> tuple[DrawingRecord, StudyResponse]:
    slug = _validate_slug(study)
    with _LOCK:
        path = _study_path(slug)
        records, latest, revision, file_bytes, errors, raw = _read_jsonl_chain(path, DrawingRecord, "drawing_id")
        if errors:
            raise ObservationsError("integrity-error", "Study file has a broken hash chain; writes are refused.", 503)
        current_resp = _build_study_response(slug, records, latest, revision, file_bytes, errors)
        _check_cas(revision_expected, revision, current_resp)

        prev = latest.get(drawing_id)
        if prev is None or prev.deleted:
            raise ObservationsError("not-found", "Drawing not found.", 404)

        created = now_fn().astimezone(timezone.utc)
        payload = prev.model_dump(mode="json")
        payload.update({
            "rev": prev.rev + 1,
            "prev_sha256": prev.sha256,
            "deleted": True,
            "created_utc": _iso_ms(created),
        })
        payload["sha256"] = _canonical_digest(payload)
        record = DrawingRecord.model_validate(payload)
        line = _serialize_line(record)

        if file_bytes + len(line) > MAX_STUDY_BYTES:
            raise ObservationsError("study-size-limit", "Study file would exceed 2 MB limit.", 409, current=current_resp)

        _atomic_append(path, raw, line)
        records.append(record)
        latest[drawing_id] = record
        updated = _build_study_response(slug, records, latest, revision + 1, file_bytes + len(line), [])
        return record, updated


# ---------------------------------------------------------------------------
# Observations & Pictures API
# ---------------------------------------------------------------------------


def _scan_pictures(latest: dict[str, ObservationRecord]) -> tuple[int, int]:
    """Return `(total_bytes_in_pictures_dir, orphan_picture_count)` without ever deleting orphans."""
    pdir = _pictures_dir()
    if not pdir.exists():
        return 0, 0
    referenced = {r.picture_file for r in latest.values() if not r.deleted and r.picture_file}
    total_bytes = 0
    orphans = 0
    for entry in pdir.iterdir():
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            total_bytes += entry.stat().st_size
        except OSError:
            continue
        if entry.name not in referenced:
            orphans += 1
    return total_bytes, orphans


def _build_observations_response(
    latest: dict[str, ObservationRecord],
    revision: int,
    file_bytes: int,
    errors: list[IntegrityIssue],
    *,
    pillar: str | None = None,
    kind: str | None = None,
) -> ObservationsResponse:
    active = [r for r in latest.values() if not r.deleted]
    if pillar is not None:
        active = [r for r in active if r.pillar == pillar]
    if kind is not None:
        active = [r for r in active if r.kind == kind]
    pictures_bytes, orphans = _scan_pictures(latest)
    return ObservationsResponse(
        revision=revision,
        observations=active,
        notebook_bytes=file_bytes,
        max_notebook_bytes=MAX_NOTEBOOK_BYTES,
        near_limit=file_bytes >= int(NEAR_LIMIT_RATIO * MAX_NOTEBOOK_BYTES),
        pictures_bytes=pictures_bytes,
        max_pictures_bytes=MAX_PICTURES_TOTAL_BYTES,
        pictures_near_limit=pictures_bytes >= int(NEAR_LIMIT_RATIO * MAX_PICTURES_TOTAL_BYTES),
        orphan_picture_count=orphans,
        integrity_ok=len(errors) == 0,
        integrity_errors=errors,
    )


def list_observations(*, pillar: str | None = None, kind: str | None = None) -> ObservationsResponse:
    with _LOCK:
        path = _notes_path()
        _, latest, revision, file_bytes, errors, _ = _read_jsonl_chain(path, ObservationRecord, "observation_id")
        return _build_observations_response(latest, revision, file_bytes, errors, pillar=pillar, kind=kind)


def create_observation(
    body: ObservationCreate,
    *,
    now_fn: Callable[[], datetime] = _now_utc,
) -> tuple[ObservationRecord, ObservationsResponse]:
    with _LOCK:
        path = _notes_path()
        _, latest, revision, file_bytes, errors, raw = _read_jsonl_chain(path, ObservationRecord, "observation_id")
        if errors:
            raise ObservationsError("integrity-error", "Observations file has a broken hash chain; writes are refused.", 503)
        current_resp = _build_observations_response(latest, revision, file_bytes, errors)
        _check_cas(body.revision, revision, current_resp)

        created = now_fn().astimezone(timezone.utc)
        created_iso = _iso_ms(created)
        created_date = created_iso[:10]
        max_seen = body.chart_max_date_seen[:10] if body.chart_max_date_seen else created_date
        cutoff = max(created_date, max_seen)
        contains_private = body.contains_private if body.contains_private is not None else (body.kind == "picture")

        payload: dict[str, Any] = {
            "observation_id": str(uuid.uuid4()),
            "rev": 1,
            "prev_sha256": None,
            "deleted": False,
            "observation_created_utc": created_iso,
            "version_utc": created_iso,
            "chart_max_date_seen": max_seen,
            "human_prior_cutoff": cutoff,
            "pillar": body.pillar,
            "kind": body.kind,
            "study": body.study,
            "picture_file": None,
            "picture_mime": None,
            "picture_width": None,
            "picture_height": None,
            "picture_bytes": None,
            "picture_sha256": None,
            "text": body.text,
            "contains_private": contains_private,
        }
        payload["sha256"] = _canonical_digest(payload)
        record = ObservationRecord.model_validate(payload)
        line = _serialize_line(record)

        if file_bytes + len(line) > MAX_NOTEBOOK_BYTES:
            raise ObservationsError("notebook-size-limit", "Observations notebook would exceed 8 MB limit.", 409, current=current_resp)

        _atomic_append(path, raw, line)
        latest[record.observation_id] = record
        updated = _build_observations_response(latest, revision + 1, file_bytes + len(line), [])
        return record, updated


def update_observation(
    observation_id: str,
    body: ObservationUpdate,
    *,
    now_fn: Callable[[], datetime] = _now_utc,
) -> tuple[ObservationRecord, ObservationsResponse]:
    with _LOCK:
        path = _notes_path()
        _, latest, revision, file_bytes, errors, raw = _read_jsonl_chain(path, ObservationRecord, "observation_id")
        if errors:
            raise ObservationsError("integrity-error", "Observations file has a broken hash chain; writes are refused.", 503)
        current_resp = _build_observations_response(latest, revision, file_bytes, errors)
        _check_cas(body.revision, revision, current_resp)

        prev = latest.get(observation_id)
        if prev is None or prev.deleted:
            raise ObservationsError("not-found", "Observation not found.", 404)
        if prev.picture_file is not None and body.kind != "picture":
            raise ObservationsError("validation-error", "Cannot change observation kind while a picture is attached.", 422)

        created = now_fn().astimezone(timezone.utc)
        created_iso = _iso_ms(created)
        max_seen = body.chart_max_date_seen[:10] if body.chart_max_date_seen else prev.chart_max_date_seen
        cutoff = max(prev.observation_created_utc[:10], created_iso[:10], max_seen)
        contains_private = body.contains_private if body.contains_private is not None else prev.contains_private

        payload = prev.model_dump(mode="json")
        payload.update({
            "rev": prev.rev + 1,
            "prev_sha256": prev.sha256,
            "version_utc": created_iso,
            "chart_max_date_seen": max_seen,
            "human_prior_cutoff": cutoff,
            "pillar": body.pillar,
            "kind": body.kind,
            "study": body.study,
            "text": body.text,
            "contains_private": contains_private,
        })
        payload["sha256"] = _canonical_digest(payload)
        record = ObservationRecord.model_validate(payload)
        line = _serialize_line(record)

        if file_bytes + len(line) > MAX_NOTEBOOK_BYTES:
            raise ObservationsError("notebook-size-limit", "Observations notebook would exceed 8 MB limit.", 409, current=current_resp)

        _atomic_append(path, raw, line)
        latest[observation_id] = record
        updated = _build_observations_response(latest, revision + 1, file_bytes + len(line), [])
        return record, updated


def attach_picture(
    observation_id: str,
    revision_expected: int,
    data: bytes,
    *,
    now_fn: Callable[[], datetime] = _now_utc,
    max_pictures_total_bytes: int = MAX_PICTURES_TOTAL_BYTES,
) -> tuple[ObservationRecord, ObservationsResponse]:
    """Validate raw image bytes, write picture file FIRST, then append updated JSONL line SECOND (P7)."""
    mime, width, height, pic_sha = parse_and_validate_picture(data)
    ext = _MIME_TO_EXT[mime]

    with _LOCK:
        path = _notes_path()
        _, latest, revision, file_bytes, errors, raw = _read_jsonl_chain(path, ObservationRecord, "observation_id")
        if errors:
            raise ObservationsError("integrity-error", "Observations file has a broken hash chain; writes are refused.", 503)
        current_resp = _build_observations_response(latest, revision, file_bytes, errors)
        _check_cas(revision_expected, revision, current_resp)

        prev = latest.get(observation_id)
        if prev is None or prev.deleted:
            raise ObservationsError("not-found", "Observation not found.", 404)
        if prev.kind != "picture":
            raise ObservationsError("validation-error", "Pictures can only be attached to kind='picture' observations.", 422)
        if prev.picture_file is not None:
            raise ObservationsError("picture-already-attached", "This observation already has a picture attached.", 409, current=current_resp)

        pictures_bytes, _ = _scan_pictures(latest)
        if pictures_bytes + len(data) > max_pictures_total_bytes:
            raise ObservationsError("pictures-storage-limit", "Pictures folder would exceed 2 GB limit.", 409, current=current_resp)

        filename = f"{observation_id}.{ext}"
        payload = prev.model_dump(mode="json")
        payload.update({
            "rev": prev.rev + 1,
            "prev_sha256": prev.sha256,
            "version_utc": _iso_ms(now_fn().astimezone(timezone.utc)),
            "picture_file": filename,
            "picture_mime": mime,
            "picture_width": width,
            "picture_height": height,
            "picture_bytes": len(data),
            "picture_sha256": pic_sha,
        })
        payload["sha256"] = _canonical_digest(payload)
        record = ObservationRecord.model_validate(payload)
        line = _serialize_line(record)

        if file_bytes + len(line) > MAX_NOTEBOOK_BYTES:
            raise ObservationsError("notebook-size-limit", "Observations notebook would exceed 8 MB limit.", 409, current=current_resp)

        # Write picture bytes FIRST so a crash never leaves a dangling JSONL reference (r1 F4).
        pic_dir = _pictures_dir()
        pic_dir.mkdir(parents=True, exist_ok=True)
        pic_path = pic_dir / filename
        _assert_not_symlink(pic_path)
        try:
            cache._atomic_write_bytes(data, pic_path)
        except OSError as exc:
            raise ObservationsError("storage-unavailable", "Could not persist picture bytes.", 503) from exc

        _atomic_append(path, raw, line)
        latest[observation_id] = record
        updated = _build_observations_response(latest, revision + 1, file_bytes + len(line), [])
        return record, updated


def delete_observation(
    observation_id: str,
    revision_expected: int,
    *,
    now_fn: Callable[[], datetime] = _now_utc,
) -> tuple[ObservationRecord, ObservationsResponse]:
    """Append `deleted=True` version and unlink any attached private picture bytes once committed (r1 F5)."""
    with _LOCK:
        path = _notes_path()
        _, latest, revision, file_bytes, errors, raw = _read_jsonl_chain(path, ObservationRecord, "observation_id")
        if errors:
            raise ObservationsError("integrity-error", "Observations file has a broken hash chain; writes are refused.", 503)
        current_resp = _build_observations_response(latest, revision, file_bytes, errors)
        _check_cas(revision_expected, revision, current_resp)

        prev = latest.get(observation_id)
        if prev is None or prev.deleted:
            raise ObservationsError("not-found", "Observation not found.", 404)

        old_picture_file = prev.picture_file
        payload = prev.model_dump(mode="json")
        payload.update({
            "rev": prev.rev + 1,
            "prev_sha256": prev.sha256,
            "version_utc": _iso_ms(now_fn().astimezone(timezone.utc)),
            "deleted": True,
            "picture_file": None,
        })
        payload["sha256"] = _canonical_digest(payload)
        record = ObservationRecord.model_validate(payload)
        line = _serialize_line(record)

        if file_bytes + len(line) > MAX_NOTEBOOK_BYTES:
            raise ObservationsError("notebook-size-limit", "Observations notebook would exceed 8 MB limit.", 409, current=current_resp)

        _atomic_append(path, raw, line)

        if old_picture_file:
            pic_path = _pictures_dir() / old_picture_file
            _assert_not_symlink(pic_path)
            try:
                pic_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Could not unlink deleted observation picture %s: %s", pic_path.name, exc)

        latest[observation_id] = record
        updated = _build_observations_response(latest, revision + 1, file_bytes + len(line), [])
        return record, updated


def read_picture(observation_id: str) -> tuple[bytes, PictureMime]:
    """Return `(raw_bytes, mime)` for an active observation with an attached picture."""
    with _LOCK:
        path = _notes_path()
        _, latest, _, _, _, _ = _read_jsonl_chain(path, ObservationRecord, "observation_id")
        rec = latest.get(observation_id)
        if rec is None or rec.deleted or not rec.picture_file or not rec.picture_mime:
            raise ObservationsError("not-found", "Picture not found.", 404)
        pic_path = _pictures_dir() / rec.picture_file
        _assert_not_symlink(pic_path)
        if not pic_path.exists():
            raise ObservationsError("not-found", "Picture file missing on disk.", 404)
        try:
            return pic_path.read_bytes(), rec.picture_mime
        except OSError as exc:
            raise ObservationsError("storage-unavailable", "Could not read picture file.", 503) from exc
