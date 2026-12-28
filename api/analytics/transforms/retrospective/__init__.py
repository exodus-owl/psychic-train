"""Calculations that look at the whole window at once. Only the research worker loads them (S2-G10)."""
import os
import sys
import tempfile

if "numba" not in sys.modules:                           # it reads the folder once, when it loads
    # numba names compiled code by a counter that starts again in every process. Two processes with one folder can
    # crash, or run each other's code and give wrong numbers without a word (numba issue 11016). So: a folder each.
    _own_cache = tempfile.TemporaryDirectory(prefix="mysite-numba-", ignore_cleanup_errors=True)
    os.environ["NUMBA_CACHE_DIR"] = _own_cache.name
