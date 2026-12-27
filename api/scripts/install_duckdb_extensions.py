"""Install the DuckDB extensions the research lake uses: once per machine, and in one CI step.

    uv run --project api python -m api.scripts.install_duckdb_extensions

This is the only place that downloads them. Running code only loads what is installed.
"""
from __future__ import annotations

import sys

from api.data import catalog_store


def main() -> int:
    con = catalog_store.bare_connection()
    try:
        for name in catalog_store.EXTENSIONS:
            con.execute(f"INSTALL {name}")
            con.execute(f"LOAD {name}")
        found = con.execute("SELECT extension_name, extension_version, install_path FROM duckdb_extensions() "
                            "WHERE loaded AND extension_name IN ('parquet', 'sqlite_scanner', 'ducklake')").fetchall()
    finally:
        con.close()
    for name, version, path in found:
        print(name, version, path)
    return 0 if len(found) == len(catalog_store.EXTENSIONS) else 1


if __name__ == "__main__":
    sys.exit(main())
