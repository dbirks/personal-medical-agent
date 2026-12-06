# Aide: UI design handoff

This brief replaces the current UI's look and structure. It is self-contained. Product rules in
`MASTER_SPEC.md` §16 still apply and take precedence where this brief is silent. Implementation contract:
`docs/design/aide-architecture.md`.

---

## 1. Name and personality

- **Product name: Aide.** Use it in the top bar, `<title>`, the PWA/app name and the README heading. The
  Python package and CLI (`health-research`) keep their names for now; only user-facing text changes.
- **Personality: an executive assistant.** It works quietly, brings things to you only when it needs you,
  and tells you plainly when it doesn't. When you go looking, every detail is there to inspect.
- **Look: "Mochi".** Soft, rounded, pillowy surfaces, light blue, friendly but calm. The dark theme follows
  the same structure with a moodier, quieter feel.

### Voice

- First person, short and calm: "I need you for one thing." "Nothing needed from you." "I'm not
  researching anything right now."
- Always say plainly whether the user is needed. Never make them work out whether they're needed.
- Never sound alarming or diagnostic. Say "hypothesis", "finding", "contested" and "gap", never "you have X".
- Name the reason for every ask: "I'm stuck on 2 investigations until you answer."
- Make clear the user's answer is recorded as their own observation, not as fact.
- "Not medical advice" and the care notice stay where the spec puts them. Make them quiet, never remove them.

---

## 2. Design tokens

`frontend/src/styles/tokens.css` holds them (light, dark, and shared scales). The theme follows
`prefers-color-scheme` by default, plus a user toggle (Light / Dark / System) in Settings, applied as
`data-theme="light|dark"` on `<html>`.

Fonts: self-hosted Nunito (500, 600, 700, 800) and JetBrains Mono (400) via `@fontsource` packages bundled by
Vite. The app must work offline (spec A01), so no font CDN at runtime.

Never use colour as the only signal: every tint carries a text label ("Contested", "Question", and so on).

---

## 3. Components

| Component | Spec |
|---|---|
| **Top bar** | Logo (mascot + "Aide", 18px/800) left; nav pills right; round search button (38px, opens ⌘K); settings/avatar. Active nav pill: `--surface` fill + `--shadow-soft`, 800 weight. Inactive: text only, `--text-muted`, 600. |
| **Mobile nav** | Under 720px: bottom tab bar with the same 4 destinations, icon + label, 56px tall plus safe-area inset. Search stays in the top bar. |
| **Status line** | 14px dot with a 6px ring in the state colour, then an h1 sentence. The first thing on For you, always. |
| **Hero card** | `--r-hero`, `--shadow-card`, padding 30/32. Kind chip → reason line → title (`--fs-hero`/800) → context → quick answers → footer links. |
| **Kind chip** | Pill, 13px/800, kind tint bg/ink. Kinds: Question, Changed, Finding, Hypothesis · exploring, I noticed this, Needs you, Waiting, Dead end. |
| **Primary button** | Pill, 38–42px tall, `--accent` fill, `--on-accent` text, 800, `--shadow-button`. |
| **Secondary button** | Pill, `--surface-2` fill, `--text`, 700. |
| **Quiet button** | Transparent, `--text-subtle`, 600 ("Skip", "Later"). |
| **Quick-answer chips** | Secondary buttons, 32–38px tall, wrapping row. The suggested answer can be primary. On touch, pad the hit area to 44px. |
| **Question row** | Inline answerable question: title (17px/800), reason line (13px subtle), answer chips or a pill text input + Save. Rows share one card, separated by `--border`. |
| **Source box** | `--surface-sunk`, radius 18, padding 12/14. Meta line (12px subtle: "Clinic note · 2 Apr 2025 · ¶4 · your record"), then the quoted passage. The whole box links to the passage viewer. |
| **Appraisal chips** | Small pills on `--surface-2`: **Plausible:** … · **Applies to you:** … · **Evidence:** … · **Missing:** … (the Missing chip uses the missing tint). Words only, never numbers. |
| **Activity strip** | Pill bar at the bottom of For you: green dot + "Researching: A · B" + "See what I'm doing →". |
| **FYI strip** | Rounded row, finding tint, "FYI" mini-chip, one sentence, "Read it". |
| **Step list** | Rows with a status glyph: ✓ done (ok), ● now (accent-strong), ○ queued (subtle), ✕ dead end (subtle, with its reopen condition). Right column: done/now/queued/age. |
| **Thread outline** | Indented tree with 2px guide lines. Current path open; the current node in an accent pill with a running dot; siblings folded into a "+N more · names" chip; other roots collapsed (▸). |
| **Mascot** | Mochi blob SVG. Moods: *awake* (dots for eyes), *content* (^ ^ eyes, for "nothing needed"), *asleep* (flat eyes + "z z", for idle). Use it as the logo and in empty/idle states only; never decorate data with it. |
| **Synthetic tag** | Only when the active workspace is synthetic: a small fixed pill bottom-left, `--synthetic-bg/ink`, "Synthetic data". Nothing at all for the personal workspace. |

