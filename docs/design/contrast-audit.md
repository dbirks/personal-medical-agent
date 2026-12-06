# Contrast audit: Aide tokens

Computed (not eyeballed) from `frontend/src/styles/tokens.css` per the WCAG 2.x definition:
relative luminance `L = 0.2126 R + 0.7152 G + 0.0722 B` with each sRGB channel linearized
(`c/12.92` if `c ≤ 0.04045`, else `((c+0.055)/1.055)^2.4`), and ratio
`(L_lighter + 0.05) / (L_darker + 0.05)`. Guard test:
`frontend/src/styles/tokens.contrast.test.ts` (`pnpm --dir frontend exec vitest run src/styles/tokens.contrast.test.ts`).

Requirement (`docs/design/aide-brief.md` §6): text ≥ **4.5:1** in both themes; non-text
indicators (focus rings, status dots) ≥ **3.0:1** (WCAG 1.4.11). Dots always carry a text
label, so a non-text miss is a warning, not a blocker — but both were cheap to fix.

## Light theme (`:root, [data-theme="light"]`)

| Pair (fg / bg) | fg | bg | Ratio | Verdict |
|---|---|---|---|---|
| `--text` / `--bg` | #24303c | #f2f6fa | 12.37 | pass |
| `--text` / `--surface` | #24303c | #ffffff | 13.44 | pass |
| `--text` / `--surface-2` | #24303c | #eef4fa | 12.13 | pass |
| `--text-muted` / `--bg` | #4a5866 | #f2f6fa | 6.72 | pass |
| `--text-muted` / `--surface` | #4a5866 | #ffffff | 7.29 | pass |
| `--text-muted` / `--surface-2` | #4a5866 | #eef4fa | 6.58 | pass |
| `--text-subtle` / `--surface` | #5a6876 | #ffffff | 5.71 | pass |
| `--text-subtle` / `--bg` | #5a6876 | #f2f6fa | 5.26 | pass |
| `--text-subtle` / `--surface-sunk` | #5a6876 | #f2f6fa | 5.26 | pass |
| `--link` / `--surface` | #1f5f8f | #ffffff | 6.79 | pass |
| `--link` / `--bg` | #1f5f8f | #f2f6fa | 6.25 | pass |
| `--on-accent` / `--accent` | #0f3a5c | #a9d4f5 | 7.54 | pass |
| `--kind-question-ink` / `--kind-question-bg` | #164a73 | #dcecfa | 7.70 | pass |
| `--kind-changed-ink` / `--kind-changed-bg` | #7a4300 | #ffe6c2 | 6.60 | pass |
| `--kind-finding-ink` / `--kind-finding-bg` | #22603d | #e2f3e8 | 6.49 | pass |
| `--kind-hypothesis-ink` / `--kind-hypothesis-bg` | #45358a | #e4defa | 7.57 | pass |
| `--kind-missing-ink` / `--kind-missing-bg` | #6e4508 | #fdf0db | 7.41 | pass |
| `--synthetic-ink` / `--synthetic-bg` | #6e4508 | #fbe9cc | 7.00 | pass |
| `--for-ink` / `--surface` | #22603d | #ffffff | 7.48 | pass |
| `--against-ink` / `--surface` | #8a3b2e | #ffffff | 7.65 | pass |
| `--for-ink` / `--surface-sunk` | #22603d | #f2f6fa | 6.89 | pass |
| `--against-ink` / `--surface-sunk` | #8a3b2e | #f2f6fa | 7.04 | pass |
| `--text` / `--accent-weak` | #24303c | #e6f1fb | 11.73 | pass |
| `--kind-finding-ink` / `--surface` (FYI strip) | #22603d | #ffffff | 7.48 | pass |
| `--bg` / `--text` (undo toast) | #f2f6fa | #24303c | 12.37 | pass |
| `--accent-strong` / `--surface` (focus ring, ≥3.0) | #3d8fd1 | #ffffff | 3.47 | pass |
| `--ok` / `--surface` (status dot, ≥3.0) | #41a770 | #ffffff | 3.01 | pass (fixed, see below) |
| `--needed` / `--surface` (status dot, ≥3.0) | #3d8fd1 | #ffffff | 3.47 | pass |
| `--pressing` / `--surface` (status dot, ≥3.0) | #c18b22 | #ffffff | 3.01 | pass (fixed, see below) |

## Dark theme (`[data-theme="dark"]`)

