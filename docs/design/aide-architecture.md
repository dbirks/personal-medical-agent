# Aide UI: implementation contract

Binding for every worker on the Aide redesign. The look and copy are in `docs/design/aide-brief.md`.

## Frontend layout

```
frontend/src/
  theme/ThemeProvider.tsx      useTheme() -> { pref: 'light'|'dark'|'system', resolved: 'light'|'dark', setPref }
                               localStorage key 'aide.theme'; sets <html data-theme="light|dark">  (orchestrator)
  styles/tokens.css            Mochi tokens (brief §2) + aliases for legacy names                 (orchestrator)
  styles/fonts.ts              @fontsource imports (Nunito 500-800, JetBrains Mono 400)            (orchestrator)
  styles/aide.css              shared primitives: .btn*, .chip*, .card, .status-line ...           (primitives slice)
  styles/shell.css             top bar, tab bar, synthetic tag, page containers                   (shell slice)
  components/aide/             shared primitives, one file each + one test each                   (primitives slice)
    Mascot.tsx                 <Mascot mood="awake|content|asleep" size={number} />
    KindChip.tsx               <KindChip kind="question|changed|finding|hypothesis|noticed|needs_you|waiting|dead_end|contested|stale|observation|gap|supported">{label?}</KindChip>
    StatusLine.tsx             <StatusLine tone="needed|pressing|ok|none" centered?>{h1 text}</StatusLine>
    Button.tsx                 <Button variant="primary|secondary|quiet" .../> ; <ButtonLink to variant/>
    SourceBox.tsx              <SourceBox meta="Clinic note · 2 Apr 2025 · your record" quote="…" to="/records/source/:id" />
    AppraisalChips.tsx         <AppraisalChips items={[{label:'Plausible', value:'yes'}, {label:'Missing', value:'…', missing:true}]} />
    StepList.tsx               <StepList steps={[{id, label, state:'done|now|queued|dead_end', meta?, reopen?}]} />
    ActivityStrip.tsx          <ActivityStrip titles={string[]} to="/research" />
    FyiStrip.tsx               <FyiStrip text to />
    QuestionRow.tsx            <QuestionRow question={HomeQuestion} onAnswer(text) onSkip() busy? />
    HeroCard.tsx               <HeroCard question={HomeQuestion} onAnswer onSkip whyTo />
    AskBox.tsx                 <AskBox onAsk(text) busy? />  (pill input + submit)
  components/shell/            (shell slice)
    TopBar.tsx                 logo (Mascot awake 30px + "Aide"), nav pills, search button (opens SearchDialog), settings link
    MobileTabBar.tsx           <720px bottom bar, same 4 destinations, icon + label
    SyntheticTag.tsx           fixed bottom-left pill "Synthetic data" only when workspace.kind === 'synthetic'
    SearchDialog.tsx           ⌘K / Ctrl+K dialog: ask box + quick links to the 4 areas and Settings
  components/Layout.tsx        TopBar + <main class="page"> + MobileTabBar + SyntheticTag + SafeModeBanner
  views/ForYou.tsx             For you (wave 2)
  views/research/…             Research (wave 3)
  views/knowledge/…            Knowledge (wave 4)
  views/records/…              Records (wave 5)
  views/Settings.tsx           Settings (wave 6)
  api/home.ts                  types + hooks for the home summary (wave 2)
```

Page containers: `.page` (padding 32/24 desktop, 20/16 mobile), `.page-narrow` (max-width `--content-w`),
`.page-wide` (max-width `--wide-w`), both centered.

## Routes

| Path | View |
|---|---|
| `/` | ForYou |
| `/research` , `/research/:id` | Research (outline + focus) |
| `/knowledge` , `/knowledge/:id` | Knowledge (Read / Map; `:id` = claim detail) |
| `/records` , `/records/timeline` , `/records/source/:versionId` | Records (drawers / timeline / passage viewer) |
| `/settings` | Settings (sections: connections, engine, backups, appearance, workspaces) |

Redirects (keep forever): `/questions → /`, `/investigations → /research`, `/investigations/:id → /research/:id`,
`/timeline → /records/timeline`, `/evidence → /records`, `/evidence/:versionId → /records/source/:versionId`,
`/operations → /settings#engine`. Until a wave replaces a view, the new route renders the old view.

