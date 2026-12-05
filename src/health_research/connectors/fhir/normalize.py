from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

ObsRow = dict[str, Any]
EventRow = dict[str, Any]


def coding(value: Any) -> tuple[str | None, str | None, str | None]:
    if isinstance(value, list):
        value = next((v for v in value if isinstance(v, dict)), None)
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
        system, code, display = coding(item.get("code") or resource.get("code"))
        typ, num, text, unit, unit_system = None, None, None, None, None
        for key in ("Quantity", "String", "CodeableConcept", "Boolean", "Integer", "DateTime", "Time"):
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
        ref = (item.get("referenceRange") or resource.get("referenceRange") or [{}])[0] or {}
        interp = (item.get("interpretation") or resource.get("interpretation") or [{}])[0]
        enc = resource.get("encounter")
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
                "interpretation": coding(interp)[1],
                "data_absent_reason": coding(
                    item.get("dataAbsentReason") or resource.get("dataAbsentReason")
                )[1],
                "encounter_ref": enc.get("reference") if isinstance(enc, dict) else None,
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


def _care_plan_coding(resource: dict) -> tuple[str | None, str | None, str | None]:
    categories = [c for c in (resource.get("category") or []) if isinstance(c, dict)]
    # US Core CarePlan starts with a boilerplate 'assess-plan' category; prefer a clinical category with display.
    for cat in categories:
        sys, code, disp = coding(cat)
        if code != "assess-plan" and (disp or code):
            return sys, code, disp
    for act in resource.get("activity") or []:
        detail = act.get("detail") if isinstance(act, dict) else None
        if isinstance(detail, dict) and detail.get("code"):
            return coding(detail.get("code"))
    return coding(categories)


def _care_plan_summary(resource: dict) -> str | None:
    if isinstance(resource.get("title"), str) and resource["title"]:
        return resource["title"]
    parts: list[str] = []
    for act in resource.get("activity") or []:
        detail = act.get("detail") if isinstance(act, dict) else None
        if not isinstance(detail, dict):
            continue
        label = detail.get("description") or coding(detail.get("code"))[2]
        if isinstance(label, str) and label and label not in parts:
            parts.append(label)
    return "; ".join(parts) if parts else None


def normalize_event(
    resource: dict,
    *,
    resolve_resource: Callable[[str], dict | None] | None = None,
) -> EventRow | None:
    kind = KINDS.get(resource.get("resourceType"))
    if not kind:
        return None
    system, code, display = coding(
        resource.get("code")
        or resource.get("medicationCodeableConcept")
        or resource.get("vaccineCode")
        or resource.get("type")
    )
    if code is None and display is None:
        if kind == "medication_request" and isinstance(resource.get("medicationReference"), dict):
            med_ref = resource["medicationReference"]
            ref = med_ref.get("reference")
            target = resolve_resource(ref) if isinstance(ref, str) and resolve_resource else None
            if isinstance(target, dict):
                system, code, display = coding(target.get("code"))
            if display is None and isinstance(med_ref.get("display"), str):
                display = med_ref["display"]
        elif kind == "encounter":
            system, code, display = coding(resource.get("class"))
        elif kind == "care_plan":
            system, code, display = _care_plan_coding(resource)
    status = resource.get("clinicalStatus") or resource.get("status")
    if isinstance(status, dict):
        status = coding(status)[1]
    verification = resource.get("verificationStatus")
    if isinstance(verification, dict):
        verification = coding(verification)[1]
    doc_period = (
        (resource.get("context") or {}).get("period")
        if kind == "document" and isinstance(resource.get("context"), dict)
        else None
    )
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
            or doc_period
        )
    )
    start, end, precision, _ = date_parts(effective)
    desc = resource.get("description")
    summary = (
        desc
        if isinstance(desc, str)
        else json.dumps(desc)
        if desc
        else (_care_plan_summary(resource) if kind == "care_plan" else None)
    )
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
        "summary": summary,
    }
