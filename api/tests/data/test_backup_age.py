"""The age of the last fetched backup, from the watcher to the daily message (plan S3, tests 11 and 14)."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from api.data import backup_age as ba
from api.data.supervisor_store import SupervisorStore
from api.data.telegram_notifier import TelegramNotifier

NOW = dt.datetime(2027, 1, 20, 7, tzinfo=dt.timezone.utc)


def write(home, made=None, fetched=None):
    (home / "ack").mkdir(parents=True, exist_ok=True)
    for path, days in ((home / "made.json", made), (home / "ack/fetched.json", fetched)):
        if days is not None:
            path.write_text(json.dumps({"set": "20270117-0230", "at": (NOW - dt.timedelta(days=days)).isoformat()}))


@pytest.mark.parametrize("made, fetched, said, warns", [
    (3, 3, "3 days ago", False), (0, 0, "today", False), (0, 14, "14 days ago", False), (0, 15, "15 days ago", True),
    (2, None, "the PC never fetched one. The server made its last one on 18-01.", True), (None, None, "has not made one yet", True)])
def test_what_counts_is_the_last_fetched_one(isolated_cache, tmp_path, made, fetched, said, warns):
    write(tmp_path / "b", made, fetched)
    ba.look(tmp_path / "b")
    line = ba.line(NOW)
    assert said in line and line.startswith("⚠️") is warns


def test_no_line_on_a_machine_without_backups(isolated_cache, tmp_path):
    ba.look(tmp_path / "nowhere")
    assert ba.line(NOW) is None


@pytest.mark.parametrize("text", ["", "[1]", '{"at": "yesterday"}', '{"at": "2027-01-19T00:00:00"}', '{"at": 5}'])
def test_a_note_that_cannot_be_read_is_a_warning(isolated_cache, tmp_path, text):
    write(tmp_path / "b", 0)
    (tmp_path / "b/ack/fetched.json").write_text(text)
    ba.look(tmp_path / "b")
    assert "never fetched" in ba.line(NOW)
    ba._note().write_text("broken")
    assert ba.line(NOW).startswith("⚠️")


def test_it_stands_high_in_the_daily_message(isolated_cache, tmp_path):
    notifier = TelegramNotifier(SupervisorStore(tmp_path / "s.sqlite3"), bot_token="1:x", chat_id="1")
    assert "Backup:" not in notifier.build_digest_message(now_utc=NOW)
    write(tmp_path / "b", 1, 20)
    ba.look(tmp_path / "b")
    assert notifier.build_digest_message(now_utc=NOW).splitlines()[2].startswith("⚠️ Backup: fetched and checked 20 days ago")
