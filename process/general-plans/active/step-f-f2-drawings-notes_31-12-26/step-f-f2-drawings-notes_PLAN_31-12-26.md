# Plan — Step F Slice F-2: Drawings & Observations Store and API

- **Date:** 31-12-26
- **Branch:** `agy/f2-plan` (plan only; no code edits in this PR)
- **Base `main`:** `94b24401`
- **Authoritative spec:** `process/research/specs/step-F-finder-btc-war-room-spec.md` (r6b on `claude/quant-step1-specs`: §2.4, §2.5(a) save-time fields, §4.1, §4.6 cutoff fields, §7.1, §7.2, §7.5 gates `F-G2` & `F-G13`), `process/research/specs/governance-d39-d42-draft.md` (D-56).
- **Validate Gate:** `Gate: PENDING`

---

## 1. Facts Checked on `main` (`94b24401`) & Differences from the Spec

| # | Area | Checked on `main` (`94b24401`) | Difference from Spec / Action |
|---|---|---|---|
| F1 | Revision-check helper | `api/data/chart_markers.py:94-101` defines `_check_revision(revision, current)` (checks `type(revision) is int`, `0 <= revision <= 9007199254740991`, `revision != current.revision -> 409`, overflow `-> 503`) under module `_LOCK`. | Matches §2.4 & §7.2: extract into shared `api/data/revision_guard.py` and delegate from `chart_markers.py` (never copy). |
| F2 | Atomic write helper | `api/data/cache.py:287-305` defines `_atomic_write_bytes(data: bytes, path: Path)` (unique temp in `path.parent`, `flush`, `fsync`, `os.replace`, cleanup on error) and `cache.data_root()` at `cache.py:70`. | Matches §2.4: use `cache.data_root() / "observations"` (never `cache.CACHE_ROOT`, keeping `LEGACY_CACHE_ROOT_ALLOWLIST` untouched) and `cache._atomic_write_bytes`. |
| F3 | Server layout & systemd | `deploy/linux/layout.py:48-51` lists `_PROD` (`mysite:mysite`, `0o2750`) folders under `DATA = "/var/lib/my_site"`; `"observations"` is not there yet. `deploy/systemd/mysite-api.service:43` already has `ReadWritePaths=/var/lib/my_site`. `api/tests/deploy/test_linux_layout_guard.py:27,44` automatically scans `data_root() / "<name>"` across `api/` and requires `{DATA}/{name}` to exist in `layout.FOLDERS`. | Add `"observations"` to `_PROD` in `deploy/linux/layout.py` in PR 1 (same PR that introduces `data_root() / "observations"`), so `test_linux_layout_guard.py` stays green. |
| F4 | Backups | `api/scripts/data_set.py:36-47` backs up every folder under `DATA` except `LEFT_OUT` and `LEFT_OUT_NAMES` (`*.lock`, `*.tmp`). | `"observations"` is automatically included in backups once created under `DATA` (nothing to add to `data_set.py`). |
| F5 | Live running bar & RSI | `api/data/cache.py:271` (`read_ohlcv(symbol, timeframe)`) reads `cache/ohlcv/<SYMBOL>/<timeframe>.parquet` (Screener's Binance spot USDT cache) and `ohlcv_meta_path` stores `fetched_at`; `api/analytics/indicators/rsi.py:22` (`compute_rsi(df, length=14)`) computes Wilder RSI-14. | Fill `running_bar_at_save` **only** when the live cache source matches the drawing's `source_id` (`binance-spot`) AND `fetched_at` is ≤ 30 min old; otherwise record `None` (`unknown`). Never mix Binance bars onto Kraken drawings and never trust browser values. |
| F6 | Image library | `api/pyproject.toml` / `api/uv.lock` has no Pillow or other image library (confirmed per §4.1 & §7.2: zero new Python dependencies in F-0 to F-8). | Validate PNG, JPEG, and WebP magic bytes and pixel dimensions (≤ 8,000 px per side, ≤ 8 MB) with a small pure-stdlib header parser; store raw bytes untouched and never send them off-machine (re-encoding waits for F-9). |
| F7 | Router & no-verdict guards | `api/tests/tooling_guards/test_freshness_coverage_guards.py:69-83` lists `UTILITY_ROUTERS` (including `chart_markers.py`). `api/main.py:61,176` mounts routers. | Add `observations.py` to `UTILITY_ROUTERS` and mount in `api/main.py` in PR 2. Keep all responses free of directional/verdict terms (`test_perp_label_scope.py` untouched). |
| F8 | Existing `chart_markers.py` | `api/data/chart_markers.py` + `api/routers/chart_markers.py` serve `/api/chart-markers` for existing pages. | Untouched in behaviour; only `_check_revision` delegates to `api/data/revision_guard.py`. |

---

## 2. Design Decisions (P1–P12)

- **P1 — Shared revision guard (`api/data/revision_guard.py`):**
  - Exports `MAX_SAFE_REVISION = 9007199254740991`, `RevisionConflictError`, `RevisionValidationError`, `RevisionOverflowError`, and `check_revision(expected: int, current: int) -> None`.
  - `chart_markers.py` calls `check_revision` and maps those exceptions to its exact existing `MarkerError` codes (`validation-error`, `revision-conflict`, `storage-unavailable`) so zero existing marker tests or responses change.

- **P2 — Storage layout under `<SCREENER_DATA_ROOT>/observations/`:**
  - `observations/drawings/<study_slug>.jsonl`: one compact UTF-8 JSON line per drawing version (`rev = 1, 2, ...`, append-only history, never edited in place; removal appends a new version with `deleted = true`).
  - `observations/notes/observations.jsonl`: one compact UTF-8 JSON line per observation version (`drawing_study`, `picture`, `note`), append-only with `sha256` / `prev_sha256` chain.
  - `observations/pictures/<observation_id>.<ext>`: raw image bytes (`png`, `jpg`, `webp` chosen strictly from detected magic bytes, never client filename).
  - **Atomicity & crash safety:** every write to a `.jsonl` file builds the full updated bytes in memory and writes via `cache._atomic_write_bytes(payload, path)` under a per-process `threading.Lock` (no in-place `open("a")` append that could leave a half-written JSON line on kill/power loss). Symlinks at any target path fail closed with 503 `storage-unavailable`.
  - **Backup:** outside Git, inside `<SCREENER_DATA_ROOT>`, automatically covered by `data_set.py`.

- **P3 — Strict Pydantic v2 models (`api/models/observations.py`):**
  - All request and stored models use `ConfigDict(extra="forbid")` so unknown or spoofed server-only fields (`created_utc`, `running_bar_at_save`, `sha256`, `prev_sha256`, `rev`, `observation_created_utc`, `human_prior_cutoff`) are rejected with HTTP 422.
  - **`DrawingRecord`** (exact §2.4 fields):
    - `drawing_id: str` (UUIDv4, server-generated on create; reused on update/delete)
    - `rev: int` (1-based per-drawing monotonic version)
    - `prev_sha256: str | None` (`None` on `rev == 1`; exact `sha256` of `rev - 1` on `rev > 1`)
    - `sha256: str` (SHA-256 hex digest of canonical JSON of all fields except `sha256`)
    - `deleted: bool` (`False` on create/update; `True` on delete)
    - `created_utc: str` (ISO-8601 UTC millisecond timestamp, stamped by server)
    - `chart_max_date_seen: str` (ISO-8601 UTC timestamp or `YYYY-MM-DD`, supplied by page)
    - `running_bar_at_save: RunningBarSnapshot | None` (`{bar_start_utc: str, fetched_at_utc: str, source_id: str, value: float, high: float | None, low: float | None}` — server-computed only; `None` if source does not match or cache is missing/stale)
    - `instrument: str` (e.g. `"BTC"`, normalized uppercase, `^[A-Z0-9._/-]{1,32}$`)
    - `source_id: str` (e.g. `"kraken-spot"` or `"binance-spot"`, non-empty ≤ 64 chars)
    - `timeframe: Literal["1d", "1w"]`
    - `target: Literal["price", "rsi14"]`
    - `scale: Literal["log", "linear"]`
    - `kind: Literal["line", "vline", "text", "ellipse", "price_range"]`
    - `points: list[DrawingPoint]` (1 point for `vline`/`text`; 2 points for `line`/`ellipse`/`price_range`; each `{t_utc: str, v: float}` with finite `v`, and `v > 0` when `scale == "log"` and `target == "price"`)
    - `extend_right: bool` (only `True` allowed when `kind == "line"`)
    - `role: Literal["base", "leg", "distribution", "support", "resistance", "break", "event", "other"]`
    - `leg_number: int | None` (`1..20` when set)
    - `text: str` (≤ 280 chars, plain text, control chars except `\n` rejected)
    - `study: str` (slug `^[a-z0-9][a-z0-9_-]{0,63}$`)
    - `retrospective_reference: bool` (`False` by default; `True` for the owner's 7-mark reference study)
  - **`ObservationRecord`** (exact §4.1 & §4.6 fields):
    - `observation_id: str` (UUIDv4)
    - `rev: int`, `prev_sha256: str | None`, `sha256: str`, `deleted: bool`
    - `observation_created_utc: str` (server-stamped UTC)
    - `chart_max_date_seen: str` (`YYYY-MM-DD`; defaults to today UTC date when omitted on `picture` or `note`)
    - `human_prior_cutoff: str` (`max(observation_created_utc[:10], chart_max_date_seen[:10])`, server-computed)
    - `pillar: Literal["asset_selector", "btc_war_room", "direction_model", "strategies"]`
    - `kind: Literal["drawing_study", "picture", "note"]`
    - `study: str | None` (required when `kind == "drawing_study"`)
    - `picture_file: str | None`, `picture_mime: Literal["image/png", "image/jpeg", "image/webp"] | None`, `picture_width: int | None`, `picture_height: int | None`, `picture_bytes: int | None`, `picture_sha256: str | None` (server-populated only when `kind == "picture"`)
    - `text: str` (≤ 4,000 chars, plain text)
    - `contains_private: bool` (default `True` for pictures unless explicitly set `False`)

- **P4 — Server-computed `running_bar_at_save` (source-matched & freshness-gated, r1 F3; Changed 31-12-26):**
  - **Changed 31-12-26:** `cache.read_ohlcv(instrument, timeframe)` stores bar time in the `timestamp` column (with a counting RangeIndex) and each row carries its own `source` (e.g. `hyperliquid`, `binance`, `kraken`). `compute_running_bar_at_save` reads `df["timestamp"].iloc[-1]` and maps `df["source"].iloc[-1]` through the explicit `CACHE_SOURCE_TO_ID` table (`hyperliquid` → `hyperliquid-perp`, `binance` → `binance-spot`, etc.), populating `running_bar_at_save` **only** when that last row's mapped source matches `drawing.source_id` AND `fetched_at` is ≤ 30 min old; otherwise it returns `None`.
  - Accepts an optional injectable `bar_reader` for deterministic tests; default reads `cache.read_ohlcv(instrument, timeframe)` and `cache.ohlcv_meta_path(instrument, timeframe)` (`fetched_at`).
  - **Day-1 war room expectation:** on day 1 of F-3, historical BTC charts use `kraken-spot` (daily/weekly closed archive); drawings saved against `kraken-spot` or `binance-spot` therefore record `running_bar_at_save = null` (`unknown`) until a live reader for those sources is wired, while drawings saved against `hyperliquid-perp` (and `gate-spot`, `mexc-spot`, `bigone-spot`, `bitfinex-spot` for coins from there) record the live bar whenever Screener's cache is fresh.
  - **Freshness cap:** requires `fetched_at_utc` present and `0 <= (created_utc - fetched_at_utc) <= 1800s` (30 minutes). If missing or older than 30 minutes, returns `None`.
  - **Bar coverage:** bar step is `1d` = 86,400 s (UTC midnight) or `1w` = 7 × 86,400 s (Monday 00:00 UTC). Takes the last row in `df` iff `bar_ts <= created_utc < bar_ts + step`. For `target == "price"`, records `{bar_start_utc, fetched_at_utc, source_id, value: close, high, low}` (all finite). For `target == "rsi14"`, computes `compute_rsi(df, length=14)` and records `{bar_start_utc, fetched_at_utc, source_id, value: last_rsi, high: None, low: None}` if finite. Otherwise returns `None`.
  - Never calls the network and never fails a save if OHLCV cache is missing.

- **P5 — Study, notebook, and picture limits & 80% warnings (r1 F4):**
  - Per study: at most **500** current (non-deleted) drawings AND at most **2,097,152 bytes (2 MB)** for `<study>.jsonl`. Exceeding either returns HTTP `409 Conflict` (`code: "study-limit"` or `"study-size-limit"`), leaving the file untouched. Response includes `study_bytes`, `max_bytes = 2_097_152`, `active_count`, `max_active = 500`, and `near_limit = (study_bytes >= int(0.8 * 2_097_152)) or (active_count >= 400)`.
  - Notebook `observations/notes/observations.jsonl`: max **8,388,608 bytes (8 MB)**, `near_limit` at **80%** (6.4 MB), HTTP 409 `notebook-size-limit` above 8 MB.
  - Total pictures folder `observations/pictures/` (including any orphan files): max **2,147,483,648 bytes (2 GB)** (weekly backup carries them all), `pictures_near_limit` at **80%** (1.6 GB), HTTP 409 `pictures-storage-limit` above 2 GB.
  - Nothing is ever deleted or compacted automatically.

- **P6 — Study & notebook revision CAS and broken-chain handling (F-G2, r1 F5):**
  - Each study has a monotonic `revision: int` equal to the number of lines in `<study>.jsonl` (0 when absent). Every drawing create/update/delete requires `revision: int` matching current; mismatch returns HTTP `409 Conflict` with `code: "revision-conflict"` and `current` study state. `observations.jsonl` uses the exact same `revision` CAS rule.
  - **Broken chain / corrupt line:** On read, every line is parsed and verified (`sha256` matches canonical JSON digest, `rev` increments by 1 per id, `prev_sha256` matches prior line's `sha256`). If any line fails parsing or hash/chain verification:
    - Read (`GET`) still returns all valid records alongside `integrity_ok: false` and `integrity_errors: [{line, reason}]` so the owner can see what is intact.
    - Every **write** (`POST`/`PUT`/`DELETE`) on that file refuses with HTTP `503 Service Unavailable` (`code: "integrity-error"`) so no later save can cement corruption as truth.
  - `GET /api/observations/studies/{study}` returns only the **open study** and only the **newest version** of each active drawing (plus optional `?include_history=true` for audit/tests, default `False`).

- **P7 — Pure-Python picture validation, write order, and orphans (r1 F1, F4):**
  - Max size: **8,388,608 bytes (8 MB)** (enforced while streaming raw request body, HTTP 413 on overflow). Zero `python-multipart` dependency.
  - Magic-byte detection + dimension parsing (pure stdlib `struct`):
    - PNG: `\x89PNG\r\n\x1a\n`, IHDR chunk at bytes 12..24 (`>II` width, height).
    - JPEG: `\xff\xd8`, walk marker segments until SOF0/1/2/3/5/6/7/9/10/11/13/14/15 (`>HH` height, width).
    - WebP: `RIFF` + size + `WEBP`, parse `VP8 ` (lossy keyframe), `VP8L` (lossless 14-bit w/h), or `VP8X` (24-bit w/h).
  - Any other format (SVG, HTML, PDF, GIF, polyglot/truncated header) or `width <= 0`, `height <= 0`, `width > 8000`, `height > 8000` is rejected with HTTP 422 (`invalid-picture`), writing nothing to disk.
  - **Write order & orphans:** `PUT /api/observations/{id}/picture` writes picture bytes atomically to `observations/pictures/<observation_id>.<ext>` **first**, then atomically writes the updated `observations.jsonl` line **second**. If a crash occurs between the two writes, the unreferenced file stays on disk (never deleted silently) and `GET /api/observations` reports `orphan_picture_count` alongside `pictures_bytes` / `pictures_near_limit`.
  - `GET /api/observations/pictures/{observation_id}` streams the stored file with fixed `Content-Type` from stored `picture_mime` (never filename), `X-Content-Type-Options: nosniff`, and `Content-Disposition: inline`.

- **P8 — API surface & CSRF/Origin guard (`api/routers/observations.py`, prefix `/api/observations`, r1 F1, F2, F5):**
  - **Write protection (CSRF / cross-origin guard):**
    - Every JSON write (`POST`, `PUT` JSON) requires `Content-Type` media type strictly equal to `application/json` (rejecting `text/plain`, `application/x-www-form-urlencoded`, `multipart/form-data`, or missing header with HTTP `415 Unsupported Media Type`).
    - Picture upload (`PUT /api/observations/{id}/picture`) requires `Content-Type` strictly in `{"image/png", "image/jpeg", "image/webp"}` (HTTP `415` otherwise). Both force a CORS preflight in browsers.
    - Every write (`POST`, `PUT`, `DELETE`) checks the `Origin` header: if present and not in the configured `SCREENER_CORS_ORIGINS` allowlist (same parser as `api/main.py`), reject with HTTP `403 Forbidden` (`code: "forbidden-origin"`).
  - **Endpoints:**
    - `GET /api/observations/studies` — list studies (`study`, `revision`, `active_count`, `study_bytes`, `near_limit`, `retrospective_reference`).
    - `GET /api/observations/studies/{study}` — open one study (newest version of each non-deleted drawing + revision + limit & integrity metadata).
    - `POST /api/observations/studies/{study}/drawings` — create drawing (CAS `revision`, JSON).
    - `PUT /api/observations/studies/{study}/drawings/{drawing_id}` — append new version (`rev + 1`, `prev_sha256` linked, CAS `revision`, JSON).
    - `DELETE /api/observations/studies/{study}/drawings/{drawing_id}?revision=<int>` — append `deleted=True` version (CAS `revision`).
    - `GET /api/observations` — list observations (newest active version, optional `?pillar=...&kind=...`, plus `notebook_bytes`, `near_limit`, `pictures_bytes`, `pictures_near_limit`, `orphan_picture_count`, `integrity_ok`, `integrity_errors`).
    - `POST /api/observations` — create `note`, `drawing_study`, or `picture` metadata record (CAS `revision`, JSON; `text` ≤ 4,000 chars).
    - `PUT /api/observations/{observation_id}` — append new version (`rev + 1`, `prev_sha256`, CAS `revision`, JSON).
    - `PUT /api/observations/{observation_id}/picture?revision=<int>` — attach raw validated picture bytes (`Content-Type: image/png|image/jpeg|image/webp`, streamed ≤ 8 MB) to a `kind="picture"` observation; writes bytes first, then appends `rev + 1` with picture metadata (409 `picture-already-attached` if already attached).
    - `DELETE /api/observations/{observation_id}?revision=<int>` — append `deleted=True` version (`rev + 1`, `prev_sha256`, `picture_file=None`, CAS `revision`) and, once committed, unlink any attached picture file from `observations/pictures/` so private picture bytes are removed while the audit trail line remains.
    - `GET /api/observations/pictures/{observation_id}` — serve picture bytes with `nosniff` and fixed `Content-Type` (404 if deleted or unattached).
  - All JSON bodies bounded (`MAX_JSON_BYTES = 32_768`, HTTP 413 on overflow); explicit UTF-8 decode.

- **P9 — Plain-text / XSS safety (F-G2):**
  - API stores and returns `text` verbatim as JSON strings (never strips silently, never serves HTML). Any HTML such as `<script>alert(1)</script>` is preserved in JSON and never executed; `Content-Type: application/json` + `X-Content-Type-Options: nosniff` on picture responses. (UI rendering in F-3/F-6 uses React text nodes, never `dangerouslySetInnerHTML`, verified again in F-3.)

- **P10 — Server layout & permissions:**
  - `deploy/linux/layout.py`: add `"observations"` to `_PROD` (`mysite:mysite`, `0o2750`).
  - `api/tests/deploy/test_linux_layout_guard.py`: stays green without loosening any check (auto-verifies `data_root() / "observations"` is in `FOLDERS`).

- **P11 — No-double-data & D-2 / D-40 boundaries:**
  - Zero new market/price datasets added; zero changes to `dataset_registry.py`, `sources.json`, `direction.py`, `liquidity_composite.py`, `bar_store.py`, `hl_archive.py`, or `api/pyproject.toml`.
  - Zero verdict/signal labels computed from drawings or notes.

- **P12 — Two-PR split:**
  - **PR 1 — Store, models, shared revision guard, and server layout:**
    - New: `api/data/revision_guard.py`, `api/models/observations.py`, `api/data/observations_store.py`, `api/tests/data/test_observations_store.py`.
    - Shared touched: `api/data/chart_markers.py`, `deploy/linux/layout.py`.
  - **PR 2 — `/api/observations` router, `main.py` wiring, and API / F-G2 tests:**
    - New: `api/routers/observations.py`, `api/tests/routers/test_observations.py`.
    - Shared touched: `api/main.py`, `api/tests/tooling_guards/test_freshness_coverage_guards.py` (`UTILITY_ROUTERS`).

---

## 3. Proof List (Every Spec Rule & Hard Exit Gate)

| Gate / Rule | PR | Test & what it proves | Planted mistake that must fail red |
|---|---|---|---|
| **F-G2 (scale, 2 MB cap & timing)** | PR 1 | `test_observations_store.py`: (a) 500 drawings with realistic texts (up to 280 chars) and version growth — measure and report exact bytes per version and how many versions fit under 2 MB, verify 500 active drawings open, 501st fails 409 `study-limit`, > 2 MB fails 409 `study-size-limit`, `near_limit` flips `True` at ≥ 80% without auto-pruning; (b) measure and report `list_studies()` duration across 20 full studies. | Raise active limit to 501 or auto-drop oldest version when > 2 MB → fails red. |
| **F-G2 (broken chain & corrupt line)** | PR 1, PR 2 | `test_observations_store.py` + `test_observations.py`: tamper with a line's `sha256` or truncate a JSONL line; `GET` still returns valid records with `integrity_ok=False` and exact `integrity_errors`, while `POST`/`PUT`/`DELETE` refuse with HTTP 503 `integrity-error`. | Allow a write to proceed on a broken chain → fails red. |
| **CSRF / Origin & Content-Type guard (r1 F2)** | PR 2 | `test_observations.py`: `POST`/`PUT`/`DELETE` with foreign `Origin: https://evil.example` returns 403 `forbidden-origin`; JSON write with `Content-Type: text/plain` returns 415; picture `PUT` with `Content-Type: text/plain` returns 415. | Omit `Origin` check or accept `text/plain` on JSON/picture write → fails red. |
| **Picture write order, orphans, totals & delete (r1 F4, F5)** | PR 1, PR 2 | `test_observations_store.py` + `test_observations.py`: simulate crash after picture file write before JSONL write → `orphan_picture_count == 1` and file is never auto-deleted; exceeding 8 MB notebook or 2 GB pictures cap returns 409 (with 80% `near_limit` warning); `DELETE /api/observations/{id}` appends `deleted=True` line AND removes private picture bytes from disk (subsequent `GET .../pictures/{id}` returns 404). | Silently delete orphan picture or leave private picture bytes on disk after `DELETE` → fails red. |
| **F-G2 (crash safety: 1,000 saves + kills)** | PR 1 | `test_observations_store.py`: 1,000 random create/update/delete operations with simulated mid-write failure (`os.replace` / write exception injected at random steps, plus subprocess kill test): zero lost committed drawings, zero half-written JSONL lines, SHA-256 chain intact on every reload. | Replace `_atomic_write_bytes` with direct `open("ab")` append truncated mid-line → fails red. |
| **F-G2 (two browsers / CAS conflict)** | PR 1, PR 2 | `test_observations_store.py` + `test_observations.py`: two concurrent writers reading revision `N`; first succeeds (`N+1`), second gets HTTP 409 `revision-conflict` with `current` state and zero silent overwrite. | Skip `check_revision` on `PUT` or `DELETE` → second write silently overwrites and test fails red. |
| **F-G2 (HTML in note shown as text, not HTML)** | PR 2 | `test_observations.py`: save note/drawing with `<script>alert(1)</script>` and `<img onerror=1>`; response is `application/json` with literal text preserved, never `text/html`; picture upload with SVG/HTML payload renamed `.png` is rejected 422; valid PNG served with `Content-Type: image/png` and `X-Content-Type-Options: nosniff`. | Accept SVG by `.png` extension or omit `nosniff` header → fails red. |
| **§2.4 `running_bar_at_save` & server stamps (r1 F3)** | PR 1, PR 2 | `test_observations_store.py` + `test_observations.py`: server fills `running_bar_at_save` (`value`, `high`, `low`, `fetched_at_utc`, `source_id`) only when the last row's mapped cache `source` matches `drawing.source_id` (`hyperliquid-perp`, `gate-spot`, `mexc-spot`, `bigone-spot`, `bitfinex-spot`) and `fetched_at` ≤ 30 min old; returns `None` for `binance-spot`/`kraken-spot`, stale cache (> 30 min), missing cache, or closed bar; client passing `running_bar_at_save` or `created_utc` gets HTTP 422. | Populate Hyperliquid bar onto a `binance-spot` drawing, accept > 30 min stale cache, or accept client-supplied `running_bar_at_save` → fails red. |
| **§2.4 Version chain & immutable history** | PR 1 | `test_observations_store.py`: create → update → delete produces 3 JSONL lines (`rev` 1, 2, 3) with linked `prev_sha256 -> sha256`; default read returns only newest active drawings; deleted drawing stays in JSONL with `deleted=True`. | Mutate line 1 in place on update or erase line on delete → fails red. |
| **§2.4 Shared revision helper** | PR 1 | `test_chart_markers.py` + `test_observations_store.py`: both `chart_markers` and `observations_store` use `api/data/revision_guard.py`; all existing `test_chart_markers.py` & `routers/test_chart_markers.py` tests pass unchanged. | Duplicate `_check_revision` or break `MarkerError` status/code → fails red. |
| **§4.1 Picture limits (8 MB, 8,000 px, magic bytes)** | PR 1, PR 2 | `test_observations_store.py` + `test_observations.py`: valid PNG/JPEG/WebP accepted with exact parsed width/height; 8,001 px header rejected 422; > 8 MB rejected 413; `contains_private=True` default preserved. | Accept 8,001 px PNG or skip WebP dimension check → fails red. |
| **§4.6 `human_prior_cutoff`** | PR 1, PR 2 | `test_observations_store.py`: `human_prior_cutoff == max(observation_created_utc_date, chart_max_date_seen)`; empty `chart_max_date_seen` on picture/note defaults to today UTC. | Use `chart_max_date_seen` alone when earlier than `observation_created_utc` → fails red. |
| **§7.2 Server layout & backup** | PR 1 | `test_linux_layout_guard.py` + `test_data_set.py`: `/var/lib/my_site/observations` is in `layout.FOLDERS` (`_PROD`), not in `data_set.LEFT_OUT`, and `data_root() / "observations"` passes `test_every_folder_of_the_code_is_made`. | Omit `"observations"` from `layout.FOLDERS` → `test_linux_layout_guard.py` fails red. |
| **F-G13 (zero network, guards)** | PR 1, PR 2 | `test_freshness_coverage_guards.py`, `test_perp_label_scope.py`, `test_no_double_data_guard.py`, `test_linux_layout_guard.py`: all green; zero network calls in tests; zero new packages in `api/pyproject.toml`. | Omit `observations.py` from `UTILITY_ROUTERS` → `test_freshness_coverage_guards.py` fails red. |

---

## 4. Storage, Resource Impact (7.9 GB PC), and Rollback

- **Disk:** ≤ 2 MB per drawing study; ≤ 8 MB per picture; append-only JSONL under `<SCREENER_DATA_ROOT>/observations/` (outside Git, backed up automatically by `data_set.py`).
- **Memory & CPU:** Zero background threads or scheduled jobs; pure stdlib + Pydantic v2; zero new Python dependencies; reading one open study loads at most 2 MB in memory.
- **Rollback:** Revert PR 2 and PR 1 cleanly; no existing tables, caches, or pages depend on `observations/`.

---

## 5. Open Outside Questions

None. All storage, validation, and image-header parsing use Python's standard library and existing repo primitives; no external API, new package, or third-party terms are involved in F-2.
