from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from health_research.domain.evidence import SourceStatus
from health_research.evidence.catalog import Catalog, redact_uri
from health_research.evidence.vault import Vault
from health_research.ids import sha256_bytes
from health_research.operational.db import Database

WS = "ws_test"
OTHER = "ws_other"


@pytest.fixture
def db(db: Database) -> Database:
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces(id,name,kind) VALUES ('ws_test','Test','synthetic')")
        conn.execute("INSERT INTO workspaces(id,name,kind) VALUES ('ws_other','Other','synthetic')")
    return db


@pytest.fixture
def cat(db: Database) -> Catalog:
    return Catalog(db)


@pytest.fixture
def vault(db: Database, tmp_path: Path) -> Vault:
    return Vault(tmp_path / "vault", db)


def _source(cat: Catalog, key: str = "Observation/1", ns: str = "synthetic") -> str:
    return cat.upsert_source(WS, "fhir", ns, key, {"system": "urn:synthetic"})


def _add(cat: Catalog, vault: Vault, source_id: str, data: bytes, **kw) -> tuple[str, bool]:
    """Store bytes in the vault first: the catalog refuses to reference blobs it cannot find."""
    return cat.add_version(
        workspace_id=WS,
        source_id=source_id,
        kind="fhir",
        raw_blob_sha256=vault.put(data, "application/fhir+json"),
        media_type="application/fhir+json",
        **kw,
    )


# ------------------------------------------------------------------ sources


def test_upsert_source_is_idempotent_on_the_unique_key(cat: Catalog) -> None:
    a = cat.upsert_source(WS, "fhir", "synthetic", "Observation/1", {"system": "urn:x"})
    b = cat.upsert_source(WS, "fhir", "synthetic", "Observation/1", {"system": "urn:y"})
    assert a == b
    assert cat.db.query_one("SELECT COUNT(*) AS n FROM sources")["n"] == 1
    source = cat.get_source(a)
    assert (source.workspace_id, source.kind, source.external_key) == (WS, "fhir", "Observation/1")

    # Different namespace, kind, key, or workspace are different logical sources.
    assert cat.upsert_source(WS, "fhir", "other-feed", "Observation/1") != a
    assert cat.upsert_source(WS, "publication", "synthetic", "Observation/1") != a
    assert cat.upsert_source(WS, "fhir", "synthetic", "Observation/2") != a
    assert cat.upsert_source(OTHER, "fhir", "synthetic", "Observation/1") != a


def test_upsert_source_rejects_unknown_workspace_and_kind(cat: Catalog) -> None:
    with pytest.raises(KeyError):
        cat.upsert_source("ws_missing", "fhir", "synthetic", "x")
    with pytest.raises(ValueError):
        cat.upsert_source(WS, "pdf", "synthetic", "x")


# ------------------------------------------------------------------ versions


def test_add_version_creates_version_with_initial_active_status(cat: Catalog, vault: Vault) -> None:
    sha = vault.put(b'{"resourceType":"Observation","value":3.1}', "application/fhir+json")
    source_id = _source(cat)
    version_id, created = cat.add_version(
        workspace_id=WS,
        source_id=source_id,
        kind="fhir",
        raw_blob_sha256=sha,
        media_type="application/fhir+json",
        provider_version="2024-05-01T00:00:00Z",
        source_effective_time="2024-04",
        parent_source_version_ids=(),
        access_level="record",
    )
    assert created
    version = cat.get_version(version_id)
    assert version.source_id == source_id and version.workspace_id == WS
    assert version.raw_blob_sha256 == sha and version.media_type == "application/fhir+json"
    assert version.provider_version == "2024-05-01T00:00:00Z"
    assert version.source_effective_time == "2024-04"  # month precision preserved, no invented day
    assert isinstance(version.acquired_at, datetime) and version.acquired_at.utcoffset().total_seconds() == 0
    assert cat.current_status(version_id) is SourceStatus.ACTIVE
    events = cat.status_events(version_id)
    assert [(e.status, e.reported_by) for e in events] == [(SourceStatus.ACTIVE, "system")]
    assert [a.outcome for a in cat.acquisitions(version_id)] == ["new_version"]


