from fastapi.testclient import TestClient

from health_research.app import create_app
from health_research.ids import canonical_hash, new_id
from health_research.services import DataDirLocked, acquire_data_dir


def test_new_id_sortable_and_prefixed():
    a, b = new_id("x"), new_id("x")
    assert a.startswith("x_") and len(a) == 28 and a != b


def test_canonical_hash_key_order_independent():
    assert canonical_hash({"a": 1, "b": [1, 2]}) == canonical_hash({"b": [1, 2], "a": 1})


def test_migrations_apply(db):
    names = [r["name"] for r in db.query("SELECT name FROM schema_migrations ORDER BY version")]
    assert names[0] == "0001_core.sql"


def test_health_and_ready(tmp_settings):
    with TestClient(create_app(tmp_settings)) as c:
        assert c.get("/api/v1/health").json() == {"status": "ok"}
        body = c.get("/api/v1/ready").json()
        assert body["checks"]["model"]["mode"] == "fake"


def test_data_dir_single_owner(tmp_path):
    fd = acquire_data_dir(tmp_path)
    try:
        import pytest

        with pytest.raises(DataDirLocked):
            acquire_data_dir(tmp_path)
    finally:
        import os

        os.close(fd)
