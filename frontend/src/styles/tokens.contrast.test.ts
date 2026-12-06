// @vitest-environment node
/// <reference types="node" />
// Guard test for Aide token contrast (docs/design/aide-brief.md §6): text pairs must reach
// WCAG AA 4.5:1 in both themes; non-text indicator pairs must reach 3.0:1. See
// docs/design/contrast-audit.md for the audited ratios and the fix history.
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const css = readFileSync(new URL('./tokens.css', import.meta.url), 'utf8')

/** Extract the declarations inside one selector block, e.g. `[data-theme="dark"] { ... }`. */
function themeBlock(selector: string): Record<string, string> {
  const start = css.indexOf(selector + ' {')
  if (start === -1) throw new Error(`selector not found: ${selector}`)
  const open = css.indexOf('{', start)
  const close = css.indexOf('}', open)
  const body = css.slice(open + 1, close)
  // Several declarations may share a line ("--a: #x; --b: #y;"), so match globally.
  const tokens: Record<string, string> = {}
  for (const m of body.matchAll(/(--[\w-]+):\s*(#[0-9a-fA-F]{3,8})\s*;/g)) {
    tokens[m[1]!.slice(2)] = m[2]!
  }
  return tokens
}

const themes = {
  light: themeBlock(':root, [data-theme="light"]'),
  dark: themeBlock('[data-theme="dark"]'),
} as const
type ThemeName = keyof typeof themes

/** WCAG 2.x relative luminance (sRGB). */
function luminance(hex: string): number {
  let h = hex.slice(1)
  if (h.length === 3) h = h.split('').map((c) => c + c).join('')
  const [r, g, b] = [0, 2, 4]
    .map((i) => parseInt(h.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

/** WCAG contrast ratio between two token colors. */
function contrast(fgToken: string, bgToken: string, theme: ThemeName): number {
  const tokens = themes[theme]
  const l1 = luminance(tokens[fgToken]!)
  const l2 = luminance(tokens[bgToken]!)
  const [hi, lo] = l1 > l2 ? [l1, l2] : [l2, l1]
  return (hi + 0.05) / (lo + 0.05)
}

/** [foreground token, background token]; order matters only for reading. */
const textPairs: Array<[string, string]> = [
  ['text', 'bg'],
  ['text', 'surface'],
  ['text', 'surface-2'],
  ['text-muted', 'bg'],
  ['text-muted', 'surface'],
  ['text-muted', 'surface-2'],
  ['text-subtle', 'surface'],
  ['text-subtle', 'bg'],
  ['text-subtle', 'surface-sunk'],
  ['link', 'surface'],
  ['link', 'bg'],
  ['on-accent', 'accent'],
  ['kind-question-ink', 'kind-question-bg'],
  ['kind-changed-ink', 'kind-changed-bg'],
  ['kind-finding-ink', 'kind-finding-bg'],
  ['kind-hypothesis-ink', 'kind-hypothesis-bg'],
  ['kind-missing-ink', 'kind-missing-bg'],
  ['synthetic-ink', 'synthetic-bg'],
  ['for-ink', 'surface'],
  ['against-ink', 'surface'],
  ['for-ink', 'surface-sunk'],
  ['against-ink', 'surface-sunk'],
  ['text', 'accent-weak'],
  ['kind-finding-ink', 'surface'],
  ['kind-finding-ink', 'kind-finding-bg'], // FYI text also sits on the finding tint
  ['bg', 'text'], // undo toast: text as background, bg as text
]

/** Non-text UI indicators (focus rings, status dots): WCAG 1.4.11, 3.0:1. */
const nonTextPairs: Array<[string, string]> = [
  ['accent-strong', 'surface'], // focus ring
  ['ok', 'surface'], // status dot
  ['needed', 'surface'],
  ['pressing', 'surface'],
]

describe('token contrast (aide-brief §6)', () => {
  it.each(Object.keys(themes) as ThemeName[])('both themes define every token used by the pairs', (theme) => {
    const tokens = themes[theme]
    const used = [...textPairs, ...nonTextPairs].flat()
    for (const name of used) expect(tokens[name], `${theme} missing --${name}`).toBeDefined()
  })

  it.each(textPairs.flatMap(([fg, bg]) => (Object.keys(themes) as ThemeName[]).map((theme) => ({ fg, bg, theme }))))(
    '$theme: $fg on $bg >= 4.5:1',
    ({ fg, bg, theme }) => {
      expect(contrast(fg, bg, theme), `--${fg} on --${bg} (${theme})`).toBeGreaterThanOrEqual(4.5)
    },
  )

  it.each(nonTextPairs.flatMap(([fg, bg]) => (Object.keys(themes) as ThemeName[]).map((theme) => ({ fg, bg, theme }))))(
    '$theme: $fg on $bg >= 3.0:1 (non-text)',
    ({ fg, bg, theme }) => {
      expect(contrast(fg, bg, theme), `--${fg} on --${bg} (${theme})`).toBeGreaterThanOrEqual(3.0)
    },
  )
})