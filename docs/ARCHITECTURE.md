# Architecture contract (living document)

Source of intent: `MASTER_SPEC.md`. This file is the **implementation contract** every contributor (human or
agent worker) codes against: layout, module ownership, interfaces, migration numbering, test conventions.
When an interface changes, update this file in the same commit. Architectural decisions go in `docs/adr/`.

## Runtime shape

- One Python 3.14 process (FastAPI + uvicorn, `workers=1`) owns SQLite, the LadybugDB graph, the vault,
  the scheduler and the inference broker. See ADR-0001.
- React + TypeScript + Vite SPA in `frontend/`, built to `frontend/dist`, served same-origin by
  `health_research.app` (`/assets/*` static, every other non-`/api` path → `index.html`).
- API prefix `/api/v1`. Long operations return `202` + id. Progress via SSE at `/api/v1/events`.
- Entry point: `uv run health-research serve --build` (builds the UI if missing, then serves on
  `127.0.0.1:8765`). Other commands: `doctor`, `verify`, `import-fhir`, `demo`, `backup`, `restore`.

## Layout and ownership

| Path | Purpose |
|---|---|
| `src/health_research/config.py` | `Settings` (pydantic-settings, env vars per spec §4.3) |
| `src/health_research/ids.py` | `new_id(prefix)`, `utcnow_iso()`, `sha256_bytes`, `canonical_json`, `canonical_hash` |
| `src/health_research/services.py` | `Services` container + `build_services(settings)`; orchestrator-owned wiring |
| `src/health_research/app.py`, `cli.py` | FastAPI app factory `create_app(settings, services=None)`; Typer CLI |
| `src/health_research/api/__init__.py` | Router registry (orchestrator-owned). Feature routers live in `api/routes_<feature>.py` |
| `domain/common.py` | `Strict`, `TimeRange`, `CodeRef`, `Locator`, `CitationRef`, `Page[T]` |
| `domain/knowledge.py` | Claim/Assertion/Argument/Changeset contracts (§7, §8) |
| `domain/research.py` | `ResearchObjective`, `ResearchResult`, statuses (§9) |
| `operational/db.py` | `Database` (single connection, RLock-serialized, `tx()` = BEGIN IMMEDIATE), migrations |
| `operational/migrations/NNNN_*.sql` | numbered migrations — numbers are **pre-allocated below** |
| `operational/jobs.py` | job queue: claim with lease, heartbeat, deps, waiting/release, recovery |
| `operational/investigations.py` | investigation repository and lifecycle transitions |
| `evidence/vault.py` | content-addressed blob store |
| `evidence/catalog.py` | sources, source versions, status events, acquisition receipts |
| `evidence/citations.py` | citation registry: issue handles when a passage is read; verify citations |
| `connectors/fhir/` | bundle/NDJSON reader, normalization, import runs, coverage, SMART client |
| `literature/` | Europe PMC, PubMed, Crossref providers; query privacy guard |
| `knowledge/graph_db.py` | LadybugDB wrapper: one Database object, serialized writes, DDL migrations |
| `knowledge/service.py` | typed graph operations (create/read/traverse), validation, revision, invalidation |
| `knowledge/publication.py` | cross-store publication intents + reconciliation (§8.6) |
| `inference/` | `broker.py` (central broker), `envelope.py`, `fake.py`, `openai_compat.py`, `pydantic_model.py` |
| `research/` | Pydantic AI harness, tools, context assembly, prompts, orchestrator loop |
| `analysis/` | PEP 723 script runner (bubblewrap isolation) |
| `backup.py` | consistent backup/restore |
| `spikes/` | Phase-0 executable proofs (`uv run python spikes/<name>.py`); results in `docs/compatibility.md` |
| `fixtures/` | synthetic only. `fixtures/fhir/`, `fixtures/literature/`, `fixtures/scenarios/` |
| `tests/unit`, `tests/integration`, `tests/e2e` | pytest; `tests/e2e` drives the built app with Playwright CLI |
| `frontend/src/` | `api/` client + types, `components/`, `views/<View>.tsx`, `styles/` |

## SQLite migration numbers (pre-allocated — do not reuse)

