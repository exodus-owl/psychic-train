"""Encrypted store for CoinGecko values (contracts REF 16.3-16.4, owner O-CG-STORE and O-CG-ENC 2026-11-20).

    <CACHE_ROOT>/pair_trading/coingecko/<source_id>/<YYYYMMDDTHHMMSSZ>.bin          one file per fetch (row 1)
    <CACHE_ROOT>/pair_trading/coingecko/<source_id>/<key>/<YYYYMMDDTHHMMSSZ>.bin    newest copy per key (row 4)

Every file is written through a codec, resolved at call time. With `PAIR_TRADING_STORE_KEY` (32 bytes in base64, the server)
that is AES-256-GCM; without it Windows DPAPI in per-user scope (`CryptProtectData` / `CryptUnprotectData` through `ctypes` on
`crypt32.dll`, `CRYPTPROTECT_UI_FORBIDDEN`, no entropy, no `CRYPTPROTECT_LOCAL_MACHINE`), which off Windows refuses with
`OSError`. Plain bytes are never written. A file with `MARK` in front is AES, any other DPAPI, so reading needs no setting.
Tests pass a fake codec (`codec=` or the module default `DEFAULT_CODEC`).

A file's `fetched_at` is its name, so `prune` decides age from the name alone (an undecryptable file included) and
never deletes the newest file. A read that fails to decrypt or parse is `source-unavailable`, reason
`stored CoinGecko file unreadable`, value `None`, never 0; the file stays in place.
"""
from __future__ import annotations

import base64
import binascii
import ctypes
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api.data import cache
from api.models.pair_trading.common import Provenance, Sourced

UNREADABLE = "stored CoinGecko file unreadable"
STALE = "CoinGecko value older than 24 h"
STALE_AFTER = timedelta(hours=24)
PRUNE_AFTER = timedelta(hours=48)
NAME_FMT = "%Y%m%dT%H%M%SZ"
NAME_RE = re.compile(r"^(\d{8}T\d{6}Z)\.bin$")
LABEL = "via CoinGecko"
DEFAULT_CODEC = None                            # None: the real one; tests set a fake codec here or pass `codec=`
KEY_NAME = "PAIR_TRADING_STORE_KEY"
MARK = b"mysiteG1"                              # AES-256-GCM, first form; also authenticated


class DpapiCodec:
    """Windows DPAPI, per user. Raises `OSError` on any failure and off Windows."""
    UI_FORBIDDEN = 0x1

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _call(self, name: str, data: bytes) -> bytes:
        if sys.platform != "win32":
            raise OSError("DPAPI is available only on Windows; CoinGecko values are never stored in clear text")
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = self._Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = self._Blob()
        # Both functions take (pDataIn, description/ppszDataDescr, entropy, reserved, prompt, flags, pDataOut).
        ok = getattr(crypt32, name)(ctypes.byref(blob_in), None, None, None, None, self.UI_FORBIDDEN,
                                    ctypes.byref(blob_out))
        if not ok:
            raise OSError(f"{name} failed (Windows error {ctypes.GetLastError()})")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)

    def encode(self, data: bytes) -> bytes:
        return self._call("CryptProtectData", data)

    def decode(self, data: bytes) -> bytes:
        return self._call("CryptUnprotectData", data)


def key_of(text: str) -> bytes:
    """32 bytes from base64. The message never holds the text."""
    try:
        key = base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != 32:
        raise OSError(f"{KEY_NAME} is not 32 bytes in base64")
    return key


class AesCodec:
    """`MARK`, a new random nonce of 12 bytes, and the text with its tag. Raises `OSError` on any failure."""

    def __init__(self, key: bytes) -> None:
        self._key = key

    def encode(self, data: bytes) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce = os.urandom(12)
        return MARK + nonce + AESGCM(self._key).encrypt(nonce, data, MARK)

    def decode(self, data: bytes) -> bytes:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if not data.startswith(MARK) or len(data) < len(MARK) + 12 + 16:
            raise OSError("not a file of this kind")
        nonce, body = data[len(MARK):len(MARK) + 12], data[len(MARK) + 12:]
        try:
            return AESGCM(self._key).decrypt(nonce, body, MARK)
        except InvalidTag:
            raise OSError("another key, or a changed file") from None


class StoreCodec:
    """The real one: writes by what this machine has, reads by what the file says."""

    @staticmethod
    def _aes() -> AesCodec | None:
        text = os.environ.get(KEY_NAME, "")
        return AesCodec(key_of(text)) if text.strip() else None

    def encode(self, data: bytes) -> bytes:
        return (self._aes() or DpapiCodec()).encode(data)

    def decode(self, data: bytes) -> bytes:
        if not data.startswith(MARK):
            return DpapiCodec().decode(data)
        if (aes := self._aes()) is None:
            raise OSError(f"{KEY_NAME} is not set")
        return aes.decode(data)


