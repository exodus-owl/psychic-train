"""Did the small window give the same bars as the whole one? (download fix 4). Read-only.

    uv run --project api --frozen python -m api.scripts.small_tail_report

Ends with 0 when every compared bar was equal and no stored bar changed further back than the small window sees.
"""
from __future__ import annotations

import json

from api.data import small_tail


def report(say=print) -> int:
    rows = []
    for path in sorted(small_tail.folder().glob("*/*.json")):
        rows.append((path.parent.name, path.stem, small_tail.read_state(path.parent.name, path.stem)))
    rows = [r for r in rows if r[2]]
    total = {k: sum(s.get(k, 0) for _, _, s in rows) for k in ("compared", "compared_bars", "different", "not_clean", "changed", "changed_late")}
    since = min((s["since"] for _, _, s in rows if s.get("since")), default="-")
    say(f"mode {small_tail.mode()}, {len(rows)} series, since {since}")
    say(f"compared {total['compared']} times, {total['compared_bars']} bars; different: {total['different']}; "
        f"small batch not used: {total['not_clean']}")
    say(f"stored bars that a whole window changed later: {total['changed']}, of which further back than {small_tail.AGAIN} bars: "
        f"{total['changed_late']} (furthest: {max((s.get('changed_furthest', 0) for _, _, s in rows), default=0)})")
    for key, timeframe, s in rows:
        if s.get("different") or s.get("changed_late"):
            say(f"  {key} {timeframe}: different {s.get('different', 0)}, late {s.get('changed_late', 0)}")
    log = small_tail.folder() / "differences.jsonl"
    if log.is_file():
        for line in log.read_text(encoding="utf-8").splitlines()[-10:]:
            say("  " + json.dumps(json.loads(line)))
    return 0 if rows and total["compared"] and not total["different"] and not total["changed_late"] else 2


if __name__ == "__main__":
    raise SystemExit(report())