| # | File | Owner slice |
|---|---|---|
| 0001 | `0001_core.sql` | workspaces, app_settings, generation_events (done) |
| 0002 | `0002_evidence.sql` | blobs, sources, source_versions, source_status_events, acquisitions (done) |
| 0003 | `0003_inference.sql` | inference_requests (done) |
| 0004 | `0004_jobs.sql` | investigations, jobs, job_dependencies, research_notes, information_requests (done) |
| 0005 | `0005_fhir.sql` | import_runs, resource_index, resource_versions, coverage, normalized_observations, encounters, documents (done) |
| 0006 | `0006_executions.sql` | executions, tool_effects, agent_sessions (done) |
| 0007 | `0007_publication.sql` | publication_intents, outbox (done) |
| 0008 | `0008_citations.sql` | citation_handles (done) |
| 0009 | `0009_events.sql` | durable event stream (SSE) (done) |
| 0010 | `0010_fhir_timeline_indexes.sql` | timeline lookup indexes (done) |
| 0011 | `0011_connections.sql` | SMART connections (connections-api) (done) |
| 0012 | `0012_connection_error_status.sql` | connections status rebuild (done) |
| 0013 | `0013_aide_home.sql` | suggested answers, workspace_visits (Aide For you) |
| 0014+ | allocate here first | |

Rules: `TEXT` ids from `new_id()`; timestamps ISO-8601 UTC `TEXT`; JSON in `*_json TEXT`; foreign keys on;
add indexes for every lookup column. Migrations run via `Database.migrate()` on startup.

## Core interfaces (signatures are contracts)

### Database
```python
db = Database(path)          # path or ":memory:"
db.migrate() -> list[str]
with db.tx() as conn: conn.execute(...)    # serialized write txn; never await/network inside
db.query(sql, params) -> list[sqlite3.Row]; db.query_one(...) -> Row | None
```

### Evidence vault & catalog (`evidence/`)
```python
class Vault:  # files at <vault_dir>/blobs/sha256/<ab>/<sha256>
    def __init__(self, root: Path, db: Database): ...
    def put(self, data: bytes, media_type: str) -> str           # returns sha256; atomic tmp+fsync+rename; idempotent
    def get(self, sha256: str) -> bytes                           # verifies hash on read
    def exists(self, sha256: str) -> bool
    def verify_all(self) -> list[str]                             # returns problems (missing/corrupt/orphan)

class Catalog:
    def upsert_source(self, workspace_id, kind, origin_namespace, external_key, external_identifiers) -> str  # source_id
    def add_version(self, *, workspace_id, source_id, kind, raw_blob_sha256, media_type,
                    provider_version=None, source_effective_time=None, content_hash=None,
                    parent_source_version_ids=(), acquisition_execution_id=None,
                    access_level="record", acquisition_uri=None) -> tuple[str, bool]   # (version_id, created)
    def get_version(self, version_id) -> SourceVersion
    def latest_version(self, source_id) -> SourceVersion | None
    def add_status_event(self, version_id, status, reported_by, supporting_source_version_id=None, scope=None, note=None) -> str
    def current_status(self, version_id) -> SourceStatus
    def list_versions(self, workspace_id, kind=None, cursor=None, limit=50) -> Page[SourceVersion]
```
`SourceVersion` is the Pydantic model from spec §5.2 (in `domain/evidence.py`). Status values:
`active, corrected, superseded, entered_in_error, retracted, partial_concern, unavailable, unknown`.
Identity: same (source_id, provider_version, content_hash) → reuse version, record acquisition.
Same provider_version + different content → new version + `anomaly` acquisition note (never overwrite).

### Inference broker (`inference/`)
```python
class Priority(IntEnum): INTERACTIVE=0; USER_DIRECTED=1; NORMAL=2; BACKGROUND=3
class ModelRequestEnvelope(BaseModel):
    request_id: str; workspace_id: str | None; job_id: str | None; run_id: str | None
    generation: int | None; model_alias: str; priority: Priority
    messages: list[dict]            # OpenAI chat-format messages
    tools: list[dict] = []          # OpenAI tool schemas
    response_format: dict | None = None
    settings: dict = {}             # temperature, max_tokens, ...
class ModelResponseEnvelope(BaseModel):
    request_id: str; status: Literal['succeeded','failed','cancelled']
    message: dict | None            # OpenAI-format assistant message (content, tool_calls)
    usage: dict | None; error: str | None; latency_ms: int | None; queued_ms: int | None
class ModelTransport(Protocol):
    async def complete(self, env: ModelRequestEnvelope) -> ModelResponseEnvelope
class InferenceBroker:
    def __init__(self, db: Database, transport: ModelTransport, concurrency: int, *, aging_s: float = 30.0,
                 timeout_s: float = 600.0, cancel_cooldown_s: float = 0.0)
    async def submit(self, env) -> ModelResponseEnvelope   # persists, waits for fair slot, records result
    async def cancel(self, request_id) -> None
    def set_concurrency(self, n: int) -> None
    def stats(self) -> dict                                  # pending/running/latency/failures
    def recover_on_startup(self) -> int                      # running → abandoned
```
`FakeTransport` (scripted responses, deterministic) and `OpenAICompatTransport` (httpx, POST
`{base_url}/chat/completions`, Bearer key from settings) implement `ModelTransport`.
`BrokeredModel` (in `inference/pydantic_model.py`) is the Pydantic AI `Model` subclass that routes every
request through the broker — **the only path from Pydantic AI to a model.**

