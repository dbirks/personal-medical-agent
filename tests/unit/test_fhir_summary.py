"""fhir_summary: one plain-language line per resource type, never JSON."""

from __future__ import annotations

from health_research.connectors.fhir.summary import fhir_summary

GLUCOSE_CODE = {
    "coding": [
        {
            "system": "http://loinc.org",
            "code": "2345-7",
            "display": "Glucose [Mass/volume] in Serum or Plasma",
        }
    ]
}


def test_observation_quantity_display_value_unit():
    resource = {
        "resourceType": "Observation",
        "status": "final",
        "code": GLUCOSE_CODE,
        "valueQuantity": {"value": 104, "unit": "mg/dL", "system": "http://unitsofmeasure.org"},
    }
    assert fhir_summary(resource) == "Glucose [Mass/volume] in Serum or Plasma 104 mg/dL"


def test_observation_components_joined_with_semicolon():
    resource = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "29463-7", "display": "Body weight"}]},
        "component": [
            {
                "code": {"coding": [{"code": "8867-4", "display": "Weight"}]},
                "valueQuantity": {"value": 70.5, "unit": "kg"},
            },
            {
                "code": {"coding": [{"code": "39156-5", "display": "Body mass index"}]},
                "valueQuantity": {"value": 22.0, "unit": "kg/m2"},
            },
        ],
    }
    assert fhir_summary(resource) == "Weight 70.5 kg; Body mass index 22 kg/m2"


def test_observation_preliminary_status_is_appended():
    resource = {
        "resourceType": "Observation",
        "status": "preliminary",
        "code": GLUCOSE_CODE,
        "valueQuantity": {"value": 98, "unit": "mg/dL"},
    }
    assert fhir_summary(resource) == "Glucose [Mass/volume] in Serum or Plasma 98 mg/dL (preliminary)"


def test_observation_data_absent_reason():
    resource = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "2093-3", "display": "Total cholesterol"}]},
        "dataAbsentReason": {"coding": [{"code": "no-information", "display": "No information"}]},
    }
    assert fhir_summary(resource) == "Total cholesterol: not recorded (No information)"


def test_observation_data_absent_reason_falls_back_to_code_and_string_form():
    coded = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "2093-3", "display": "Total cholesterol"}]},
        "dataAbsentReason": {"coding": [{"code": "masked"}]},
    }
    assert fhir_summary(coded) == "Total cholesterol: not recorded (masked)"
    plain = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "2093-3", "display": "Total cholesterol"}]},
        "dataAbsentReason": "unknown",
    }
    assert fhir_summary(plain) == "Total cholesterol: not recorded (unknown)"


def test_observation_string_and_concept_values():
    string = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "75329-0", "display": "Reported symptom"}]},
        "valueString": "Steadier since Tuesday",
    }
    assert fhir_summary(string) == "Reported symptom Steadier since Tuesday"
    concept = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "72106-8", "display": "Test result"}]},
        "valueCodeableConcept": {"coding": [{"code": "neg", "display": "Negative"}]},
    }
    assert fhir_summary(concept) == "Test result Negative"


def test_condition_shows_code_display_and_clinical_status():
    resource = {
        "resourceType": "Condition",
        "code": {"coding": [{"code": "44054006", "display": "Type 2 diabetes mellitus"}]},
        "clinicalStatus": {"coding": [{"code": "active", "display": "Active"}]},
    }
    assert fhir_summary(resource) == "Type 2 diabetes mellitus (active)"


def test_medication_request_shows_medication_and_dosage_text():
    resource = {
        "resourceType": "MedicationRequest",
        "medicationCodeableConcept": {
            "coding": [{"code": "860975", "display": "Metformin 500 MG Oral Tablet"}]
        },
        "dosage": [{"text": "Take one by mouth daily"}],
    }
    assert fhir_summary(resource) == "Metformin 500 MG Oral Tablet — Take one by mouth daily"


