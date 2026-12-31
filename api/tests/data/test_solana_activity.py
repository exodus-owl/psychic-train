"""Solana's day: the program that counts a block (run in Node, on blocks made up here), and the day that is put together from the parts."""
from __future__ import annotations

import base64
from concurrent import futures
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import httpx
import pytest

from api.data import cache, solana_activity as solana
from api.data.solana_activity import DayProblem, Provider, ProviderProblem, message, number

DAY = date(2026, 12, 30)
LO = 1_798_588_800                                                   # its midnight
HI = LO + 86_400

# ---------------------------------------------------------------- the program

RUN = """
const fs = require('fs'); const blocks = JSON.parse(fs.readFileSync(0, 'utf8')); const out = [];
(async () => {
  let mem, said = null;
  const text = (p, n) => Buffer.from(mem.buffer, p, n).toString();
  const { instance } = await WebAssembly.instantiate(fs.readFileSync(process.argv[1]), { env: {
    output: (p, n) => { said = { ok: Buffer.from(new Uint8Array(mem.buffer, p, n)).toString('base64') }; },
    register_panic: (p, n) => { said = { error: text(p, n) }; } } });
  mem = instance.exports.memory;
  for (const b of blocks) {
    const raw = Buffer.from(b, 'base64'); said = null; let at = instance.exports.alloc(raw.length);
    new Uint8Array(mem.buffer, at, raw.length).set(raw);
    try { instance.exports.map_payers(at, raw.length); instance.exports.dealloc(at, raw.length); } catch (e) { said = said || { error: String(e) }; }
    out.push(said);
  }
  console.log(JSON.stringify(out));
})();
"""


def key(text: str) -> bytes:
    n = 0
    for c in text:
        n = n * 58 + "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz".index(c)
    return n.to_bytes(32, "big")


VOTE, BUDGET, OTHER = key("Vote111111111111111111111111111111111111111"), key("ComputeBudget111111111111111111111111111111"), b"\x07" * 32


def tx(payer: bytes | None, *programs: bytes, failed: bool = False) -> bytes:
    keys = [payer, *programs] if payer is not None else []
    body = b"".join(message(2, k) for k in keys) + b"".join(message(4, number(1, i + 1)) for i in range(len(programs)))
    return message(4, message(1, message(1, b"\x01" * 64) + message(2, body)) + message(2, message(1, b"\x08") if failed else b""))


def run(*made: bytes) -> list[dict]:
    node = shutil.which("node")
    if node is None:
        assert not os.environ.get("CI"), "the runners have Node; without it nobody tests the program"
        pytest.skip("no Node here")
    got = subprocess.run([node, "-e", RUN, str(solana.HERE / "payers.wasm")], input=json.dumps([base64.b64encode(b).decode() for b in made]),
                         capture_output=True, text=True, timeout=60, check=True)
    return [r if "error" in r else {no: v for no, v in solana.fields(base64.b64decode(r["ok"])).items()} for r in json.loads(got.stdout)]


def block(*txs: bytes, parent: int = 99) -> bytes:
    return message(1, "hash") + number(3, parent) + b"".join(txs)


def payers(n: int) -> list[bytes]:
    return [hashlib.sha256(b"payer %d" % i).digest() for i in range(n)]


def in_sample(payer: bytes) -> bool:
    return hashlib.sha256(payer).digest()[5] >> 4 == 0


def test_votes_stay_out_and_failed_ones_count():
    a, b = [p for p in payers(200) if in_sample(p)][:2]
    got, = run(block(tx(a, OTHER), tx(a, OTHER, failed=True), tx(b, VOTE), tx(b, BUDGET, VOTE), tx(b, VOTE, OTHER), tx(a, BUDGET), parent=123_456_789))
    assert [got[no] for no in (2, 3, 4, 5)] == [[4], [1], [2], [123_456_789]]
    assert got[1] == [hashlib.sha256(a).digest()[:5] + hashlib.sha256(b).digest()[:5]]                 # each once


def test_the_sample_is_one_in_sixteen_and_always_the_same():
    everyone = payers(100_000)
    parts = run(*[block(*(tx(p, OTHER) for p in everyone[i:i + 5_000])) for i in range(0, 100_000, 5_000)] * 2)
    kept = [b"".join(p[1]) for p in parts]
    assert sum(p[2][0] for p in parts[:20]) == 100_000 and kept[:20] == kept[20:]
    assert b"".join(kept[:20]) == b"".join(hashlib.sha256(p).digest()[:5] for p in everyone if in_sample(p))
    assert 6_000 <= len(b"".join(kept[:20])) // 5 <= 6_500