def _codec(codec):
    return codec if codec is not None else (DEFAULT_CODEC if DEFAULT_CODEC is not None else StoreCodec())


def root(source_id: str) -> Path:
    return cache.cache_root() / "pair_trading" / "coingecko" / source_id


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(v: str) -> datetime:
    return datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(timezone.utc)


def encode_doc(doc: dict, codec=None) -> bytes:
    return _codec(codec).encode(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _unreadable() -> Sourced:
    return Sourced(value=None, state="source-unavailable", reason=UNREADABLE)


def decode_doc(raw: bytes, codec=None, *, source_id: str = "coingecko") -> Sourced:
    try:
        doc = json.loads(_codec(codec).decode(raw).decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("not an object")
    except (OSError, ValueError, UnicodeDecodeError, TypeError):
        return _unreadable()
    at = doc.get("fetched_at") if isinstance(doc.get("fetched_at"), str) else None
    return Sourced(value=doc, state="ok",
                   prov=Provenance(source_id=source_id, source_label=LABEL, observed_at=at or "unknown",
                                   fetched_at=at))


def _write(folder: Path, doc: dict, fetched_at: datetime, codec) -> Path:
    payload = encode_doc({**doc, "fetched_at": iso(fetched_at)}, codec)   # encrypt before any file is touched
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{fetched_at.astimezone(timezone.utc).strftime(NAME_FMT)}.bin"
    cache._atomic_write_bytes(payload, p)
    return p


def write(source_id: str, doc: dict, *, fetched_at: datetime, codec=None) -> Path:
    """One encrypted file per fetch, named by its `fetched_at` (UTC)."""
    return _write(root(source_id), doc, fetched_at, codec)


def _files(folder: Path) -> list[tuple[datetime, Path]]:
    out = []
    if folder.is_dir():
        for p in folder.iterdir():
            m = NAME_RE.fullmatch(p.name)
            if m and p.is_file():
                out.append((datetime.strptime(m.group(1), NAME_FMT).replace(tzinfo=timezone.utc), p))
    return sorted(out, reverse=True)


def _read(path: Path, codec, source_id: str) -> Sourced:
    try:
        raw = path.read_bytes()
    except OSError:
        return _unreadable()
    return decode_doc(raw, codec, source_id=source_id)


def read(source_id: str, since: datetime, *, codec=None) -> list[tuple[datetime, Sourced]]:
    """Every snapshot fetched at or after `since`, newest first (an unreadable one included, as such)."""
    return [(at, _read(p, codec, source_id)) for at, p in _files(root(source_id)) if at >= since]


def newest(source_id: str, *, codec=None) -> tuple[datetime, Sourced] | None:
    files = _files(root(source_id))
    return (files[0][0], _read(files[0][1], codec, source_id)) if files else None


def prune(source_id: str, *, max_age: timedelta = PRUNE_AFTER, now: datetime) -> int:
    """Delete files whose `fetched_at` (from the name) is more than `max_age` before `now`; never the newest."""
    n = 0
    for at, p in _files(root(source_id))[1:]:
        if now - at > max_age:
            p.unlink()
            n += 1
    return n


def replace_newest(source_id: str, key: str, doc: dict, *, fetched_at: datetime, codec=None) -> Path:
    """Newest copy only (row 4): write the new file, then remove every other copy of that key."""
    folder = root(source_id) / key
    p = _write(folder, doc, fetched_at, codec)
    for _, other in _files(folder):
        if other != p:
            other.unlink()
    return p


def key_files(source_id: str, key: str) -> list[Path]:
    return [p for _, p in _files(root(source_id) / key)]


def newest_key(source_id: str, key: str, *, codec=None) -> tuple[datetime, Sourced] | None:
    files = _files(root(source_id) / key)
    return (files[0][0], _read(files[0][1], codec, source_id)) if files else None


def keys(source_id: str) -> list[str]:
    base = root(source_id)
    return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []


def age_state(prov: dict, now: datetime) -> tuple[str, str]:
    """`ok` up to and including 24 h, `stale` beyond (strict, full precision). Dated history is never stale."""
    if prov.get("kind") == "dated-history":
        return "ok", ""
    basis = prov.get("observed_at") or prov.get("fetched_at")
    if not basis:
        return "stale", STALE
    return ("stale", STALE) if now - parse_time(basis) > STALE_AFTER else ("ok", "")