def test_add_version_requires_known_source_and_stored_blob(cat: Catalog, vault: Vault) -> None:
    sha = vault.put(b"orphan-ish bytes", "text/plain")
    with pytest.raises(KeyError):
        cat.add_version(
            workspace_id=WS,
            source_id="src_missing",
            kind="fhir",
            raw_blob_sha256=sha,
            media_type="text/plain",
        )
    source_id = _source(cat)
    with pytest.raises(KeyError):
        cat.add_version(
            workspace_id=WS,
            source_id=source_id,
            kind="fhir",
            raw_blob_sha256=sha256_bytes(b"never put in the vault"),
            media_type="text/plain",
        )
    with pytest.raises(ValueError):
        cat.add_version(
            workspace_id=WS,
            source_id=source_id,
            kind="fhir",
            raw_blob_sha256=sha,
            media_type="t",
            access_level="x",
        )


def test_a02_reimport_of_identical_content_reuses_the_version(cat: Catalog, vault: Vault) -> None:
    """A02 at catalog level: re-importing the same provider version is idempotent but still receipts."""
    data = b'{"resourceType":"Observation","status":"final","valueQuantity":{"value":3.1}}'
    sha = vault.put(data, "application/fhir+json")
    source_id = _source(cat)
    kwargs = {
        "workspace_id": WS,
        "source_id": source_id,
        "kind": "fhir",
        "raw_blob_sha256": sha,
        "media_type": "application/fhir+json",
        "provider_version": "v7",
        "acquisition_execution_id": "exe_1",
    }
    first, created_1 = cat.add_version(**kwargs)
    second, created_2 = cat.add_version(**kwargs)
    assert (created_1, created_2) == (True, False) and first == second
    assert cat.db.query_one("SELECT COUNT(*) AS n FROM source_versions")["n"] == 1
    assert cat.db.query_one("SELECT COUNT(*) AS n FROM blobs")["n"] == 1
    receipts = cat.acquisitions(first)
    assert [r.outcome for r in receipts] == ["new_version", "reused"]
    assert [r.execution_id for r in receipts] == ["exe_1", "exe_1"]


def test_null_provider_version_reuses_on_identical_bytes(cat: Catalog, vault: Vault) -> None:
    """Without a provider version, content identity alone is enough to reuse (and re-receipt)."""
    source_id = _source(cat)
    first, created_1 = _add(cat, vault, source_id, b"no provider version bytes")
    second, created_2 = _add(cat, vault, source_id, b"no provider version bytes")
    assert (created_1, created_2) == (True, False) and first == second
    assert [r.outcome for r in cat.acquisitions(first)] == ["new_version", "reused"]


def test_version_models_are_strict(cat: Catalog, vault: Vault) -> None:
    from pydantic import ValidationError

    from health_research.domain.evidence import SourceVersion

    payload = cat.get_version(_add(cat, vault, _source(cat), b"strict model bytes")[0]).model_dump()
    with pytest.raises(ValidationError):
        SourceVersion(**{**payload, "surprise": 1})
    with pytest.raises(ValidationError):
        SourceVersion(**{**payload, "kind": "chest_xray"})
    with pytest.raises(ValidationError):
        SourceVersion(**{**payload, "access_level": "everything"})


def test_identity_uses_canonical_content_hash_when_raw_bytes_differ(cat: Catalog, vault: Vault) -> None:
    """§5.2: compare canonical JSON, so byte-level reserialization differences do not mint new versions."""
    source_id = _source(cat)
    sha_a = vault.put(b'{"a":1,"b":2}', "application/fhir+json")
    sha_b = vault.put(b'{"b":2, "a":1}', "application/fhir+json")
    common = {
        "workspace_id": WS,
        "source_id": source_id,
        "kind": "fhir",
        "media_type": "application/fhir+json",
    }
    v1, _ = cat.add_version(raw_blob_sha256=sha_a, content_hash="ch_same", provider_version="v1", **common)
    v2, created = cat.add_version(
        raw_blob_sha256=sha_b, content_hash="ch_same", provider_version="v1", **common
    )
    assert (v2, created) == (v1, False)
    assert cat.get_version(v1).raw_blob_sha256 == sha_a  # the originally acquired bytes are kept


