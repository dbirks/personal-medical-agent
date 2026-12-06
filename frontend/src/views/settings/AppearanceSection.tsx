// The "Appearance" settings section: Light / Dark / System theme radios.
import { useTheme, type ThemePref } from '../../theme/ThemeProvider'

const OPTIONS: ReadonlyArray<readonly [ThemePref, string]> = [
  ['light', 'Light'],
  ['dark', 'Dark'],
  ['system', 'System'],
]

export default function AppearanceSection() {
  const { pref, setPref } = useTheme()

  return (
    <section id="appearance" className="card settings-section" aria-labelledby="appearance-heading">
      <h2 id="appearance-heading">Appearance</h2>
      <p className="settings-lead">How Aide looks.</p>
      <fieldset className="settings-theme">
        <legend>Theme</legend>
        {OPTIONS.map(([value, label]) => (
          <label key={value} className="settings-theme__pill">
            <input
              type="radio"
              name="theme"
              value={value}
              checked={pref === value}
              onChange={() => setPref(value)}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <p className="settings-note">System follows your device.</p>
    </section>
  )
}