### Graph (`knowledge/graph_db.py`)
```python
class GraphDB:
    def __init__(self, path: Path): ...      # one ladybug.Database per process
    def migrate(self) -> list[str]           # versioned DDL, tracked in a SchemaVersion node table
    def read(self, cypher: str, params: dict | None = None) -> list[dict]
    @contextmanager
    def write(self) -> Iterator[GraphTx]     # serialized (threading lock) BEGIN/COMMIT/ROLLBACK
    def close(self) -> None
class GraphTx:
    def run(self, cypher: str, params: dict | None = None) -> list[dict]
```
No caller outside `knowledge/` composes Cypher.

## Test conventions

- `uv run pytest` runs unit + integration, offline, fake model only. Markers: `live` (needs
  `MODEL_BASE_URL`), `network` (external APIs) — both skipped by default.
- Fixtures: `tests/conftest.py` provides `tmp_settings` (temp `data_dir`) and `db` (migrated temp Database).
- Acceptance tests are named `test_aNN_<slug>` (e.g. `test_a17_broker_concurrency`) so `pytest -k a17` works.
  `docs/STATUS.md` tracks each A01–A30 as implemented / blocked.
- Frontend: `pnpm --dir frontend test` (vitest), `pnpm --dir frontend build`.

## Frontend contract

- Routes: `/` Home, `/investigations`, `/investigations/:id`, `/timeline`, `/knowledge`, `/knowledge/:id`,
  `/evidence`, `/evidence/:versionId`, `/questions`, `/operations`, `/settings`.
- `frontend/src/api/client.ts` — typed `fetch` wrapper `api.get<T>(path)`, `api.post<T>(path, body)`;
  base `/api/v1`. Vite dev server proxies `/api` to `http://127.0.0.1:8765`.
- Design tokens in `frontend/src/styles/tokens.css` (see the UI brief); calm, dense, no percentages for
  qualitative judgments; conspicuous **SYNTHETIC WORKSPACE** banner when workspace kind is synthetic.

## API response notes (extensions)

- Knowledge provenance (`GET /api/v1/workspaces/{w}/knowledge/{id}/provenance` and claim detail roots): each root has
  `path_labels: string[]` (human labels for the derivation path; ids only in tooltips) and
  `citations: (CitationRef & {source_label, status, excerpt})[]` — `excerpt` is ≤ 240 chars of the cited span of the
  *extracted* text (document note text, or a compact summary for structured resources), rendered as text only.
- Investigation trace: execution records carry `parent_execution_id`, `input_refs`, `output_refs`; the UI builds the
  research tree from parent links (agent runs → tool calls / model requests / analyses).
- `GET /api/v1/investigations/{id}/executions?parent=root|<execution_id>&cursor&limit`: `parent=root` lists top-level
  executions, `parent=<id>` lists that node's children; each record has `child_count`. The UI loads children lazily
  when a tree node is opened (pages of ≤ 200, "Load more children").
- Derived publication: when a cited source version has catalog `parent_source_version_ids` (e.g. an analysis output),
  publication materialises the parents as `EvidenceVersion` nodes with `DERIVED_FROM` edges (recursively, idempotent),
  so provenance and independent-root counting reach the original roots.
- `GET /api/v1/ready`: adds `safe_mode {active, reason, recovery[], entered_at}` and `analysis_runner {enabled, reason}`.
- Coverage entries (`timeline.coverage[].types[]`): `errors` is display text or `null`.