def test_same_provider_version_different_content_is_anomaly_not_overwrite(cat: Catalog, vault: Vault) -> None:
    source_id = _source(cat)
    common = {
        "workspace_id": WS,
        "source_id": source_id,
        "kind": "fhir",
        "media_type": "application/fhir+json",
        "provider_version": "v9",
    }
    sha_a = vault.put(b"first acquisition of v9", "application/fhir+json")
    sha_b = vault.put(b"provider now returns something else for v9", "application/fhir+json")
    v1, c1 = cat.add_version(raw_blob_sha256=sha_a, **common)
    v2, c2 = cat.add_version(raw_blob_sha256=sha_b, **common)
    assert (c1, c2) == (True, True) and v1 != v2
    assert cat.get_version(v1).raw_blob_sha256 == sha_a  # nothing overwritten
    assert cat.get_version(v2).raw_blob_sha256 == sha_b
    assert [r.outcome for r in cat.acquisitions(v2)] == ["anomaly"]
    assert cat.acquisitions(v2)[0].note == "same provider version, different content"
    assert [r.outcome for r in cat.acquisitions(v1)] == ["new_version"]
    assert cat.current_status(v1) is SourceStatus.ACTIVE and cat.current_status(v2) is SourceStatus.ACTIVE


def test_distinct_sources_with_identical_bytes_are_never_merged(cat: Catalog, vault: Vault) -> None:
    data = b"identical value, different measurement"
    sha = vault.put(data, "text/plain")
    left, right = _source(cat, "Observation/left"), _source(cat, "Observation/right")
    vl, cl = cat.add_version(
        workspace_id=WS, source_id=left, kind="fhir", raw_blob_sha256=sha, media_type="text/plain"
    )
    vr, cr = cat.add_version(
        workspace_id=WS, source_id=right, kind="fhir", raw_blob_sha256=sha, media_type="text/plain"
    )
    assert cl and cr and vl != vr
    assert {cat.get_version(v).source_id for v in (vl, vr)} == {left, right}
    assert cat.db.query_one("SELECT COUNT(*) AS n FROM blobs")["n"] == 1  # bytes stored once


def test_derivation_links_and_empty_list_roundtrip(cat: Catalog, vault: Vault) -> None:
    source_id = _source(cat)
    parent, _ = _add(cat, vault, source_id, b"parent bytes")
    child, _ = _add(cat, vault, source_id, b"child bytes", parent_source_version_ids=[parent])
    assert cat.get_version(child).parent_source_version_ids == [parent]
    assert cat.get_version(parent).parent_source_version_ids == []


# ------------------------------------------------------------------- status


def test_status_events_are_appended_and_ordered(cat: Catalog, vault: Vault) -> None:
    source_id = _source(cat)
    version_id, _ = _add(cat, vault, source_id, b"status fixture bytes")
    other, _ = _add(cat, vault, source_id, b"supporting bytes")
    cat.add_status_event(version_id, "corrected", "clinician:dr-fixture", supporting_source_version_id=other)
    cat.add_status_event(
        version_id, SourceStatus.RETRACTED, "editor", scope="finding:ldl", note="table 2 only"
    )

    events = cat.status_events(version_id)
    assert [e.status for e in events] == [SourceStatus.ACTIVE, SourceStatus.CORRECTED, SourceStatus.RETRACTED]
    assert [e.created_at for e in events] == sorted(e.created_at for e in events)  # strictly monotonic
    assert events[1].supporting_source_version_id == other and events[1].reported_by == "clinician:dr-fixture"
    assert (events[2].scope, events[2].note) == ("finding:ldl", "table 2 only")
    assert cat.current_status(version_id) is SourceStatus.RETRACTED
    assert (
        vault.get(cat.get_version(version_id).raw_blob_sha256) == b"status fixture bytes"
    )  # bytes untouched

    with pytest.raises(ValueError):
        cat.add_status_event(version_id, "definitely-not-a-status", "editor")
    with pytest.raises(KeyError):
        cat.add_status_event("sver_missing", "corrected", "editor")


def test_current_status_tiebreak_is_by_id_after_timestamp(cat: Catalog, vault: Vault) -> None:
    source_id = _source(cat)
    version_id, _ = _add(cat, vault, source_id, b"tiebreak bytes")
    with cat.db.tx() as conn:
        conn.execute("DELETE FROM source_status_events WHERE source_version_id = ?", (version_id,))
        for event_id, status in (("sev_A", "corrected"), ("sev_B", "retracted")):
            conn.execute(
                "INSERT INTO source_status_events (id, source_version_id, status, reported_by, created_at)"
                " VALUES (?, ?, ?, 'manual', '2025-01-01T00:00:00.000+00:00')",
                (event_id, version_id, status),
            )
    assert cat.current_status(version_id) is SourceStatus.RETRACTED
    with pytest.raises(KeyError):
        cat.current_status("sver_missing")


