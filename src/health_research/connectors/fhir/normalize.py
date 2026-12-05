from __future__ import annotations

import json
from typing import Any

ObsRow = dict[str, Any]
EventRow = dict[str, Any]


def coding(value: Any) -> tuple[str | None, str | None, str | None]:
    if not isinstance(value, dict):
        return None, None, None
    codings = value.get("coding") or []
    item = codings[0] if codings and isinstance(codings[0], dict) else value
    return item.get("system"), item.get("code"), item.get("display") or value.get("text")


def date_parts(value: Any) -> tuple[str | None, str | None, str | None, str | None]:
    if isinstance(value, dict):
        start, end = value.get("start"), value.get("end")
    else:
        start, end = value if isinstance(value, str) else None, None
    precision = (
        (
            "year"
            if len(start) == 4
            else "month"
            if len(start) == 7
            else "day"
            if len(start) == 10
            else "second"
        )
        if start
        else None
    )
    return start, end, precision, start


def normalize_observation(resource: dict) -> list[ObsRow]:
    components = resource.get("component") or [resource]
    rows = []
    for i, item in enumerate(components):
        system, code, display = coding(item.get("code"))
        typ, num, text, unit, unit_system = None, None, None, None, None
        for key in ("Quantity", "String", "CodeableConcept", "Boolean", "Integer"):
            if "value" + key not in item:
                continue
            typ = key.lower()
            value = item["value" + key]
            if key == "Quantity" and isinstance(value, dict):
                num, unit, unit_system = value.get("value"), value.get("unit"), value.get("system")
            elif key == "CodeableConcept":
                _, c, d = coding(value)
                text = d or c
            elif key == "Integer":
                num = value
            else:
                text = str(value).lower() if isinstance(value, bool) else str(value)
            break
        ref = (item.get("referenceRange") or resource.get("referenceRange") or [{}])[0]
        start, end, precision, original = date_parts(
            resource.get("effectiveDateTime")
            or resource.get("effectivePeriod")
            or resource.get("effectiveInstant")
        )
        rows.append(
            {
                "code_system": system,
                "code": code,
                "display": display,
                "value_type": typ,
                "value_num": num,
                "value_text": text,
                "unit": unit,
                "unit_system": unit_system,
                "ref_low": (ref.get("low") or {}).get("value"),
                "ref_high": (ref.get("high") or {}).get("value"),
                "ref_text": ref.get("text"),
                "effective_start": start,
                "effective_end": end,
                "effective_precision": precision,
                "effective_original": original,
                "issued": resource.get("issued"),
                "status": resource.get("status"),
                "interpretation": coding(
                    (item.get("interpretation") or resource.get("interpretation") or [{}])[0]
                )[1],
                "data_absent_reason": coding(
                    item.get("dataAbsentReason") or resource.get("dataAbsentReason")
                )[1],
                "encounter_ref": (resource.get("encounter") or {}).get("reference"),
                "component_index": i if resource.get("component") else None,
            }
        )
    return rows


KINDS = {
    "Condition": "condition",
    "Encounter": "encounter",
    "MedicationRequest": "medication_request",
    "MedicationStatement": "medication_statement",
    "MedicationDispense": "medication_dispense",
    "Procedure": "procedure",
    "DiagnosticReport": "diagnostic_report",
    "DocumentReference": "document",
    "AllergyIntolerance": "allergy",
    "Immunization": "immunization",
    "FamilyMemberHistory": "family_history",
    "CarePlan": "care_plan",
}


def normalize_event(resource: dict) -> EventRow | None:
    kind = KINDS.get(resource.get("resourceType"))
    if not kind:
        return None
    system, code, display = coding(
        resource.get("code")
        or resource.get("medicationCodeableConcept")
        or resource.get("vaccineCode")
        or resource.get("type")
    )
    status = resource.get("clinicalStatus") or resource.get("status")
    if isinstance(status, dict):
        status = coding(status)[1]
    verification = resource.get("verificationStatus")
    if isinstance(verification, dict):
        verification = coding(verification)[1]
    effective = (
        None
        if kind == "medication_request"
        else (
            resource.get("effectiveDateTime")
            or resource.get("effectivePeriod")
            or resource.get("onsetDateTime")
            or resource.get("onsetPeriod")
            or resource.get("period")
            or resource.get("performedDateTime")
            or resource.get("performedPeriod")
            or resource.get("occurrenceDateTime")
        )
    )
    start, end, precision, _ = date_parts(effective)
    return {
        "kind": kind,
        "code_system": system,
        "code": code,
        "display": display,
        "status": status,
        "verification_status": verification,
        "effective_start": start,
        "effective_end": end,
        "effective_precision": precision,
        "documented_at": resource.get("authoredOn") or resource.get("recordedDate") or resource.get("date"),
        "subject_kind": "family_member" if kind == "family_history" else "patient",
        "negated": int(verification == "refuted"),
        "summary": resource.get("description")
        if isinstance(resource.get("description"), str)
        else json.dumps(resource.get("description"))
        if resource.get("description")
        else None,
    }