## Backend: home summary (wave 2)

Migration `0013_aide_home.sql` (orchestrator): `information_requests.suggested_answers_json TEXT NOT NULL DEFAULT '[]'`;
table `workspace_visits(workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id), last_seen_at TEXT, previous_seen_at TEXT)`.

`request_information` tool gains `suggested_answers: list[str] | None` (≤6 items, ≤120 chars each).

`GET /api/v1/workspaces/{w}/home` → `HomeSummary`:

```jsonc
{
  "state": "needed" | "not_pressing" | "nothing_needed" | "idle",
  "needed_count": 2,                      // blocking questions + required actions
  "questions": [HomeQuestion],            // open, grouped as the inbox groups them; blocking first, then oldest
  "actions": [{ "kind": "reconnect", "connection_id": "…", "title": "Reconnect MyChart", "reason": "…" }],
  "running": [RunningThread],             // investigations queued|running|waiting, newest activity first, max 6
  "fyi": [{ "investigation_id": "…", "text": "…", "outcome": "answered", "completed_at": "…" }],  // ≤2
  "idle_facts": {
    "last_finished": { "investigation_id": "…", "title": "…", "outcome": "inconclusive", "completed_at": "…" } | null,
    "records": { "last_sync_at": "…" | null, "connection_status": "connected" | "needs_reauth" | null, "source_count": 3 },
    "dead_ends_waiting": 1               // completed with reopening_conditions and outcome inconclusive|blocked|not_investigable
  },
  "last_seen_at": "…" | null              // previous visit (what FYI is "since")
}
HomeQuestion = { "id", "request_ids": [], "question", "reason" /* motivation */, "suggested_answers": [],
                 "blocking_investigation_ids": [], "blocking_titles": [], "blocking": bool, "created_at" }
RunningThread = { "investigation_id", "title" /* objective.question */, "origin": "you_asked" | "noticed",
                  "breadcrumb": ["root title", "…parent titles"], "status", "right_now": "Searching your records" | null,
                  "updated_at" }
```

State rule, in order: any blocking question or action → `needed`; any open question → `not_pressing`; any
investigation queued/running/waiting → `nothing_needed`; else `idle`.

FYI rule: investigations completed after `last_seen_at` (or in the last 7 days when null) with outcome `answered`
or `partially_answered` and at least one published claim; never mode `discovery` hypotheses without claims; max 2.

`POST /api/v1/workspaces/{w}/home/seen` → `{ "last_seen_at" }` moves last_seen_at to previous_seen_at (only if
older than 30 minutes, so a reload doesn't erase FYI) and stamps now. The UI calls it once per For you visit.

`right_now` comes from the investigation's latest execution of type tool/model: `search_records` → "Searching
your records", `search_literature` → "Reading papers", `run_python` → "Running an analysis",
`publish_finding`/`propose_knowledge_changes` → "Writing up a finding", `request_information` → "Waiting on you",
model calls → "Thinking it through"; none → status-based ("Queued", "Waiting").

## Backend: branch view and passages (waves 3 and 5)

- `GET /api/v1/investigations/{id}/branch`: the Research branch view (kind, state, breadcrumb, appraisal words,
  sources `toward` / `away`, merged steps, `would_change`). Each source has a plain `quote` and a `highlight`: text
  that occurs verbatim in the raw source. For a FHIR JSON citation the quote is a one-line summary
  (`connectors/fhir/summary.py`) and the highlight is the coded concept's display; for text it is the cited span.
  Research links a source to `/records/source/<id>?q=<highlight>`.
- `GET /api/v1/evidence/{version_id}/summary?workspace_id=`: `{summary, resource_type}`; the passage page leads with
  the summary and puts the raw record in a details element (open when arriving with a citation).
- `GET /api/v1/evidence/{version_id}/passage?q=`: overlapping match windows are merged, so a highlight never repeats
  text.

## Tests

Every component and view: a vitest test file beside it. Backend: `tests/integration/test_home_summary.py`.
Screenshots: `scripts/aide_screens.sh` (wave 1) renders each route in light/dark at 1280 and 390 wide.
