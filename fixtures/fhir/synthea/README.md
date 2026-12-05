# Synthea patients

Synthea (https://github.com/synthetichealth/synthea) generates realistic synthetic longitudinal FHIR R4 bundles.
They are useful for exercising import scale and timelines; they are **not** clinical validation.

Generate locally (requires Docker; downloads the latest `synthea-with-dependencies.jar` once into `data/synthea/`):

```sh
scripts/generate_synthea.sh 1 42      # one patient, seed 42
uv run health-research import-fhir data/synthea/output/fhir --namespace synthea
```

Generated output stays under `data/` (gitignored). Tests use only the small hand-authored fixtures in `fixtures/fhir/`.
