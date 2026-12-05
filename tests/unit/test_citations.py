from __future__ import annotations

import hashlib

import pytest

from health_research.domain.common import Locator
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.passages import LocatorError
from health_research.evidence.vault import Vault


@pytest.fixture
def evidence(db, tmp_path):
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind) VALUES (?, ?, ?)", ("ws", "Fictional", "synthetic")
        )
    vault = Vault(tmp_path / "vault", db)
    catalog = Catalog(db)
    versions = []
    for index, (kind, data, media) in enumerate(
        (
            (
                "fhir",
                b'{"component":[{"value":"first"},{"value":"Fictional result"}]}',
                "application/fhir+json",
            ),
            ("clinical_document", b"A fictional note with a meaningful passage here.", "text/plain"),
            ("clinical_document", ("word " * 500).encode(), "text/plain"),
        )
    ):
        source = catalog.upsert_source("ws", kind, "test", str(index), {})
        digest = vault.put(data, media)
        version, _ = catalog.add_version(
            workspace_id="ws", source_id=source, kind=kind, raw_blob_sha256=digest, media_type=media
        )
        versions.append(version)
    return CitationRegistry(db, vault, catalog), catalog, versions


def issue(evidence, version=0, locator=None, investigation="inv"):
    registry, _, versions = evidence
    return registry.issue(
        workspace_id="ws",
        investigation_id=investigation,
        execution_id="exec",
        source_version_id=versions[version],
        locator=locator or Locator(format="json_pointer", json_pointer="/component/1/value"),
    )


def verify(evidence, ref, **kwargs):
    return evidence[0].verify(
        ref,
        workspace_id=kwargs.pop("workspace_id", "ws"),
        investigation_id=kwargs.pop("investigation_id", "inv"),
        **kwargs,
    )


def test_issue_nested_array_pointer(evidence):
    ref = issue(evidence)
    assert ref.handle.startswith("cit_")
    assert ref.excerpt == "Fictional result"
    assert ref.retrieved_by_execution_id == "exec"


def test_issue_text_span(evidence):
    ref = issue(evidence, 1, Locator(format="text_span", start=2, end=16))
    assert ref.excerpt == "fictional note"


def test_excerpt_truncation_and_full_hash(evidence, db):
    ref = issue(evidence, 2, Locator(format="text_span", start=0, end=2500))
    row = db.query_one("SELECT excerpt_sha256, excerpt FROM citation_handles WHERE handle = ?", (ref.handle,))
    assert ref.excerpt == ("word " * 400).rstrip()
    assert len(ref.excerpt) <= 2000
    assert row["excerpt"] == ref.excerpt
    assert row["excerpt_sha256"] == hashlib.sha256(("word " * 500).encode()).hexdigest()


def test_verify_valid(evidence):
    assert verify(evidence, issue(evidence)) == []


def test_a06_citation_lock(evidence):
    assert verify(evidence, issue(evidence).model_copy(update={"handle": None})) == ["unknown_handle"]


def test_unknown_handle(evidence):
    assert verify(evidence, issue(evidence).model_copy(update={"handle": "cit_invented"})) == [
        "unknown_handle"
    ]


def test_handle_not_issued_to_investigation(evidence):
    assert verify(evidence, issue(evidence), investigation_id="other") == [
        "handle_not_issued_to_investigation"
    ]


def test_workspace_mismatch(evidence):
    assert verify(evidence, issue(evidence), workspace_id="other") == ["workspace_mismatch"]


def test_source_version_mismatch(evidence):
    assert verify(evidence, issue(evidence).model_copy(update={"source_version_id": evidence[2][1]})) == [
        "source_version_mismatch"
    ]


def test_artifact_hash_mismatch(evidence):
    assert verify(evidence, issue(evidence).model_copy(update={"artifact_hash": "wrong"})) == [
        "artifact_hash_mismatch"
    ]


def test_locator_mismatch(evidence):
    ref = issue(evidence).model_copy(update={"locator": Locator(format="text_span", start=0, end=1)})
    assert verify(evidence, ref) == ["locator_mismatch"]


def test_excerpt_mismatch(evidence):
    assert verify(evidence, issue(evidence).model_copy(update={"excerpt": "invented"})) == [
        "excerpt_mismatch"
    ]


def test_excerpt_whitespace_normalized_substring(evidence):
    assert verify(evidence, issue(evidence).model_copy(update={"excerpt": "Fictional  \n result"})) == []
    assert verify(evidence, issue(evidence).model_copy(update={"excerpt": "result"})) == []


@pytest.mark.parametrize("status", ["retracted", "entered_in_error"])
def test_source_ineligible(evidence, status):
    ref = issue(evidence)
    evidence[1].add_status_event(evidence[2][0], status, "test")
    assert verify(evidence, ref) == ["source_ineligible"]


@pytest.mark.parametrize("status", ["corrected", "superseded"])
def test_source_superseded_warning(evidence, status):
    ref = issue(evidence)
    evidence[1].add_status_event(evidence[2][0], status, "test")
    assert verify(evidence, ref) == ["warn:source_superseded"]


def test_inherited_investigation(evidence):
    assert (
        verify(evidence, issue(evidence), investigation_id="parent", inherited_investigation_ids=("inv",))
        == []
    )


def test_issue_out_of_bounds(evidence):
    with pytest.raises(LocatorError):
        issue(evidence, 1, Locator(format="text_span", start=0, end=999))


def test_issue_bad_pointer(evidence):
    with pytest.raises(LocatorError):
        issue(evidence, locator=Locator(format="json_pointer", json_pointer="/component/9/value"))


def test_issue_wrong_workspace(evidence):
    with pytest.raises(KeyError):
        evidence[0].issue(
            workspace_id="other",
            investigation_id="inv",
            execution_id="exec",
            source_version_id=evidence[2][0],
            locator=Locator(format="json_pointer", json_pointer=""),
        )


def test_handles_for_investigation(evidence):
    first = issue(evidence)
    second = issue(evidence, 1, Locator(format="text_span", start=0, end=1))
    issue(evidence, investigation="other")
    assert {ref.handle for ref in evidence[0].handles_for_investigation("inv")} == {
        first.handle,
        second.handle,
    }
    assert evidence[0].handles_for_investigation("missing") == []
