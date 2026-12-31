"""Strict Pydantic v2 models for Step F slice F-2 drawings & observations store (P3)."""
from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
INSTRUMENT_RE = re.compile(r"^[A-Z0-9._/-]{1,32}$")
DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")

Timeframe = Literal["1d", "1w"]
DrawingTarget = Literal["price", "rsi14"]
DrawingScale = Literal["log", "linear"]
DrawingKind = Literal["line", "vline", "text", "ellipse", "price_range"]
DrawingRole = Literal["base", "leg", "distribution", "support", "resistance", "break", "event", "other"]
ObservationPillar = Literal["asset_selector", "btc_war_room", "direction_model", "strategies"]
ObservationKind = Literal["drawing_study", "picture", "note"]
PictureMime = Literal["image/png", "image/jpeg", "image/webp"]


def _reject_control_chars(value: str, field_name: str) -> str:
    for ch in value:
        code = ord(ch)
        if code < 32 and ch != "\n" or code == 127:
            raise ValueError(f"{field_name} contains disallowed control characters")
    return value


def _validate_iso_date_or_utc(value: str, field_name: str) -> str:
    text = value.strip()
    if not DATE_PREFIX_RE.match(text):
        raise ValueError(f"{field_name} must start with YYYY-MM-DD")
    try:
        if len(text) == 10:
            datetime.strptime(text, "%Y-%m-%d")
            return text
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError(f"{field_name} must include UTC timezone")
        utc = dt.astimezone(timezone.utc)
        return utc.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    except ValueError as exc:
        raise ValueError(f"{field_name} is not a valid ISO-8601 date or UTC timestamp") from exc


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DrawingPoint(_StrictModel):
    t_utc: str
    v: float

    @field_validator("t_utc")
    @classmethod
    def _v_t_utc(cls, value: str) -> str:
        return _validate_iso_date_or_utc(value, "t_utc")

    @field_validator("v")
    @classmethod
    def _v_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("point value must be finite")
        return float(value)


