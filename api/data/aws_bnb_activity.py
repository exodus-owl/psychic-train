"""BNB Chain daily activity, counted from Amazon's public blockchain dataset (AWS Open Data). No account, no key.

One Parquet file per UTC day, from 2020-08-29, written around 04:03 UTC the next day (seen 26-12-26):
    https://aws-public-blockchain.s3.us-east-2.amazonaws.com/v1.1/bnb/transactions/date=YYYY-MM-DD/transactions.parquet

A file is up to 8 GB, but only the byte ranges that are needed are downloaded: the sender column is about 300 MB for a day of 17
million transactions. The number of transactions and the first and last time stand in the file's footer. The files hold no
success flag, so failed transactions count too, on every day alike.

Read with pyarrow over HTTP ranges and not with DuckDB: that would need its `httpfs` extension, and the site installs no
extension while it runs (D-39).
"""
from __future__ import annotations

import io
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

FIRST_DAY = date(2020, 8, 29)
FILE_URL = "https://aws-public-blockchain.s3.us-east-2.amazonaws.com/v1.1/bnb/transactions/date={day}/transactions.parquet"
ATTRIBUTION = "Source: AWS Public Blockchain Data, BNB Chain dataset, https://registry.opendata.aws/aws-public-blockchain/."
SENDER, TIME = "from_address", "block_timestamp"
END_OF_DAY_SLACK = timedelta(minutes=5)
BUSY_DAY = 100_000  # below it (the chain's first days had a few hundred) a long pause before midnight is normal
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
DOWNLOADS = 8  # at once; an older file has its column in many small pieces


class DayProblem(Exception):
    """This day has no usable file; `str()` is the reason."""


@dataclass(frozen=True)
class DayCount:
    transactions: int
    active_addresses: int | None = None  # None: only the footer was read


Reader = Callable[[date, bool], DayCount]


class _RangeFile(io.RawIOBase):
    """A remote file that downloads only what is read."""

    def __init__(self, client: httpx.Client, url: str) -> None:
        super().__init__()
        self._client, self._url, self._at = client, url, 0
        self.piece: tuple[int, bytes] = (0, b"")  # bytes that are here already, and where they start
        head = client.head(url)
        if head.status_code == 404:
            raise DayProblem("not-published")
        head.raise_for_status()
        self._size, self._etag = int(head.headers["content-length"]), head.headers.get("etag")

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._at

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._at = offset + {io.SEEK_SET: 0, io.SEEK_CUR: self._at, io.SEEK_END: self._size}[whence]
        return self._at

    def read(self, size: int = -1) -> bytes:
        end = self._size if size is None or size < 0 else min(self._at + size, self._size)
        start, self._at = self._at, max(self._at, end)
        if end <= start:
            return b""
        at, here = self.piece
        if at <= start and end <= at + len(here):
            return here[start - at:end - at]
        return self.download(start, end)

    def download(self, start: int, end: int) -> bytes:
        headers = {"Range": f"bytes={start}-{end - 1}", **({"If-Match": self._etag} if self._etag else {})}
        got = self._client.get(self._url, headers=headers)
        got.raise_for_status()
        if got.status_code != 206 or len(got.content) != end - start:
            raise DayProblem("read-failed: short answer")
        return got.content


@contextmanager
def open_reader(client: httpx.Client | None = None) -> Iterator[Reader]:
    """`read(day, with_addresses)`; raises DayProblem. One client for all days."""
    with client or httpx.Client(timeout=TIMEOUT, transport=httpx.HTTPTransport(retries=2)) as c:
        yield lambda day, with_addresses: _read(c, day, with_addresses)


def _read(client: httpx.Client, day: date, with_addresses: bool) -> DayCount:
    try:
        with _RangeFile(client, FILE_URL.format(day=day.isoformat())) as remote:
            file = pq.ParquetFile(remote, read_dictionary=[SENDER])
            if file.metadata.num_rows == 0:
                raise DayProblem("empty-file")
            _check_whole_day(day, file.metadata)
            return DayCount(file.metadata.num_rows, _senders(remote, file) if with_addresses else None)
    except (httpx.HTTPError, pa.ArrowException, OSError, KeyError) as exc:
        raise DayProblem(f"read-failed: {type(exc).__name__}") from exc


def _pieces(remote: _RangeFile, meta: pq.FileMetaData) -> Iterator[tuple[int, bytes]]:
    """The sender column of each row group, in order, with a few downloads running ahead."""
    column = meta.schema.names.index(SENDER)
    todo: list[tuple[int, int]] = []
    for group in range(meta.num_row_groups):
        c = meta.row_group(group).column(column)
        start = min(o for o in (c.dictionary_page_offset, c.data_page_offset) if o)
        todo.append((start, start + c.total_compressed_size))
    ahead: deque[tuple[int, Future[bytes]]] = deque()
    pool = ThreadPoolExecutor(DOWNLOADS)
    try:
        for start, end in todo[:DOWNLOADS]:
            ahead.append((start, pool.submit(remote.download, start, end)))
        for later in range(DOWNLOADS, len(todo) + DOWNLOADS):
            if not ahead:
                return
            start, piece = ahead.popleft()
            yield start, piece.result()
            if later < len(todo):
                ahead.append((todo[later][0], pool.submit(remote.download, *todo[later])))
    finally:
        pool.shutdown(cancel_futures=True)


def _senders(remote: _RangeFile, file: pq.ParquetFile) -> int:
    """One row group at a time, so memory holds the distinct addresses and a few pieces of the column."""
    seen: set[bytes] = set()
    for group, remote.piece in enumerate(_pieces(remote, file.metadata)):
        for chunk in file.read_row_group(group, columns=[SENDER]).column(SENDER).chunks:
            values = chunk.dictionary.take(pc.unique(chunk.indices).drop_null()) if pa.types.is_dictionary(chunk.type) else chunk
            seen.update(bytes.fromhex(a[2:]) for a in pc.unique(values).drop_null().to_pylist())
    return len(seen)


def _check_whole_day(day: date, meta: pq.FileMetaData) -> None:
    column = meta.schema.names.index(TIME)
    stats = [meta.row_group(g).column(column).statistics for g in range(meta.num_row_groups)]
    if not all(s is not None and s.has_min_max for s in stats):
        raise DayProblem("no-times-in-footer")
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    first, last = min(s.min for s in stats), max(s.max for s in stats)
    if first < start.timestamp() or last >= (start + timedelta(days=1)).timestamp():
        raise DayProblem("other-day-in-file")
    if meta.num_rows >= BUSY_DAY and last < (start + timedelta(days=1) - END_OF_DAY_SLACK).timestamp():
        raise DayProblem("day-not-complete")