def test_latest_version_picks_newest_created_at(cat: Catalog, vault: Vault) -> None:
    source_id = _source(cat)
    older, _ = _add(cat, vault, source_id, b"older bytes", provider_version="1")
    newer, _ = _add(cat, vault, source_id, b"newer bytes", provider_version="2")
    with cat.db.tx() as conn:
        conn.execute(
            "UPDATE source_versions SET created_at = '2025-01-01T00:00:00.000+00:00' WHERE id = ?", (older,)
        )
        conn.execute(
            "UPDATE source_versions SET created_at = '2026-01-01T00:00:00.000+00:00' WHERE id = ?", (newer,)
        )
    assert cat.latest_version(source_id).id == newer
    assert cat.latest_version("src_missing") is None


# ---------------------------------------------------------------- retrieval


def test_list_versions_pages_by_id_within_workspace(cat: Catalog, vault: Vault) -> None:
    source_id = _source(cat)
    ids = [_add(cat, vault, source_id, f"page fixture {i}".encode())[0] for i in range(5)]
    pub = cat.upsert_source(WS, "publication", "pmc", "PMC9")
    pub_id, _ = cat.add_version(
        workspace_id=WS,
        source_id=pub,
        kind="publication",
        raw_blob_sha256=vault.put(b"abstract only", "text/plain"),
        media_type="text/plain",
        access_level="abstract",
    )
    other_src = cat.upsert_source(OTHER, "fhir", "synthetic", "Observation/1")
    other_version, _ = cat.add_version(
        workspace_id=OTHER,
        source_id=other_src,
        kind="fhir",
        raw_blob_sha256=vault.put(b"other workspace", "text/plain"),
        media_type="text/plain",
    )

    page1 = cat.list_versions(WS, limit=2)
    assert len(page1.items) == 2 and page1.next_cursor == page1.items[-1].id
    page2 = cat.list_versions(WS, cursor=page1.next_cursor, limit=2)
    page3 = cat.list_versions(WS, cursor=page2.next_cursor, limit=2)
    assert page3.next_cursor is None
    seen = [v.id for p in (page1, page2, page3) for v in p.items]
    assert len(seen) == 6 and set(seen) == {*ids, pub_id}  # workspace-scoped, no duplicates, no gaps
    assert seen == sorted(seen)  # keyset over sortable ids

    only_fhir = cat.list_versions(WS, kind="fhir")
    assert {v.id for v in only_fhir.items} == set(ids)
    assert [v.id for v in cat.list_versions(OTHER).items] == [other_version]
    assert cat.list_versions(WS, kind="publication").items[0].access_level == "abstract"
    assert cat.list_versions("ws_missing").items == []
    with pytest.raises(ValueError):
        cat.list_versions(WS, limit=0)


def test_get_version_enforces_workspace_scope(cat: Catalog, vault: Vault) -> None:
    version_id, _ = _add(cat, vault, _source(cat), b"scoped bytes")
    assert cat.get_version(version_id).id == version_id
    assert cat.get_version(version_id, WS).id == version_id
    with pytest.raises(KeyError):
        cat.get_version(version_id, OTHER)
    with pytest.raises(KeyError):
        cat.get_version("sver_missing")
    with pytest.raises(KeyError):
        cat.get_source(cat.get_version(version_id).source_id, OTHER)


# ---------------------------------------------------------------- URIs


def test_acquisition_uri_redacts_sensitive_query_values(cat: Catalog, vault: Vault) -> None:
    uri = (
        "https://fhir.example.test/fhir/Observation/1"
        "?access_token=SURERXSECRET&_format=json&patient=pat-1234&birthdate=1988-02-03&code=LDL"
    )
    source_id = _source(cat)
    sha = vault.put(b"uri fixture", "application/fhir+json")
    version_id, _ = cat.add_version(
        workspace_id=WS,
        source_id=source_id,
        kind="fhir",
        raw_blob_sha256=sha,
        media_type="application/fhir+json",
        acquisition_uri=uri,
    )
    stored = cat.acquisitions(version_id)[0].acquisition_uri
    assert "SURERXSECRET" not in stored and "pat-1234" not in stored and "1988-02-03" not in stored
    assert "access_token=REDACTED" in stored and "patient=REDACTED" in stored
    assert "birthdate=REDACTED" in stored and "code=REDACTED" in stored
    assert "_format=json" in stored  # non-sensitive parameters survive

    assert redact_uri(None) is None
    assert redact_uri("https://x.test/fhir/Observation/1") == "https://x.test/fhir/Observation/1"
    assert redact_uri("urn:no-query-string") == "urn:no-query-string"
    assert "Name=REDACTED" in redact_uri("https://x.test/a?Name=Ada&state=xyz")
