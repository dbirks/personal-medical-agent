#!/usr/bin/env bash
# Generate synthetic Synthea FHIR patients locally via Docker (Java not required on the host).
# Output: data/synthea/output/fhir/*.json (gitignored; never commit generated data).
# Usage: scripts/generate_synthea.sh [population=1] [seed=42]
set -euo pipefail
POP=${1:-1}
SEED=${2:-42}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK="$ROOT/data/synthea"
mkdir -p "$WORK"
JAR="$WORK/synthea-with-dependencies.jar"
if [ ! -f "$JAR" ]; then
  url=$(curl -fsSL https://api.github.com/repos/synthetichealth/synthea/releases/latest \
    | python3 -c "import json,sys;print(next(a['browser_download_url'] for a in json.load(sys.stdin)['assets'] if a['name']=='synthea-with-dependencies.jar'))")
  curl -fL "$url" -o "$JAR.tmp" && mv "$JAR.tmp" "$JAR"
fi
docker run --rm --user "$(id -u):$(id -g)" -v "$WORK:/work" -w /work eclipse-temurin:21-jre \
  java -jar synthea-with-dependencies.jar -p "$POP" -s "$SEED" \
  --exporter.fhir.export true --exporter.hospital.fhir.export false --exporter.practitioner.fhir.export false \
  --exporter.baseDirectory /work/output
ls -la "$WORK/output/fhir"
echo "Import with: uv run health-research import-fhir data/synthea/output/fhir --namespace synthea"
