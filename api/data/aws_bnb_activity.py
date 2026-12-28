"""BNB Chain daily activity, counted from Amazon's public blockchain dataset (AWS Open Data). No account, no key.

Two Parquet files per UTC day, from 2020-08-29, written around 04:03 UTC the next day (seen 26-12-26):
    https://aws-public-blockchain.s3.us-east-2.amazonaws.com/v1.1/bnb/{blocks,transactions}/date=YYYY-MM-DD/{...}.parquet

Transactions of a day are the sum of `transaction_count` over its blocks, about 0.3 MB. That sum must equal the number of rows
the transactions file states, and no block may be missing, so a day that is not whole is refused instead of counted low.
Active addresses need the sender column of the transactions file, about 300 MB for a day of 17 million transactions; a file is
up to 8 GB and only the byte ranges that are needed are downloaded. The files hold no success flag, so failed transactions
count too, on every day alike.

Read with pyarrow over HTTP ranges and not with DuckDB: that would need its `httpfs` extension, and the site installs no
extension while it runs (D-39).
"""
from __future__ import annotations

import io
import struct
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
FILE_URL = "https://aws-public-blockchain.s3.us-east-2.amazonaws.com/v1.1/bnb/{kind}/date={day}/{kind}.parquet"
ATTRIBUTION = "Source: AWS Public Blockchain Data, BNB Chain dataset, https://registry.opendata.aws/aws-public-blockchain/."
SENDER, TIME = "from_address", "block_timestamp"
EDGE_SLACK_S = 300  # a block comes every few seconds, so a whole day starts and ends within this of midnight
DAY_S = 86_400
INDEX_HEAD = 16_384  # the number of rows stands within this much of the start of a file's index
BUSY_DAY = 100_000  # below it (the chain's first days had a few hundred) a long pause between transactions is normal
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
DOWNLOADS = 8  # at once; an older file has its column in many small pieces


class DayProblem(Exception):
    """This day has no usable file; `str()` is the reason."""


@dataclass(frozen=True)
class DayBlocks:
    """The blocks of one whole day."""
    first: int
    last: int
    transactions: int
    etag: str | None                     # of the blocks file; another one later means the file was rewritten


@dataclass(frozen=True)
class DayCount:
    transactions: int
    active_addresses: int


class _RangeFile(io.RawIOBase):
    """A remote file that downloads only what is read."""

    def __init__(self, client: httpx.Client, url: str, count: Callable[[int], None] = lambda _: None) -> None:
        super().__init__()
        self._client, self._url, self._at, self._count = client, url, 0, count
        self.piece: tuple[int, bytes] = (0, b"")  # bytes that are here already, and where they start
        head = client.head(url)
        if head.status_code == 404:
            raise DayProblem("not-published")
        head.raise_for_status()
        self.size, self.etag = int(head.headers["content-length"]), head.headers.get("etag")

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._at

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._at = offset + {io.SEEK_SET: 0, io.SEEK_CUR: self._at, io.SEEK_END: self.size}[whence]
        return self._at

    def read(self, size: int = -1) -> bytes:
        end = self.size if size is None or size < 0 else min(self._at + size, self.size)
        start, self._at = self._at, max(self._at, end)
        if end <= start:
            return b""
        at, here = self.piece
        if at <= start and end <= at + len(here):
            return here[start - at:end - at]
        return self.download(start, end)

    def download(self, start: int, end: int) -> bytes:
        headers = {"Range": f"bytes={start}-{end - 1}", **({"If-Match": self.etag} if self.etag else {})}
        got = self._client.get(self._url, headers=headers)
        got.raise_for_status()
        self._count(len(got.content))
        if got.status_code != 206 or len(got.content) != end - start:
            raise DayProblem("read-failed: short answer")
        return got.content


class DayReader:
    """Reads whole days; raises DayProblem for a day that is not. `received` counts the bytes downloaded."""

    def __init__(self, client: httpx.Client) -> None:
        self._client, self.received = client, 0

    def _open(self, kind: str, day: date) -> _RangeFile:
        def count(n: int) -> None:
            self.received += n
        return _RangeFile(self._client, FILE_URL.format(kind=kind, day=day.isoformat()), count)

    def blocks(self, day: date) -> DayBlocks:
        with _named_problems(), self._open("blocks", day) as remote:
            file = pq.ParquetFile(remote)
            numbers, times = _range(file.metadata, "number"), _range(file.metadata, "timestamp")
            _check_inside(day, times)
            if numbers[1] - numbers[0] + 1 != file.metadata.num_rows:
                raise DayProblem("blocks-missing-or-double")
            start = _midnight(day)
            # No block near midnight: either the file was cut off or the chain stood still (6 October 2022, 22:13 to 05:31).
            # The neighbour's block numbers tell which.
            if times[0] > start + EDGE_SLACK_S and day != FIRST_DAY and self._edge(day - timedelta(days=1), last=True) + 1 != numbers[0]:
                raise DayProblem("day-not-complete")
            if times[1] < start + DAY_S - EDGE_SLACK_S and self._edge(day + timedelta(days=1), last=False) != numbers[1] + 1:
                raise DayProblem("day-not-complete")
            counts = file.read(columns=["transaction_count"]).column(0)
            if counts.null_count or pc.min(counts).as_py() < 0:
                raise DayProblem("transaction-count-missing")
            total, etag = pc.sum(counts).as_py(), remote.etag
        with _named_problems(), self._open("transactions", day) as remote:
            rows = _stated_rows(remote)
        if rows != total:
            raise DayProblem(f"files-disagree: blocks {total}, transactions {rows}")
        return DayBlocks(numbers[0], numbers[1], total, etag)

    def _edge(self, day: date, *, last: bool) -> int:
        with self._open("blocks", day) as remote:
            return _range(pq.ParquetFile(remote).metadata, "number")[last]

    def count(self, day: date) -> DayCount:
        with _named_problems(), self._open("transactions", day) as remote:
            file = pq.ParquetFile(remote, read_dictionary=[SENDER])
            meta = file.metadata
            times = _range(meta, TIME)
            _check_inside(day, times)
            if meta.num_rows >= BUSY_DAY and times[1] < _midnight(day) + DAY_S - EDGE_SLACK_S:
                raise DayProblem("day-not-complete")
            return DayCount(meta.num_rows, _senders(remote, file))


