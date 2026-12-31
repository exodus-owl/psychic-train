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
| F5 | Live running bar & RSI | `api/data/cache.py:271` (`read_ohlcv(symbol, timeframe)`) reads `cache/ohlcv/<SYMBOL>/<timeframe>.parquet`; `api/analytics/indicators/rsi.py:22` (`compute_rsi(df, length=14)`) computes Wilder RSI-14. | Server computes `running_bar_at_save` directly from `read_ohlcv` (+ `compute_rsi` for `rsi14`) when the latest bar covers `created_utc`; returns `None` otherwise. Never trusts browser values. |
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
    - `running_bar_at_save: RunningBarSnapshot | None` (`{bar_start_utc: str, value: float, high: float | None, low: float | None}` — server-computed only; `None` if unavailable)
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

- **P4 — Server-computed `running_bar_at_save`:**
  - Accepts an optional injectable `bar_reader` for deterministic tests; default uses `cache.read_ohlcv(instrument, timeframe)` and `api.analytics.indicators.rsi.compute_rsi(df, length=14)`.
  - Bar step: `1d` = 86,400 s (UTC midnight boundary), `1w` = 7 × 86,400 s (Monday 00:00 UTC boundary).
  - Takes the last row in `df` iff `bar_ts <= created_utc < bar_ts + step`. If `target == "price"`, records `{bar_start_utc, value: close, high, low}` (all finite). If `target == "rsi14"`, computes `compute_rsi(df, length=14)` and records `{bar_start_utc, value: last_rsi, high: None, low: None}` if finite. Otherwise returns `None`.
  - Never calls the network and never fails a save if OHLCV cache is missing.

- **P5 — Study limits & 80% warning:**
  - Per study: at most **500** current (non-deleted) drawings AND at most **2,097,152 bytes (2 MB)** for `<study>.jsonl`.
  - Exceeding either limit returns HTTP `409 Conflict` (`code: "study-limit"` or `"study-size-limit"`), leaving the file untouched. Nothing is ever deleted or compacted automatically.
  - Every study read/write response returns `study_bytes`, `max_bytes = 2_097_152`, `active_count`, `max_active = 500`, and `near_limit = (study_bytes >= int(0.8 * 2_097_152)) or (active_count >= 400)`.

- **P6 — Study & notebook revision CAS (F-G2):**
  - Each study has a monotonic `revision: int` equal to the number of lines in `<study>.jsonl` (0 when absent). Every drawing create/update/delete requires `revision: int` matching current; mismatch returns HTTP `409 Conflict` with `code: "revision-conflict"` and `current` study state (newest version of each active drawing).
  - The observations notebook (`observations.jsonl`) uses the exact same `revision` CAS rule.
  - `GET /api/observations/studies/{study}` returns only the **open study** and only the **newest version** of each active drawing (plus optional `?include_history=true` for audit/tests, default `False`).

- **P7 — Pure-Python picture validation (`api/data/observations_store.py`):**
  - Max size: **8,388,608 bytes (8 MB)** (enforced while streaming request body, HTTP 413 on overflow).
  - Magic-byte detection + dimension parsing (pure stdlib `struct`):
    - PNG: `\x89PNG\r\n\x1a\n`, IHDR chunk at bytes 12..24 (`>II` width, height).
    - JPEG: `\xff\xd8`, walk marker segments until SOF0/1/2/3/5/6/7/9/10/11/13/14/15 (`>HH` height, width).
    - WebP: `RIFF` + size + `WEBP`, parse `VP8 ` (lossy keyframe), `VP8L` (lossless 14-bit w/h), or `VP8X` (24-bit w/h).
  - Any other format (SVG, HTML, PDF, GIF, polyglot/truncated header) or `width <= 0`, `height <= 0`, `width > 8000`, `height > 8000` is rejected with HTTP 422 (`invalid-picture`), writing nothing to disk.
  - `GET /api/observations/pictures/{observation_id}` streams the stored file with fixed `Content-Type` from the stored `picture_mime` (never filename), `X-Content-Type-Options: nosniff`, and `Content-Disposition: inline`.