Mascot SVG (`viewBox="0 0 44 40"`; fill uses `--accent`, features use `--text`):

```html
<svg viewBox="0 0 44 40" aria-hidden="true">
  <ellipse cx="22" cy="22" rx="20" ry="16" fill="var(--accent)"/>
  <ellipse cx="16" cy="15" rx="7" ry="4" fill="#fff" opacity=".75"/>
  <!-- awake --><circle cx="16" cy="24" r="1.8" fill="var(--text)"/><circle cx="28" cy="24" r="1.8" fill="var(--text)"/>
  <!-- content: <path d="M14 24q2-2 4 0M26 24q2-2 4 0" stroke="var(--text)" stroke-width="1.6" fill="none" stroke-linecap="round"/> -->
  <!-- asleep:  <path d="M13 25h5M26 25h5" stroke="var(--text)" stroke-width="1.6" stroke-linecap="round"/> plus small "z" marks -->
  <path d="M20 28q2 2 4 0" stroke="var(--text)" stroke-width="1.6" fill="none" stroke-linecap="round"/>
</svg>
```

---

## 4. Information architecture

| Nav | Answers | Replaces current routes |
|---|---|---|
| **For you** `/` | "Am I needed?" | `/` (Home), `/questions` (folded in) |
| **Research** `/research` | "What are you doing, and what did you do?" | `/investigations`, `/investigations/:id` |
| **Knowledge** `/knowledge` | "What do you think is true about me, and how does it connect?" | `/knowledge`, `/knowledge/:id` |
| **Records** `/records` | "Show me the original." | `/timeline`, `/evidence`, `/evidence/:versionId` |
| Settings (avatar menu) | Connections, the research engine, backups, theme | `/settings`, `/operations` |

Keep old routes as redirects. Everywhere: the ask box, ⌘K search, and "what changed since you were here".

---

## 5. Screens

### 5.1 For you: four states

Pick the state from data, in this order. Exactly one applies.

| State | Condition | Status line (dot) |
|---|---|---|
| **Needed** | Any pending question that blocks one or more waiting investigations, or a required action (connection needs reauth) | "Yes, I need you for one thing." / "…for N things." (needed) |
| **Not pressing** | Only non-blocking questions pending | "Nothing pressing." plus a lead line: "A few questions if you're free. None of them are blocking me, and skipping is fine." (pressing) |
| **Nothing needed** | No questions; one or more investigations running or queued | "Nothing needed from you." (centered, content mascot, no dot) |
| **Idle** | No questions, nothing running | "Nothing needed. I'm not researching anything right now." (centered, asleep mascot) |

**Needed layout** (single column, `--content-w`):
1. Status line.
2. **One hero card** for the highest-priority item: kind chip and reason ("I'm stuck on 2 investigations until
   you answer"); title (the question); context (the conflicting sources quoted with locators, plus "Your answer is
   saved as your own observation, not as fact"); quick-answer chips (from the question's suggested answers, or
   freeform); footer: "Type an answer instead" · "Why I'm asking →" (opens the related branch in Research).
   Answering calls `POST /questions/{id}/answer` and moves to the next item (optimistic, with undo).
3. "Not urgent, if you have a minute": remaining items as **question rows**, answerable inline.
4. Activity strip, pinned to the bottom of the content.

**Not pressing layout:** status line + lead → **all** non-blocking questions as question rows in one card,
answerable inline with Skip on each. Then the FYI strip (if any), then the activity strip.