@pytest.mark.parametrize("bad, why", [
    (block(tx(None)), "transaction without fee payer"), (tx(b"\x05" * 32, OTHER), "block without a parent"), (block() + b"\x22\x7f", "block ends inside a field"),
])
def test_a_block_that_is_not_understood_stops_the_program(bad, why):
    assert run(bad) == [{"error": why}]


def test_the_file_that_is_sent_is_the_one_that_was_tested(tmp_path, monkeypatch):
    assert solana.program()[:4] == b"\0asm"
    for name in ("payers.wasm", "payers.sha256"):
        shutil.copy(solana.HERE / name, tmp_path)
    with (tmp_path / "payers.wasm").open("ab") as file:
        file.write(b"\0")
    monkeypatch.setattr(solana, "HERE", tmp_path)
    with pytest.raises(ProviderProblem, match="^program"):
        solana.program()


def test_nothing_of_solana_runs_on_github():
    words = ("solana", "substreams", "pinax", "streamingfast", "ziglang")
    flows = sorted((Path(__file__).parents[3] / ".github").rglob("*.*"))
    assert flows and not [(f.name, w) for f in flows if f.is_file() for w in words if w in f.read_text(encoding="utf-8").lower()]


# ---------------------------------------------------------------- the day

START, END = 1_000_000, 1_060_000                                    # three parts
PER = 1_000                                                          # a block every so many slots; the others are empty
FIRST, SECOND = Provider("first", "First", "first:443", "KEY_1"), Provider("second", "Second", "second:443", "KEY_2")
KEYS = {"KEY_1": "secret-of-the-first", "KEY_2": "secret-of-the-second"}


def answer(slot: int, seconds: int, *, parent: int | None = None, who: tuple[int, ...] = (1, 2)) -> bytes:
    """One answer of the provider: a block with some payers, 10 transactions, 3 failed, 5 votes."""
    counts = message(1, b"".join(w.to_bytes(5, "little") for w in who)) + number(2, 10) + number(3, 3) + number(4, 5) + number(5, slot - PER if parent is None else parent)
    data = message(1, message(1, "map_payers") + message(2, message(1, "type") + message(2, counts))) + message(2, message(1, "id") + number(2, slot) + message(3, number(1, seconds)))
    return message(2, number(6, 7)) + message(3, data)


def chain() -> dict[int, bytes]:
    """60 blocks: the first two lie before the day and the last two after it. Every block has one payer of its own and payer 1."""
    slots = range(START, END, PER)
    return {s: answer(s, LO - 1_000 + 500 * i if i < 2 else HI + i if i >= 58 else LO + 1_000 * (i - 2), who=(1, 1_000 + i)) for i, s in enumerate(slots)}


class Fake:
    """A provider that gives the blocks of `chain`, or raises what `goes` says for a provider and a first slot."""

    def __init__(self, made: dict[int, bytes], goes: dict | None = None) -> None:
        self.made, self.goes, self.asked = made, goes or {}, []

    def __call__(self, provider, key, start, count):
        assert key == KEYS[provider.key_env]
        self.asked.append((provider.id, start))
        wrong = self.goes.get((provider.id, start)) or self.goes.get(provider.id)
        if isinstance(wrong, list):
            wrong = wrong.pop(0) if wrong else None
        yield message(1, number(2, start))                           # the greeting
        for slot in range(start, start + count):
            if wrong and slot == start + 5 * PER:
                raise wrong
            if slot in self.made:
                yield self.made[slot]


@pytest.fixture
def day(isolated_cache, monkeypatch):
    monkeypatch.setattr(solana, "slots_of", lambda d, node: (START, END))

    def count(fake: Fake, **how):
        return solana.count_day(DAY, None, KEYS, providers=[FIRST, SECOND], asked=fake, sleep=lambda s: None, **how)
    return count


def test_a_whole_day(day):
    fake = Fake(chain())
    got = day(fake)
    assert (got.transactions, got.failed, got.votes, got.blocks) == (560, 168, 280, 56)
    assert got.active_addresses == 16 * 57                           # one of all blocks, and 56 of one block each
    assert got.read == {"first": 60} and got.received == sum(map(len, fake.made.values()))
    assert sorted(p.name for p in solana.folder(DAY).iterdir()) == ["1000000.npz", "1020000.npz", "1040000.npz", "slots.json"]
    solana.forget(DAY)
    assert not solana.folder(DAY).exists()