- **P8 — API surface (`api/routers/observations.py`, prefix `/api/observations`):**
  - `GET /api/observations/studies` — list studies (`study`, `revision`, `active_count`, `study_bytes`, `near_limit`, `retrospective_reference`).
  - `GET /api/observations/studies/{study}` — open one study (newest version of each non-deleted drawing + revision + limit metadata).
  - `POST /api/observations/studies/{study}/drawings` — create drawing (CAS `revision`, returns updated study + created `DrawingRecord`).
  - `PUT /api/observations/studies/{study}/drawings/{drawing_id}` — append new version (`rev + 1`, `prev_sha256` linked, CAS `revision`).
  - `DELETE /api/observations/studies/{study}/drawings/{drawing_id}?revision=<int>` — append `deleted=True` version (CAS `revision`).
  - `GET /api/observations` — list observations (newest version of each active observation, optional `?pillar=...&kind=...`).
  - `POST /api/observations` — create `note` or `drawing_study` observation (CAS `revision`).
  - `PUT /api/observations/{observation_id}` — append new version (`rev + 1`, `prev_sha256`, CAS `revision`).
  - `POST /api/observations/pictures` — upload `picture` (`multipart/form-data`: `file` + metadata fields + `revision`, bounded at 8 MB + 16 KB form overhead).
  - `GET /api/observations/pictures/{observation_id}` — serve picture bytes with `nosniff` and fixed `Content-Type`.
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
| **F-G2 (scale & 2 MB cap)** | PR 1 | `test_observations_store.py`: create 500 drawings and 3,000 total versions in one study; assert file size < 2 MB, study opens with 500 active drawings, 501st drawing fails 409 `study-limit`, exceeding 2 MB fails 409 `study-size-limit`, and `near_limit` flips `True` at ≥ 80% without auto-pruning. | Raise active limit to 501 or auto-drop oldest version when > 2 MB → fails red. |
| **F-G2 (crash safety: 1,000 saves + kills)** | PR 1 | `test_observations_store.py`: 1,000 random create/update/delete operations with simulated mid-write failure (`os.replace` / write exception injected at random steps, plus subprocess kill test): zero lost committed drawings, zero half-written JSONL lines, SHA-256 chain intact on every reload. | Replace `_atomic_write_bytes` with direct `open("ab")` append truncated mid-line → fails red. |
| **F-G2 (two browsers / CAS conflict)** | PR 1, PR 2 | `test_observations_store.py` + `test_observations.py`: two concurrent writers reading revision `N`; first succeeds (`N+1`), second gets HTTP 409 `revision-conflict` with `current` state and zero silent overwrite. | Skip `check_revision` on `PUT` or `DELETE` → second write silently overwrites and test fails red. |
| **F-G2 (HTML in note shown as text, not HTML)** | PR 2 | `test_observations.py`: save note/drawing with `<script>alert(1)</script>` and `<img onerror=1>`; response is `application/json` with literal text preserved, never `text/html`; picture upload with SVG/HTML payload renamed `.png` is rejected 422; valid PNG served with `Content-Type: image/png` and `X-Content-Type-Options: nosniff`. | Accept SVG by `.png` extension or omit `nosniff` header → fails red. |
| **§2.4 `running_bar_at_save` & server stamps** | PR 1, PR 2 | `test_observations_store.py` + `test_observations.py`: server fills `running_bar_at_save` (`value`, `high`, `low` for `price`; `value` for `rsi14`) from `read_ohlcv` / `compute_rsi`; returns `None` when cache missing or bar already closed; client attempting to pass `running_bar_at_save` or `created_utc` gets HTTP 422. | Accept client-supplied `running_bar_at_save` or return closed yesterday bar as running → fails red. |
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