**Nothing needed layout:** centered mascot (content) + status line + "I'll put anything that needs you right
here. Meanwhile, here's what I'm working on." → a card per running thread (origin chip "You asked" or "I
noticed this", breadcrumb, title, running dot, "Right now: …" line from the latest execution step, optional
sparkline; links to the branch view) → actions: primary "Ask me something", secondary "What did I find lately?".

**Idle layout:** centered asleep mascot + status line + "Everything open is either settled or waiting on new
records. I'll start again when something changes, or when you ask." → actions "Ask me something" and "Look for
something new" (manual discovery) → a small facts card: last finished (with outcome), records sync and
coverage, dead ends waiting to reopen.

**FYI rule** (notification restraint, spec §15.1 / A26): at most one or two FYI lines, only for completed
findings or meaningful supported changes since the last visit. Never for hypotheses or low-value branches.

### 5.2 Ask box

A pill input, "Ask about your health…", at the bottom of For you on every state, and in ⌘K everywhere. For now
the ask box creates a directed investigation (showing the care notice, A30). A later routing endpoint
(`POST /workspaces/{w}/ask` → quick answer / investigation / "I don't know" / file for later) is a follow-up.

### 5.3 Research

Two-pane on desktop (thread outline 260–320px + focus pane); on mobile the outline becomes a drawer or
breadcrumb.

- **Thread outline:** all roots. Current path open, current node highlighted; siblings fold into "+N more";
  settled threads collapse under "▸ Settled · N". Waiting nodes show "needs you" or "waiting".
- **Branch focus:** breadcrumb; header card (kind chip **Hypothesis · exploring** or **Finding · <outcome>**, a
  "Not a finding." note for hypotheses, age and running/waiting/paused state, title, "Why I'm looking: …",
  appraisal chips); two columns **Pointing toward it** / **Pointing away** of source boxes (general-knowledge
  sources marked as such, limits inline); **Under this branch:** the step list and "Full trace (N steps)",
  lazy-loaded from `/investigations/{id}/executions`; **Would change this:** strip in `--accent-weak` with "I
  have this" (adds an observation) and "Pause branch".
- **Finding card** (spec §16.3): question; outcome (answered / partially / inconclusive / blocked); evidence for
  and against; limits and alternatives; gaps; research summary; why it ended; "Reopen if".
- **Dead ends and paused:** listed with date, coverage and reopen conditions. "Not found" is never shown as
  "doesn't exist".

### 5.4 Knowledge

One tab with a segmented toggle, **Read | Map**.

- **Read: "About you".** The profile projection by topic (medications, problems/history, results,
  procedures, allergies, immunizations) as plain statements, each linking to its claim version and evidence.
  Per-item flags as kind chips: contested · stale · your observation · gap. Generated date and stale state
  visible. Per-item actions: "That's wrong" (attributed correction + challenge, never overwrites the original)
  and "Tell me more" (starts an investigation).
- **Map.** A bounded graph neighbourhood around a selected claim or topic, with relation filters, an equivalent
  list view, and revision history per claim.

### 5.5 Records ("the file cabinet")

- **Drawers by source:** MyChart, Uploads, Papers, Your answers. Each drawer has counts and its last sync.
- **Coverage panel:** complete or partial by resource type, and sync status.
- **Timeline:** everything over time, filterable by type; documented and effective dates distinct.
- **Passage viewer:** the original artifact with the cited passage highlighted, plus version and status. Every
  source box elsewhere deep-links here.

### 5.6 Settings

Connections (the guided MyChart flow); Research engine (model readiness, reasoning effort, queue and
concurrency, overnight auto-discovery toggle, pause all / emergency stop); Backups; Appearance (Light / Dark /
System); Workspaces.

---

## 6. Rules to keep

- Never show a confidence percentage or a certainty progress bar. Research *progress* (steps) is fine, but
  keep it visibly separate from *certainty*.
- A finished investigation can be inconclusive. Say so plainly.
- Hypotheses stay in Research and never surface on For you as findings.
- Dates, versions, coverage and stale state are visible wherever they matter.
- The user's input is always attributed and never treated as truth automatically.
- Accessibility: real `<button>`/`<a>`/`<input>` + `<label>`, visible focus rings (2px `--accent-strong`
  outline, 2px offset), keyboard reachable, 4.5:1 text contrast in both themes, colour never the only signal.
- Responsive from 360px: For you is designed mobile-first; the Research and Knowledge panes stack.

The copy in this brief (status lines, reasons, button labels) is intended as final unless it reads wrong in
context.
