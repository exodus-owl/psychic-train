"""28-12-26: the Wikipedia resolver tries qualified titles after the coin's name (LIT finds the lighter)."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from api.data.attention import onboarding_resolver as res
from api.scripts import refresh_attention as ra


def _page(title, extract, type_="standard", description=""):
    return {"canonical": title, "type": type_, "description": description, "extract": extract}


def _osrc(pages: dict, asked: list[str], capped: set[str] = frozenset()):
    def fetch_wiki_page(title, *, client):
        asked.append(title)
        if title in capped:
            return None, "capped"
        p = pages.get(title)
        return (p, "ok") if p else (None, "none")

    def fetch_pageview_days(sym, title, *, client, today, sleep):
        return 40, "ok"

    return SimpleNamespace(fetch_wiki_page=fetch_wiki_page, fetch_pageview_days=fetch_pageview_days)


def _run(pages, name="Lighter", capped=frozenset()):
    asked: list[str] = []
    out = ra._wiki_candidate_page("LIT", name, {}, None, date(2026, 12, 28), lambda _s: None, res,
                                  _osrc(pages, asked, capped))
    return out, asked


def test_a_name_that_finds_something_else_tries_the_qualified_titles():
    pages = {"Lighter": _page("Lighter", "A lighter is a portable device which creates a flame."),
             "Lighter (cryptocurrency)": None,
             "Lighter (blockchain)": _page("Lighter (blockchain)",
                                           "Lighter is a decentralized exchange built on a blockchain.")}
    (page, st, days, pst), asked = _run(pages)
    assert page["canonical"] == "Lighter (blockchain)" and (st, days, pst) == ("ok", 40, "ok")
    assert asked == ["Lighter", "Lighter (cryptocurrency)", "Lighter (blockchain)"]
    v = res.wiki_verdict("LIT", "Lighter", page, taken={}, pageview_days=days, min_days=30)
    assert v.action == "applied"


def test_the_plain_name_wins_when_it_passes_and_nothing_else_is_asked():
    pages = {"Lighter": _page("Lighter", "Lighter is a cryptocurrency exchange token on a blockchain.")}
    (page, _, _, _), asked = _run(pages)
    assert page["canonical"] == "Lighter" and asked == ["Lighter"]


def test_no_match_returns_the_plain_names_answer_and_a_429_stops_at_once():
    pages = {"Lighter": _page("Lighter", "A lighter is a portable device which creates a flame.")}
    (page, st, days, _), asked = _run(pages)
    assert page["canonical"] == "Lighter" and st == "ok" and days == 0 and len(asked) == 4
    (_, st, _, _), asked = _run({}, capped={"Lighter (cryptocurrency)"})
    assert st == "capped" and asked == ["Lighter", "Lighter (cryptocurrency)"]


def test_wikipedia_tries_scored_members_before_candidates(monkeypatch):
    """29-12-26: the 5 tries a day all went to candidates while 37 of the 69 scored coins had no article."""
    from api.data.attention import onboarding_settings, onboarding_store, universe_store

    settings = SimpleNamespace(blocked=lambda sym, src: False)
    coins = {
        "w-old": {"symbol": "WOLD", "state": "watching", "class": "normal", "resolver": {"wikipedia": {"at": "2026-12-01"}}},
        "m-new": {"symbol": "MNEW", "state": "member", "class": "normal", "resolver": {"wikipedia": {"at": "2026-12-28"}}},
        "m-old": {"symbol": "MOLD", "state": "member", "class": "unknown", "resolver": {"wikipedia": {"at": "2026-12-02"}}},
    }
    monkeypatch.setattr(onboarding_settings, "safe_load", lambda: (settings, None))
    monkeypatch.setattr(onboarding_store, "read_ledger", lambda: ({"coins": coins}, "ok"))
    monkeypatch.setattr(universe_store, "read_latest", lambda: {})
    assert ra._resolver_context("wikipedia", first_state="member")[3] == ["m-old", "m-new", "w-old"]
    assert ra._resolver_context("trends")[3][0] == "w-old"  # other sources keep candidates first


def test_a_trends_none_is_asked_again_only_after_a_week():
    """29-12-26: PIEVERSE was asked 39 times and JAAA 47 times with the same answer."""
    from datetime import date
    today = date(2026, 12, 29)
    entry = lambda state, at: {"resolver": {"trends": {"state": state, "at": at}}}
    assert ra._trends_none_recent(entry("none", "2026-12-23"), today)
    assert not ra._trends_none_recent(entry("none", "2026-12-22"), today)
    assert not ra._trends_none_recent(entry("pending", "2026-12-28"), today)
    assert not ra._trends_none_recent({}, today) and not ra._trends_none_recent(entry("none", None), today)
