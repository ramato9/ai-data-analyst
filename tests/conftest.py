import shutil

import pytest

from app.samples import sample_store
from app.workspace import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "ws")


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    """The sample dataset, built once and copied for each test."""
    w = Store(tmp_path_factory.mktemp("template")).create("Test")
    with w.writer() as con:
        for name, frame in sample_store().items():
            w._frame_to_table(con, frame, name)
            w._register(con, name, "sample")
    w.save()
    return w.folder


@pytest.fixture
def ws(store, template):
    shutil.copytree(template, store.folder / template.name)
    return store.get(template.name)


@pytest.fixture
def empty(store):
    return store.create("Empty")