@pytest.mark.parametrize("change, why", [
    (lambda c: c.pop(START + 30 * PER), "chain-broken"),             # inside a part
    (lambda c: c.pop(START + 20 * PER), "chain-broken"),             # the first one of a part
    (lambda c: c.pop(START + 19 * PER), "chain-broken"),             # the last one of a part
    (lambda c: [c.pop(START + i * PER) for i in range(20, 40)], "chain-broken"),                         # a whole part
    (lambda c: c.update({START + 5 * PER + 1: c[START + 5 * PER]}), "chain-broken"),                     # one twice
    (lambda c: [c.pop(START + i * PER) for i in (0, 1)], "begin-not-seen"),
    (lambda c: [c.pop(START + i * PER) for i in (58, 59)], "end-not-seen"),
    (lambda c: c.clear(), "begin-not-seen"),
])
def test_a_day_that_is_not_whole_is_not_given_and_begins_anew(day, change, why):
    made = chain()
    change(made)
    with pytest.raises(DayProblem, match=why):
        day(Fake(made))
    assert day(Fake(chain())).blocks == 56


def test_a_part_without_any_block_breaks_nothing(day):
    """The chain stood still for 20,000 slots: the next block names the last one before it."""
    made = chain()
    for i in range(20, 40):
        del made[START + i * PER]
    made[START + 40 * PER] = answer(START + 40 * PER, LO + 38_000, parent=START + 19 * PER, who=(1, 1_040))
    assert day(Fake(made)).blocks == 36


def test_a_run_that_breaks_off_goes_on_with_the_next_part(day):
    broken = Fake(chain(), {START + 40_000: ProviderProblem("silent"), ("first", START + 40_000): ProviderProblem("silent"), ("second", START + 40_000): ProviderProblem("silent")})
    with pytest.raises(DayProblem, match="second: silent"):
        day(broken)
    again = Fake(chain())
    assert day(again).blocks == 56 and again.asked == [("first", START + 40_000)]


def test_a_free_part_that_is_used_up_goes_on_at_the_second_provider(day):
    fake = Fake(chain(), {("first", START + 20_000): ProviderProblem("used-up", "RESOURCE_EXHAUSTED")})
    got = day(fake)
    assert fake.asked == [("first", START), ("first", START + 20_000), ("second", START + 20_000), ("second", START + 40_000)]
    assert got.blocks == 56 and got.read == {"first": 20, "second": 40}


def test_a_provider_that_is_away_for_a_moment_is_asked_again(day):
    fake = Fake(chain(), {"first": [ProviderProblem("silent")] * 4})
    assert day(fake).read == {"first": 60} and len(fake.asked) == 7
    solana.forget(DAY)
    assert day(Fake(chain(), {"first": [ProviderProblem("silent")] * 5})).read == {"second": 60}


@pytest.mark.parametrize("code", ["key", "program"])
def test_a_wrong_key_or_program_stops_the_day_and_says_so(day, code):
    fake = Fake(chain(), {"first": ProviderProblem(code, "what it said")})
    with pytest.raises(DayProblem, match=f"first: {code}: what it said"):
        day(fake)
    assert len(fake.asked) == 1


def test_without_a_key_nobody_is_asked(isolated_cache):
    with pytest.raises(DayProblem, match="no-key"):
        solana.count_day(DAY, None, {}, providers=[FIRST])


# ---------------------------------------------------------------- the first and the last slot

def node(first_s: int, *, head: int = 9_000_000, empty: frozenset = frozenset()) -> solana.Node:
    """Slot 0 at `first_s`, and then five slots in two seconds."""
    def official(req: httpx.Request) -> httpx.Response:
        ask = json.loads(req.content)
        if ask["method"] == "getSlot":
            return httpx.Response(200, json={"result": head})
        slot = ask["params"][0]
        return httpx.Response(200, json={"error": {"code": -32009}} if slot in empty else {"result": first_s + slot * 2 // 5})
    return solana.Node(httpx.Client(transport=httpx.MockTransport(official)), sleep=lambda s: None)


def test_the_slots_of_a_day_reach_past_both_midnights():
    at = LO - 8_000_000 * 2 // 5                                     # slot 8,000,000 is the first of the day, 8,216,000 the first after it
    first, end = solana.slots_of(DAY, node(at))
    assert first <= 7_999_999 and 8_216_000 < end and first % 1_000 == end % 1_000 == 0 and end - first <= 216_000 + 3_000
    assert solana.slots_of(DAY, node(at, empty=frozenset(range(8_000_000, 8_000_050)))) [0] <= 7_999_999
    with pytest.raises(DayProblem, match="day-not-over"):
        solana.slots_of(DAY, node(at, head=8_216_500))
    with pytest.raises(DayProblem, match="day-too-long-ago"):
        solana.slots_of(DAY, node(at, head=11_500_000))


def test_an_official_node_that_is_silent_is_named():
    silent = solana.Node(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))), sleep=lambda s: None)
    with pytest.raises(DayProblem, match="official-node-silent"):
        silent.newest()