def test_medication_request_without_dosage_is_medication_only():
    resource = {
        "resourceType": "MedicationRequest",
        "medicationReference": {
            "reference": "Medication/med-fixture",
            "display": "Lisinopril 10 MG Oral Tablet",
        },
    }
    assert fhir_summary(resource) == "Lisinopril 10 MG Oral Tablet"


def test_medication_statement_shows_medication_display():
    resource = {
        "resourceType": "MedicationStatement",
        "medicationCodeableConcept": {
            "coding": [{"code": "860975", "display": "Metformin 500 MG Oral Tablet"}]
        },
    }
    assert fhir_summary(resource) == "Metformin 500 MG Oral Tablet"


def test_allergy_intolerance_shows_code_and_reaction_manifestations():
    resource = {
        "resourceType": "AllergyIntolerance",
        "code": {"coding": [{"code": "76402009", "display": "Penicillin"}]},
        "reaction": [
            {
                "manifestation": [
                    {"coding": [{"code": "247406002", "display": "Hives"}]},
                    {"coding": [{"code": "439086009", "display": "Swelling"}]},
                ]
            },
        ],
    }
    assert fhir_summary(resource) == "Penicillin — Hives, Swelling"


def test_procedure_and_immunization_show_code_displays():
    procedure = {
        "resourceType": "Procedure",
        "code": {"coding": [{"code": "8014300", "display": "Appendectomy"}]},
    }
    assert fhir_summary(procedure) == "Appendectomy"
    immunization = {
        "resourceType": "Immunization",
        "vaccineCode": {"coding": [{"code": "91", "display": "Influenza, injectable vaccine"}]},
    }
    assert fhir_summary(immunization) == "Influenza, injectable vaccine"


def test_diagnostic_report_shows_code_and_conclusion():
    resource = {
        "resourceType": "DiagnosticReport",
        "code": {"coding": [{"code": "58410-2", "display": "Complete blood count"}]},
        "conclusion": "No acute findings on the fixture panel",
    }
    assert fhir_summary(resource) == "Complete blood count — No acute findings on the fixture panel"


def test_document_reference_prefers_description_then_type():
    described = {
        "resourceType": "DocumentReference",
        "description": "Fixture discharge note",
        "type": {"coding": [{"code": "18842-5", "display": "Discharge summary"}]},
    }
    assert fhir_summary(described) == "Fixture discharge note"
    typed = {
        "resourceType": "DocumentReference",
        "type": {"coding": [{"code": "18842-5", "display": "Discharge summary"}]},
    }
    assert fhir_summary(typed) == "Discharge summary"


def test_encounter_shows_type_or_class_display():
    typed = {
        "resourceType": "Encounter",
        "type": [{"coding": [{"code": "185349003", "display": "Encounter for examination"}]}],
    }
    assert fhir_summary(typed) == "Encounter for examination"
    classed = {
        "resourceType": "Encounter",
        "class": {"coding": [{"code": "ambulatory", "display": "Ambulatory"}]},
    }
    assert fhir_summary(classed) == "Ambulatory"


def test_patient_is_never_summarized():
    assert (
        fhir_summary({"resourceType": "Patient", "name": [{"family": "McFixture", "given": ["Testy"]}]})
        is None
    )


def test_unknown_types_use_code_text_or_coding_display_else_none():
    texty = {"resourceType": "Basic", "code": {"text": "Fixture checkup note"}}
    assert fhir_summary(texty) == "Fixture checkup note"
    coded = {"resourceType": "Thingamajig", "code": {"coding": [{"code": "x1", "display": "Mystery coding"}]}}
    assert fhir_summary(coded) == "Mystery coding"
    assert fhir_summary({"resourceType": "Basic"}) is None
    assert fhir_summary({}) is None


def test_summary_is_capped_at_200_chars():
    long_display = "Fixture analyte " + "x" * 300
    resource = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "x9", "display": long_display}]},
        "valueQuantity": {"value": 1, "unit": "kg"},
    }
    line = fhir_summary(resource)
    assert line is not None and len(line) <= 200 and line.endswith("…")
