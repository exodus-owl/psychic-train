"""One made-up store for all tests of the replay that need one."""
from __future__ import annotations

from contextlib import contextmanager
import shutil

import pytest

from api.data import catalog_store as cs
from api.scripts import made_up_store


@pytest.fixture(scope="session")
def made_up(tmp_path_factory):
    """The folder. Nobody writes in it: `copy_of` gives one of your own."""
    folder = tmp_path_factory.mktemp("made_up") / "store"
    made_up_store.make(folder)
    return folder


def copy_of(folder, target):
    shutil.copytree(folder, target)
    return target


@contextmanager
def reading(folder):
    """The store in `folder`, through one connection that stays open: a test asks hundreds of questions."""
    with made_up_store.opened(folder), pytest.MonkeyPatch.context() as mp, cs.reader() as con:
        @contextmanager
        def same(**_):
            yield con

        mp.setattr(cs, "reader", same)
        yield con