# ---------------------------------------------------------------- a real line, to a server on this machine

def _serve(behaviour):
    import grpc
    server = grpc.server(futures.ThreadPoolExecutor(1))
    seen = []

    def stream(raw, context):
        seen.append((raw, dict(context.invocation_metadata()).get("x-api-key")))
        yield from behaviour(context)

    class Any(grpc.GenericRpcHandler):
        def service(self, call):
            return grpc.unary_stream_rpc_method_handler(stream) if call.method == "/sf.substreams.rpc.v2.Stream/Blocks" else None

    server.add_generic_rpc_handlers((Any(),))
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    return server, Provider("here", "Here", f"127.0.0.1:{port}", "KEY_1"), seen


def test_the_request_and_the_answers_over_a_real_line():
    import grpc
    server, here, seen = _serve(lambda context: iter([message(1, b""), answer(START, LO), answer(START + PER, LO + 1)]))
    try:
        got = list(solana.blocks(solana.ask(here, "secret-of-the-first", START, 2_000, channel=grpc.insecure_channel), solana.hider("x")))
    finally:
        server.stop(None)
    assert [(b.slot, b.parent, b.seconds, b.hashes.tolist(), b.votes) for b in got] == [(START, START - PER, LO, [1, 2], 5), (START + PER, START, LO + 1, [1, 2], 5)]
    raw, key_sent = seen[0]
    sent = solana.fields(raw)
    assert key_sent == "secret-of-the-first" and [sent[n] for n in (1, 3, 4, 5, 6, 12)] == [[START], [START + 2_000], [1], [1], [b"map_payers"], [2_000]]
    assert solana.fields(solana.fields(sent[7][0])[2][0])[2] == [solana.program()]


@pytest.mark.parametrize("status, code", [("RESOURCE_EXHAUSTED", "used-up"), ("UNAUTHENTICATED", "key"), ("PERMISSION_DENIED", "key"), ("INVALID_ARGUMENT", "program"),
                                          ("UNAVAILABLE", "silent")])
def test_what_a_provider_says_becomes_one_of_four_words_and_never_the_key(status, code):
    import grpc
    server, here, _ = _serve(lambda context: context.abort(grpc.StatusCode[status], "no for secret-of-the-first, abcd****wxyz"))
    try:
        with pytest.raises(ProviderProblem) as e:
            list(solana.ask(here, "secret-of-the-first", START, 1_000, channel=grpc.insecure_channel))
    finally:
        server.stop(None)
    assert e.value.code == code and status in str(e.value) and "<hidden>" in str(e.value)
    whole = "".join(repr(x) + str(x) for x in (e.value, e.value.__cause__, e.value.__context__))
    assert "secret-of" not in whole and "wxyz" not in whole


def test_a_program_that_stops_is_told_in_its_own_words():
    fatal = message(5, message(2, "map_payers: transaction without fee payer; key secret-of-the-first"))
    with pytest.raises(ProviderProblem, match="^program: .*without fee payer; key <hidden>"):
        list(solana.blocks([fatal], solana.hider("secret-of-the-first")))


def test_no_key_is_in_a_file_that_is_kept(day):
    day(Fake(chain()))
    assert not [p for p in cache.cache_root().rglob("*") if p.is_file() and b"secret" in p.read_bytes()]


def test_the_site_does_not_load_the_line_to_the_providers():
    code = "import sys, api.data.solana_activity; print('grpc' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[3], capture_output=True, text=True, check=True).stdout.strip() == "False"


def test_messages_there_and_back():
    raw = number(1, 300) + message(2, b"x" * 200) + b"\x19" + b"\0" * 8 + b"\x25" + b"\0" * 4 + number(16, 2 ** 40)
    assert dict(solana.fields(raw)) == {1: [300], 2: [b"x" * 200], 16: [2 ** 40]}
    for bad in (b"\x12\x05abc", b"\x0b"):
        with pytest.raises(ValueError):
            solana.fields(bad)
