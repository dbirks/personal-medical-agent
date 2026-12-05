import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import Settings from './Settings'
it('renders settings and patches changes', async () => {const data = {model:{mode:'fake',name:'fixture',base_url_configured:false,context_limit:100},data_dir:'/tmp/fixture',editable:{inference_concurrency:2,research_workers:1,auto_discovery:false,external_literature_enabled:false,analysis_execution_enabled:false}}; const fetcher = vi.fn(async (url: string) => new Response(JSON.stringify(url.endsWith('/ready') ? {blockers:['Offline']} : data))); globalThis.fetch = fetcher as typeof fetch; render(<Settings/>); expect(await screen.findByText(/Mode: fake/)).toBeInTheDocument(); fireEvent.change(screen.getByLabelText('Inference concurrency'), {target:{value:'3'}}); fireEvent.click(screen.getByText('Save settings')); await waitFor(() => expect(fetcher).toHaveBeenCalledWith('/api/v1/settings', expect.objectContaining({method:'PATCH',body:expect.stringContaining('"inference_concurrency":3')}))); expect(await screen.findByText('Saved')).toBeInTheDocument()})

const settingsData = {
  model: { mode: 'fake', name: 'fixture', base_url_configured: false, context_limit: 100 },
  data_dir: '/tmp/fixture',
  editable: {
    inference_concurrency: 2,
    research_workers: 1,
    auto_discovery: false,
    external_literature_enabled: false,
    analysis_execution_enabled: false,
  },
}

function readyFetcher(ready: Record<string, unknown>) {
  return vi.fn(async (url: string) =>
    new Response(JSON.stringify(url.endsWith('/ready') ? ready : settingsData)),
  )
}

it('reports a disabled analysis runner with its reason', async () => {
  globalThis.fetch = readyFetcher({
    blockers: [],
    analysis_runner: { enabled: false, reason: 'bubblewrap not found at /usr/bin/bwrap' },
  }) as unknown as typeof fetch
  render(<Settings />)
  expect(await screen.findByText(/Mode: fake/)).toBeInTheDocument()
  expect(await screen.findByText(/bubblewrap not found at \/usr\/bin\/bwrap/)).toHaveTextContent(
    'Analysis runner: Disabled',
  )
})

it('reports an enabled analysis runner', async () => {
  globalThis.fetch = readyFetcher({ blockers: [], analysis_runner: { enabled: true, reason: null } }) as unknown as typeof fetch
  render(<Settings />)
  expect(await screen.findByText('Analysis runner: Enabled')).toBeInTheDocument()
})