@contextmanager
def open_reader(client: httpx.Client | None = None) -> Iterator[DayReader]:
    """One client for all days."""
    with client or httpx.Client(timeout=TIMEOUT, transport=httpx.HTTPTransport(retries=2)) as c:
        yield DayReader(c)


@contextmanager
def _named_problems() -> Iterator[None]:
    try:
        yield
    except (httpx.HTTPError, pa.ArrowException, OSError, KeyError, struct.error, IndexError) as exc:
        raise DayProblem(f"read-failed: {type(exc).__name__}") from exc


def _midnight(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def _range(meta: pq.FileMetaData, name: str) -> tuple[int, int]:
    """Lowest and highest value of a column that has no empty value, from the file's index."""
    if meta.num_rows == 0:
        raise DayProblem("empty-file")
    column = meta.schema.names.index(name) if name in meta.schema.names else None
    if column is None:
        raise DayProblem(f"no-column: {name}")
    stats = [meta.row_group(g).column(column).statistics for g in range(meta.num_row_groups)]
    if not all(s is not None and s.has_min_max and s.has_null_count and s.null_count == 0 for s in stats):
        raise DayProblem(f"no-range-in-index: {name}")
    return min(s.min for s in stats), max(s.max for s in stats)


def _check_inside(day: date, times: tuple[int, int]) -> None:
    if times[0] < _midnight(day) or times[1] >= _midnight(day) + DAY_S:
        raise DayProblem("other-day-in-file")


def _stated_rows(remote: _RangeFile) -> int:
    """The number of rows a Parquet file states, without its whole index (up to 48 MB here): field 3 of `FileMetaData`, after
    the version and the schema, in Thrift's compact form."""
    if remote.size < 12:
        raise DayProblem("empty-file")
    tail = remote.download(remote.size - 8, remote.size)
    length = struct.unpack("<I", tail[:4])[0]
    start = remote.size - 8 - length
    if tail[4:] != b"PAR1" or start < 4:
        raise DayProblem("no-parquet-index")
    return _Compact(remote.download(start, start + min(length, INDEX_HEAD))).integer_field(3)


class _Compact:
    """As much of Thrift's compact protocol as it takes to walk over the fields before the one that is asked."""

    def __init__(self, data: bytes) -> None:
        self._data, self._at = data, 0

    def _byte(self) -> int:
        self._at += 1
        return self._data[self._at - 1]

    def _varint(self) -> int:
        value = shift = 0
        while True:
            b = self._byte()
            value |= (b & 0x7F) << shift
            if not b & 0x80:
                return value
            shift += 7

    def _zigzag(self) -> int:
        n = self._varint()
        return (n >> 1) ^ -(n & 1)

    def _field(self, last: int) -> tuple[int, int]:
        """(id, type); type 0 ends a struct."""
        head = self._byte()
        if head == 0:
            return last, 0
        return (last + (head >> 4) if head >> 4 else self._zigzag()), head & 0x0F

    def _skip(self, kind: int, *, element: bool = False) -> None:
        if kind in (1, 2):                                       # a boolean is its own type, but a byte inside a list
            self._at += element
        elif kind == 3:
            self._at += 1
        elif kind in (4, 5, 6):
            self._varint()
        elif kind == 7:
            self._at += 8
        elif kind == 8:
            length = self._varint()                              # moves `_at` itself, so not inside the `+=`
            self._at += length
        elif kind in (9, 10):
            head = self._byte()
            size = head >> 4 if head >> 4 != 15 else self._varint()
            for _ in range(size):
                self._skip(head & 0x0F, element=True)
        elif kind == 12:
            field, inner = self._field(0)
            while inner:
                self._skip(inner)
                field, inner = self._field(field)
        else:
            raise DayProblem("no-parquet-index")

    def integer_field(self, wanted: int) -> int:
        field, kind = self._field(0)
        while kind and field < wanted:
            self._skip(kind)
            field, kind = self._field(field)
        if field != wanted or kind != 6:
            raise DayProblem("no-row-count")
        return self._zigzag()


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

