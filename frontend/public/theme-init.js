// Apply the saved Aide theme before first paint (no flash). ThemeProvider takes over after mount.
try {
  var p = localStorage.getItem('aide.theme')
  var d = p === 'dark' || ((!p || p === 'system') && matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.dataset.theme = d ? 'dark' : 'light'
} catch (e) {}