class RunningBarSnapshot(_StrictModel):
    bar_start_utc: str
    fetched_at_utc: str
    source_id: str
    value: float
    high: float | None = None
    low: float | None = None

    @field_validator("value")
    @classmethod
    def _v_val(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("value must be finite")
        return float(value)

    @field_validator("high", "low")
    @classmethod
    def _v_hl(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("high/low must be finite")
        return None if value is None else float(value)


class _DrawingFields(_StrictModel):
    chart_max_date_seen: str
    instrument: str
    source_id: str = Field(min_length=1, max_length=64)
    timeframe: Timeframe
    target: DrawingTarget
    scale: DrawingScale
    kind: DrawingKind
    points: list[DrawingPoint]
    extend_right: bool = False
    role: DrawingRole = "other"
    leg_number: int | None = Field(default=None, ge=1, le=20)
    text: str = Field(default="", max_length=280)
    retrospective_reference: bool = False

    @field_validator("chart_max_date_seen")
    @classmethod
    def _v_max_seen(cls, value: str) -> str:
        return _validate_iso_date_or_utc(value, "chart_max_date_seen")

    @field_validator("instrument")
    @classmethod
    def _v_instrument(cls, value: str) -> str:
        _reject_control_chars(value, "instrument")
        if "\n" in value:
            raise ValueError("instrument must not contain newlines")
        norm = value.strip().upper()
        if not INSTRUMENT_RE.fullmatch(norm):
            raise ValueError("instrument must match ^[A-Z0-9._/-]{1,32}$")
        return norm

    @field_validator("source_id")
    @classmethod
    def _v_source_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise ValueError("source_id must be 1..64 characters")
        return _reject_control_chars(cleaned, "source_id")

    @field_validator("text")
    @classmethod
    def _v_text(cls, value: str) -> str:
        return _reject_control_chars(value, "text")

    @model_validator(mode="after")
    def _v_geometry(self) -> "_DrawingFields":
        expected_pts = 1 if self.kind in ("vline", "text") else 2
        if len(self.points) != expected_pts:
            raise ValueError(f"kind {self.kind!r} requires exactly {expected_pts} point(s)")
        if self.extend_right and self.kind != "line":
            raise ValueError("extend_right is only allowed when kind == 'line'")
        if self.scale == "log" and self.target == "price":
            if any(p.v <= 0 for p in self.points):
                raise ValueError("log price points must be strictly positive")
        return self


class DrawingCreate(_DrawingFields):
    revision: int


class DrawingUpdate(_DrawingFields):
    revision: int


class DrawingRecord(_DrawingFields):
    drawing_id: str
    rev: int = Field(ge=1)
    prev_sha256: str | None
    sha256: str
    deleted: bool = False
    created_utc: str
    running_bar_at_save: RunningBarSnapshot | None = None
    study: str

    @field_validator("study")
    @classmethod
    def _v_study(cls, value: str) -> str:
        if not SLUG_RE.fullmatch(value):
            raise ValueError("study must match ^[a-z0-9][a-z0-9_-]{0,63}$")
        return value


class IntegrityIssue(_StrictModel):
    line: int
    reason: str


class StudySummary(_StrictModel):
    study: str
    revision: int
    active_count: int
    study_bytes: int
    max_bytes: int
    max_active: int
    near_limit: bool
    retrospective_reference: bool
    integrity_ok: bool


class StudyResponse(_StrictModel):
    study: str
    revision: int
    drawings: list[DrawingRecord]
    active_count: int
    max_active: int
    study_bytes: int
    max_bytes: int
    near_limit: bool
    integrity_ok: bool
    integrity_errors: list[IntegrityIssue]


class _ObservationFields(_StrictModel):
    chart_max_date_seen: str | None = None
    pillar: ObservationPillar
    kind: ObservationKind
    study: str | None = None
    text: str = Field(default="", max_length=4000)
    contains_private: bool | None = None

    @field_validator("chart_max_date_seen")
    @classmethod
    def _v_max_seen(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_iso_date_or_utc(value, "chart_max_date_seen")

    @field_validator("study")
    @classmethod
    def _v_study(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not SLUG_RE.fullmatch(value):
            raise ValueError("study must match ^[a-z0-9][a-z0-9_-]{0,63}$")
        return value

    @field_validator("text")
    @classmethod
    def _v_text(cls, value: str) -> str:
        return _reject_control_chars(value, "text")

    @model_validator(mode="after")
    def _v_kind_rules(self) -> "_ObservationFields":
        if self.kind == "drawing_study" and not self.study:
            raise ValueError("study is required when kind == 'drawing_study'")
        return self


class ObservationCreate(_ObservationFields):
    revision: int


class ObservationUpdate(_ObservationFields):
    revision: int


class ObservationRecord(_StrictModel):
    observation_id: str
    rev: int = Field(ge=1)
    prev_sha256: str | None
    sha256: str
    deleted: bool = False
    observation_created_utc: str
    version_utc: str
    chart_max_date_seen: str
    human_prior_cutoff: str
    pillar: ObservationPillar
    kind: ObservationKind
    study: str | None = None
    picture_file: str | None = None
    picture_mime: PictureMime | None = None
    picture_width: int | None = None
    picture_height: int | None = None
    picture_bytes: int | None = None
    picture_sha256: str | None = None
    text: str = Field(default="", max_length=4000)
    contains_private: bool = False


class ObservationsResponse(_StrictModel):
    revision: int
    observations: list[ObservationRecord]
    notebook_bytes: int
    max_notebook_bytes: int
    near_limit: bool
    pictures_bytes: int
    max_pictures_bytes: int
    pictures_near_limit: bool
    orphan_picture_count: int
    integrity_ok: bool
    integrity_errors: list[IntegrityIssue]
