"""JSON bytes for the timetable: compact, UTF-8, NaN and infinities as null, integer keys as text, NumPy columns.

`pydantic_core` is Pydantic's own encoder and already installed. It replaced `orjson` on 26-12-26: a heap overflow
when nested arrays close (GHSA-x24x-6cph-g679) is in every release up to 3.13.0.
"""
from __future__ import annotations

import numpy as np
from pydantic_core import PydanticSerializationError, to_json


def _column(obj):
    """Integer, boolean and float64 NumPy values; anything else has no agreed wire form and is refused."""
    if isinstance(obj, (np.ndarray, np.generic)) and (obj.dtype.kind in "biu" or obj.dtype == np.float64):
        return obj.tolist()
    raise TypeError(f"timeline wire: refusing to encode {type(obj).__name__}")


def dumps(payload) -> bytes:
    try:
        return to_json(payload, fallback=_column, inf_nan_mode="null")
    except PydanticSerializationError as e:
        raise TypeError(str(e)) from e
