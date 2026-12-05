"""Reader-level tests over the synthetic fixtures (fixtures/fhir/README.md)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from health_research.connectors.fhir.reader import (
    ParsedDocument,
    decode_attachment,
    iter_references,
    parse_fhir_bytes,
    resolve_reference,
)
from health_research.ids import canonical_json, sha256_bytes

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "fhir"
NAMESPACE = "https://fhir.example.test/fhir-base"

BASE_COUNTS = {
    "Patient": 1,
    "Encounter": 3,
    "Observation": 11,
    "Condition": 4,
    "FamilyMemberHistory": 1,
    "MedicationRequest": 1,
    "MedicationStatement": 1,
    "AllergyIntolerance": 1,
    "Immunization": 1,
    "Procedure": 1,
    "DiagnosticReport": 1,
    "DocumentReference": 2,
    "Basic": 1,
}


def read(relative: str, media: str = "application/fhir+json") -> ParsedDocument:
    return parse_fhir_bytes((FIXTURES / relative).read_bytes(), media)


def by_id(doc: ParsedDocument, resource_id: str):
    matches = [r for r in doc.resources if r.resource_id == resource_id]
    assert len(matches) == 1, f"{resource_id}: {len(matches)} matches"
    return matches[0]


def resolve_pointer(document: Any, pointer: str) -> Any:
    node = document
    if not pointer:
        return node
    for token in pointer.lstrip("/").split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            node = node[int(token)]
        else:
            node = node[token]
    return node


def reverse_key_order(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: reverse_key_order(value[key]) for key in reversed(value)}
    if isinstance(value, list):
        return [reverse_key_order(item) for item in value]
    return value


def test_base_bundle_counts_and_bundle_type():
    doc = read("base/bundle.json")
    assert doc.kind == "bundle"
    assert doc.bundle_type == "collection"
    assert doc.errors == []
    assert len(doc.resources) == sum(BASE_COUNTS.values())
    assert dict(Counter(r.resource_type for r in doc.resources)) == BASE_COUNTS


@pytest.mark.parametrize(
    "relative", ["base/bundle.json", "corrections/bundle-v2.json", "two-providers/provider-a.json"]
)
def test_every_pointer_resolves_back_into_the_document(relative: str):
    raw = json.loads((FIXTURES / relative).read_text())
    for resource in read(relative).resources:
        found = resolve_pointer(raw, resource.pointer)
        assert found["id"] == resource.resource_id
        assert canonical_json(found) == resource.raw_bytes


def test_pointers_from_iter_references_resolve_inside_the_resource():
    doc = read("base/bundle.json")
    seen = 0
    for resource in doc.resources:
        for pointer, reference in iter_references(resource.resource):
            assert resolve_pointer(resource.resource, pointer) == reference
            seen += 1
    assert seen > 30


def test_references_resolve_relative_absolute_and_urn_uuid():
    doc = read("base/bundle.json")
    index = {r.full_url: (r.resource_type, r.resource_id) for r in doc.resources if r.full_url}
    report = by_id(doc, "rep-cough-2021")
    resolved = {
        pointer: resolve_reference(ref, namespace=NAMESPACE, full_url_index=index)
        for pointer, ref in iter_references(report.resource)
    }
    assert resolved["/subject/reference"] == ("Patient", "pat-testy")
    assert resolved["/result/0/reference"] == ("Observation", "obs-glucose-2")
    assert resolved["/result/1/reference"] == (
        "Observation",
        "obs-glucose-2",
    )  # same resource via urn:uuid fullUrl
    assert resolved["/basedOn/0/reference"] == ("Encounter", "enc-2021-06-15")
    assert resolved["/diagnosis/0/condition/0/reference"] is None  # deliberately dangling urn:uuid

    glucose3 = by_id(doc, "obs-glucose-3")
    refs = dict(iter_references(glucose3.resource))
    assert resolve_reference(refs["/encounter/reference"], namespace=NAMESPACE, full_url_index=index) == (
        "Encounter",
        "enc-2022-01-20",
    )


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("Patient/pat-testy", ("Patient", "pat-testy")),
        ("Patient/pat-testy/_history/3", ("Patient", "pat-testy")),
        (f"{NAMESPACE}/Condition/cond-rhinitis", ("Condition", "cond-rhinitis")),
        (f"{NAMESPACE}/Observation?patient=pat-testy", None),  # search reference is not a resource reference
        ("https://provider-b.example.test/fhir/Observation/obs-1", None),  # different origin namespace
        ("urn:uuid:not-in-this-bundle", None),
        ("", None),
    ],
)
def test_resolve_reference_shapes(ref: str, expected: tuple[str, str] | None):
    assert resolve_reference(ref, namespace=NAMESPACE, full_url_index={}) == expected


def test_inline_attachment_decodes_to_note_a_bytes():
    doc = read("base/bundle.json")
    note_a = by_id(doc, "docref-note-a")
    data, content_type = decode_attachment(note_a.resource["content"][0]["attachment"])
    assert content_type == "text/plain"
    assert data == (FIXTURES / "base" / "notes" / "note-a.txt").read_bytes()
    assert (
        b"denies fever" in data
        and b"mother has hypertension" in data
        and b"childhood asthma, resolved" in data
    )

    note_b = by_id(doc, "docref-note-b")
    corrected = read("corrections/bundle-v2.json")
    note_b_v2 = by_id(corrected, "docref-note-b")
    old, _ = decode_attachment(note_b.resource["content"][0]["attachment"])
    new, _ = decode_attachment(note_b_v2.resource["content"][0]["attachment"])
    assert new == (FIXTURES / "base" / "notes" / "note-b-corrected.txt").read_bytes()
    assert old != new and note_b_v2.version_id == "2"
    assert note_b_v2.resource["relatesTo"][0]["code"] == "replaces"
    assert decode_attachment({"contentType": "application/pdf"}) == (None, "application/pdf")
    assert decode_attachment({"data": "not base64 @@", "contentType": "text/plain"}) == (None, "text/plain")


def test_ndjson_reports_bad_lines_and_keeps_the_rest():
    doc = read("ndjson/Observation.ndjson", "application/fhir+ndjson")
    assert doc.kind == "ndjson"
    assert doc.bundle_type is None
    assert [r.resource_id for r in doc.resources] == [
        "obs-glucose-1",
        "obs-glucose-2",
        "enc-2021-06-15",
        "obs-glucose-3",
    ]
    assert len(doc.errors) == 2
    assert doc.errors[0].startswith("/line/2: invalid JSON line")
    assert doc.errors[1] == "/line/5: line has no resourceType"
    lines = (FIXTURES / "ndjson" / "Observation.ndjson").read_text().splitlines()
    for resource in doc.resources:
        number = int(resource.pointer.removeprefix("/line/"))
        assert canonical_json(json.loads(lines[number - 1])) == resource.raw_bytes


def test_ndjson_empty_document_is_an_error():
    doc = parse_fhir_bytes(b"\n\n", "application/fhir+ndjson")
    assert doc.resources == [] and doc.errors == ["document is empty or contains no JSON"]
    broken = parse_fhir_bytes(b"{not json", "application/fhir+json")
    assert broken.resources == []
    assert len(broken.errors) == 1 and broken.errors[0].startswith("invalid JSON document")


def test_a04_paged_bundles_expose_next_link_and_partial_failure():
    page1 = read("paged/page1.json")
    assert page1.kind == "bundle" and page1.bundle_type == "searchset"
    assert [r.resource_id for r in page1.resources] == ["obs-glucose-1", "obs-glucose-2"]
    assert page1.next_link == f"{NAMESPACE}/Observation?patient=pat-testy&code=2345-7&page=2"

    page2 = read("paged/page2.json")
    assert [r.resource_id for r in page2.resources] == ["obs-glucose-3", "obs-glucose-4"]
    assert page2.next_link is None

    failed = read("paged/page2-error.json")
    assert failed.resources == [] and failed.next_link is None
    assert len(failed.errors) == 1 and "timeout" in failed.errors[0] and "partial failure" in failed.errors[0]


def test_a03_same_type_id_from_two_providers_stay_distinct():
    a, b = read("two-providers/provider-a.json"), read("two-providers/provider-b.json")
    obs_a, obs_b = by_id(a, "obs-1"), by_id(b, "obs-1")
    assert (obs_a.resource_type, obs_a.resource_id) == (obs_b.resource_type, obs_b.resource_id)
    assert obs_a.content_hash != obs_b.content_hash
    assert obs_a.full_url == "https://provider-a.example.test/fhir/Observation/obs-1"
    assert obs_b.full_url == "https://provider-b.example.test/fhir/Observation/obs-1"
    assert obs_a.resource["valueQuantity"]["value"] != obs_b.resource["valueQuantity"]["value"]


def test_a10_correction_new_version_id_changes_hash():
    base, v2 = read("base/bundle.json"), read("corrections/bundle-v2.json")
    before, after = by_id(base, "obs-glucose-1"), by_id(v2, "obs-glucose-1")
    assert (before.version_id, after.version_id) == ("1", "2")
    assert before.content_hash != after.content_hash
    assert before.resource["valueQuantity"]["value"] == 98
    assert after.resource["valueQuantity"]["value"] == 96

    gout = by_id(v2, "cond-gout-2021")
    assert gout.resource["verificationStatus"]["code"] == "entered-in-error"


def test_a11_new_measurement_is_a_new_logical_id():
    base, v2 = read("base/bundle.json"), read("corrections/bundle-v2.json")
    assert by_id(base, "obs-glucose-1").content_hash != by_id(v2, "obs-glucose-6").content_hash
    assert by_id(v2, "obs-glucose-6").resource["effectiveDateTime"] == "2022-06-01"
    assert by_id(v2, "obs-glucose-6").resource_id not in {r.resource_id for r in base.resources}


def test_unsupported_type_is_parsed_not_dropped():
    doc = read("base/bundle.json")
    basic = by_id(doc, "basic-unsupported-flag")
    assert basic.resource_type == "Basic"
    assert "no normalization mapping" in basic.resource["content"]


def test_unknown_fields_and_extensions_survive_parsing():
    patient = by_id(read("base/bundle.json"), "pat-testy")
    extension = patient.resource["extension"][0]
    assert extension["url"].startswith("http://example.test/")
    assert canonical_json(patient.resource) == patient.raw_bytes
    assert patient.content_hash == sha256_bytes(patient.raw_bytes)


def test_content_hash_ignores_key_order():
    original = json.loads((FIXTURES / "base" / "bundle.json").read_text())
    reordered = json.dumps(reverse_key_order(original), ensure_ascii=False).encode("utf-8")
    doc = parse_fhir_bytes(reordered, "application/fhir+json")
    by_id_base = {r.resource_id: r.content_hash for r in read("base/bundle.json").resources}
    assert {r.resource_id: r.content_hash for r in doc.resources} == by_id_base
    assert all(len(h) == 64 for h in by_id_base.values())


def test_single_resource_document_and_missing_resourcetype():
    doc = read("paged/page2-error.json")
    assert doc.kind == "resource"
    assert parse_fhir_bytes(b'{"id": "x"}').errors == ["document has no resourceType"]
    solo = json.dumps({"resourceType": "Observation", "id": "obs-solo", "status": "final"}).encode()
    parsed = parse_fhir_bytes(solo)
    assert parsed.kind == "resource" and parsed.bundle_type is None
    assert parsed.resources[0].resource_type == "Observation"
    assert parsed.resources[0].pointer == ""
    assert parsed.resources[0].version_id is None and parsed.resources[0].full_url is None