| Pair (fg / bg) | fg | bg | Ratio | Verdict |
|---|---|---|---|---|
| `--text` / `--bg` | #e6ebf1 | #14161b | 15.10 | pass |
| `--text` / `--surface` | #e6ebf1 | #1e222a | 13.30 | pass |
| `--text` / `--surface-2` | #e6ebf1 | #2a3039 | 11.09 | pass |
| `--text-muted` / `--bg` | #aab4bf | #14161b | 8.61 | pass |
| `--text-muted` / `--surface` | #aab4bf | #1e222a | 7.58 | pass |
| `--text-muted` / `--surface-2` | #aab4bf | #2a3039 | 6.32 | pass |
| `--text-subtle` / `--surface` | #9aa5b1 | #1e222a | 6.37 | pass |
| `--text-subtle` / `--bg` | #9aa5b1 | #14161b | 7.23 | pass |
| `--text-subtle` / `--surface-sunk` | #9aa5b1 | #15181d | 7.11 | pass |
| `--link` / `--surface` | #9ccbf2 | #1e222a | 9.29 | pass |
| `--link` / `--bg` | #9ccbf2 | #14161b | 10.55 | pass |
| `--on-accent` / `--accent` | #0c2a40 | #8ec5f0 | 8.02 | pass |
| `--kind-question-ink` / `--kind-question-bg` | #b8dcfa | #213649 | 8.68 | pass |
| `--kind-changed-ink` / `--kind-changed-bg` | #f0c27a | #3a2f1c | 7.92 | pass |
| `--kind-finding-ink` / `--kind-finding-bg` | #8fdcae | #1d3328 | 8.36 | pass |
| `--kind-hypothesis-ink` / `--kind-hypothesis-bg` | #cfc4ff | #2e2850 | 8.46 | pass |
| `--kind-missing-ink` / `--kind-missing-bg` | #f0c27a | #3a2f1c | 7.92 | pass |
| `--synthetic-ink` / `--synthetic-bg` | #f0cf93 | #3d2f17 | 8.69 | pass |
| `--for-ink` / `--surface` | #8fdcae | #1e222a | 9.88 | pass |
| `--against-ink` / `--surface` | #f2a99a | #1e222a | 8.29 | pass |
| `--for-ink` / `--surface-sunk` | #8fdcae | #15181d | 11.03 | pass |
| `--against-ink` / `--surface-sunk` | #f2a99a | #15181d | 9.25 | pass |
| `--text` / `--accent-weak` | #e6ebf1 | #1c2b3a | 12.03 | pass |
| `--kind-finding-ink` / `--surface` (FYI strip) | #8fdcae | #1e222a | 9.88 | pass |
| `--bg` / `--text` (undo toast) | #14161b | #e6ebf1 | 15.10 | pass |
| `--accent-strong` / `--surface` (focus ring, ≥3.0) | #8ec5f0 | #1e222a | 8.65 | pass |
| `--ok` / `--surface` (status dot, ≥3.0) | #6fd39b | #1e222a | 8.70 | pass |
| `--needed` / `--surface` (status dot, ≥3.0) | #8ec5f0 | #1e222a | 8.65 | pass |
| `--pressing` / `--surface` (status dot, ≥3.0) | #f0c27a | #1e222a | 9.64 | pass |

## Findings and fixes applied

Every **text** pair passed 4.5:1 in both themes as shipped. Two **non-text** pairs failed in
the light theme (status dots on white). Both were fixed in `tokens.css` with the smallest
HSL-lightness reduction that clears 3.0:1, hue and saturation kept:

| Token | Before | After | Ratio before → after |
|---|---|---|---|
| `--ok` (light) | #5cc08a | #41a770 | 2.24 → 3.01 |
| `--pressing` (light) | #e2b45a | #c18b22 | 1.92 → 3.01 |

Notes:

- Warning (non-blocking): `--ok` and `--pressing` at 3.01 sit just above the 3.0 floor; any
  future tint change to them should re-run the guard test. The dots also carry text labels,
  per the brief's "never colour as the only signal" rule.
- The ring companions (`--ok-ring`, `--pressing-ring`) were left untouched; they are decorative
  halos behind the dots, not in the audited pair list.
- `--needed` and `--accent-strong` share #3d8fd1 in light theme (3.47, passes); no change needed.
- Legacy tokens (`--warn`, `--danger`, `--ok-ink`, `--stale`, `--synthetic`) mirror the kind
  inks and were not re-audited here; the guard test covers the named pairs above only.