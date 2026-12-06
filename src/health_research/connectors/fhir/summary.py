"""One plain-language line per FHIR resource — never raw JSON in the main view.

Used by the Research branch (citation quotes) and the Records passage viewer lead.
Text is kept exactly as the source has it (including any "(synthetic fixture)" suffixes).
"""

from __future__ import annotations

from typing import Any

from health_research.connectors.fhir.normalize import coding, normalize_observation

SUMMARY_LIMIT = 200


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _number(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def _cap(line: str) -> str:
    return line if len(line) <= SUMMARY_LIMIT else f"{line[: SUMMARY_LIMIT - 1].rstrip()}…"


def _obs_value(row: dict[str, Any]) -> str | None:
    if row["value_type"] == "quantity":
        parts = [p for p in (_number(row["value_num"]), _text(row["unit"])) if p]
        return " ".join(parts) or None
    return _text(row["value_text"])


def _absent_reason(resource: dict[str, Any], item: dict[str, Any]) -> str | None:
    value = item.get("dataAbsentReason") or resource.get("dataAbsentReason")
    if isinstance(value, str):
        return value or None
    _, code, display = coding(value)
    return display or code


def _observation(resource: dict[str, Any]) -> str | None:
    rows = normalize_observation(resource)
    components = [c for c in (resource.get("component") or []) if isinstance(c, dict)] or [resource]
    lines: list[str] = []
    for row, item in zip(rows, components):
        label = _text(row["display"]) or _text(row["code"])
        reason = _absent_reason(resource, item)
        if reason:
            lines.append(f"{label}: not recorded ({reason})" if label else f"not recorded ({reason})")
            continue
        value = _obs_value(row)
        parts = [p for p in (label, value) if p]
        if parts:
            lines.append(" ".join(parts))
    line = "; ".join(lines)
    if not line:
        return None
    if resource.get("status") == "preliminary":
        line = f"{line} (preliminary)"
    return line


def _codeable_display(resource: dict[str, Any], key: str) -> str | None:
    value = resource.get(key)
    return coding(value)[2] if value is not None else None


def _dosage_text(resource: dict[str, Any]) -> str | None:
    dosage = resource.get("dosage")
    if not isinstance(dosage, list):
        return None
    for item in dosage:
        if isinstance(item, dict):
            text = _text(item.get("text"))
            if text:
                return text
    return None


def _medication_display(resource: dict[str, Any]) -> str | None:
    display = _codeable_display(resource, "medicationCodeableConcept")
    if display:
        return display
    ref = resource.get("medicationReference")
    return _text(ref.get("display")) if isinstance(ref, dict) else None


def _allergy_manifestations(resource: dict[str, Any]) -> str | None:
    names: list[str] = []
    reactions = resource.get("reaction")
    if isinstance(reactions, list):
        for reaction in reactions:
            if not isinstance(reaction, dict):
                continue
            for manifestation in reaction.get("manifestation") or []:
                display = coding(manifestation)[2] if isinstance(manifestation, dict) else None
                if display and display not in names:
                    names.append(display)
    return ", ".join(names) or None


def _join(*parts: str | None) -> str | None:
    present = [p for p in parts if p]
    return " — ".join(present) or None


def fhir_summary(resource: dict) -> str | None:
    """One plain-language line for a FHIR resource dict; None for Patient or unknown shapes."""
    line = _fhir_line(resource)
    return _cap(line) if line else None


def _fhir_line(resource: dict) -> str | None:
    if not isinstance(resource, dict):
        return None
    resource_type = resource.get("resourceType")
    if resource_type == "Patient":
        return None  # never summarize demographics
    if resource_type == "Observation":
        return _observation(resource)
    display = _codeable_display(resource, "code") or _codeable_display(resource, "vaccineCode")
    if resource_type == "Condition":
        status = coding(resource.get("clinicalStatus"))[1]
        if display and status:
            return f"{display} ({status})"
        return display
    if resource_type in ("MedicationRequest", "MedicationStatement"):
        return _join(_medication_display(resource), _dosage_text(resource))
    if resource_type == "AllergyIntolerance":
        return _join(display, _allergy_manifestations(resource))
    if resource_type == "DiagnosticReport":
        return _join(display, _text(resource.get("conclusion")) if resource.get("conclusion") else None)
    if resource_type == "DocumentReference":
        return _text(resource.get("description")) or _codeable_display(resource, "type")
    if resource_type == "Encounter":
        return _codeable_display(resource, "type") or coding(resource.get("class"))[2]
    if display:  # Procedure, Immunization and any other known/unknown type
        return display
    code = resource.get("code")
    if isinstance(code, dict):
        return _text(code.get("text")) or coding(code)[2]
    return None
