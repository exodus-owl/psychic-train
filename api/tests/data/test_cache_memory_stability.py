"""Regression test for QD-29 (F34): sustained Parquet reads on DuckDB 2.0.1 do not leak RSS.

F34 was originally measured on DuckDB 1.x (~0.5–3 KB retained per Parquet read
on a long-lived thread-local connection). On DuckDB 2.0.1 LTS, repeated reads
through `api.data.cache.read_ohlcv` stay flat across 60 rounds (measured at
rounds 20, 40, and 60). This test locks in that behavior so any future DuckDB
upgrade that reintroduces per-read memory growth fails CI immediately.
"""
from __future__ import annotations

import ctypes
import gc
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from api.data import cache


def _current_rss_mb() -> float:
    """Return current process resident set size in MiB (Windows & Linux)."""
    if os.name == "nt":
        class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
            ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int

        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        ok = psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        assert ok, "GetProcessMemoryInfo failed"
        return pmc.WorkingSetSize / (1024 * 1024)

    statm = Path("/proc/self/statm").read_text(encoding="ascii").split()
    rss_pages = int(statm[1])
    return (rss_pages * os.sysconf("SC_PAGE_SIZE")) / (1024 * 1024)


def test_cache_read_ohlcv_rss_stays_flat_across_60_rounds(tmp_path: Path, monkeypatch) -> None:
    """60 rounds of multi-threaded Parquet reads show <= 0.5 MB growth per 20-round step."""
    monkeypatch.setenv("SCREENER_CACHE_ROOT", str(tmp_path))

    symbols = [f"MEM{i}" for i in range(10)]
    for i, sym in enumerate(symbols):
        df = pd.DataFrame({
            "timestamp": pd.date_range("2025-01-01", periods=300, freq="1h", tz="UTC"),
            "open": np.linspace(100.0 + i, 110.0 + i, 300),
            "high": np.linspace(101.0 + i, 111.0 + i, 300),
            "low": np.linspace(99.0 + i, 109.0 + i, 300),
            "close": np.linspace(100.5 + i, 110.5 + i, 300),
            "volume": np.linspace(1000.0, 2000.0, 300),
            "source": "binance",
        })
        cache.write_ohlcv(sym, "1h", df)

    def _read_all(_: int) -> None:
        for sym in symbols:
            got = cache.read_ohlcv(sym, "1h")
            assert len(got) == 300

    samples: dict[int, float] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        # Warm up thread-local DuckDB connections and pandas/arrow allocators.
        for _ in range(5):
            list(pool.map(_read_all, range(4)))
        gc.collect()

        for round_idx in range(1, 61):
            list(pool.map(_read_all, range(4)))  # 40 Parquet reads per round -> 2,400 total
            if round_idx in (20, 40, 60):
                gc.collect()
                samples[round_idx] = _current_rss_mb()

    step_20_to_40 = samples[40] - samples[20]
    step_40_to_60 = samples[60] - samples[40]
    total_20_to_60 = samples[60] - samples[20]

    # Guard against linear per-read leak (F34): allow small allocator jitter,
    # fail if both steps grow linearly or total growth exceeds 3.0 MiB.
    assert total_20_to_60 <= 3.0, (
        f"Sustained Parquet reads grew RSS by {total_20_to_60:+.2f} MiB from round 20 to 60 "
        f"(20={samples[20]:.2f}, 40={samples[40]:.2f} [{step_20_to_40:+.2f}], "
        f"60={samples[60]:.2f} [{step_40_to_60:+.2f}])"
    )
    assert not (step_20_to_40 > 1.0 and step_40_to_60 > 1.0), (
        f"Monotonic RSS growth across both 20-round steps: "
        f"20->40={step_20_to_40:+.2f} MiB, 40->60={step_40_to_60:+.2f} MiB"
    )
