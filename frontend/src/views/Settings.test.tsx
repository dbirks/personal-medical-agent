import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import Settings from './Settings'
it('renders settings and patches changes', async () => {const data = {model:{mode:'fake',name:'fixture',base_url_configured:false,context_limit:100},data_dir:'/tmp/fixture',editable:{inference_concurrency:2,research_workers:1,auto_discovery:false,external_literature_enabled:false,analysis_execution_enabled:false,model_reasoning_effort:'medium'}}; const fetcher = vi.fn(async (url: string) => new Response(JSON.stringify(url.endsWith('/ready') ? {blockers:['Offline']} : data))); globalThis.fetch = fetcher as typeof fetch; render(<Settings/>); expect(await screen.findByText(/Mode: fake/)).toBeInTheDocument(); fireEvent.change(screen.getByLabelText('Inference concurrency'), {target:{value:'3'}}); fireEvent.click(screen.getByText('Save settings')); await waitFor(() => expect(fetcher).toHaveBeenCalledWith('/api/v1/settings', expect.objectContaining({method:'PATCH',body:expect.stringContaining('"inference_concurrency":3')}))); expect(await screen.findByText('Saved')).toBeInTheDocument()})

it('renders the reasoning effort select with the current value from the API', async () => {
  globalThis.fetch = readyFetcher({ blockers: [], analysis_runner: { enabled: true, reason: null } }) as unknown as typeof fetch
  render(<Settings />)
  const select = await screen.findByLabelText('Reasoning effort')
  expect(select).toHaveValue('medium')
})

it('patches model_reasoning_effort when saving a new reasoning effort', async () => {
  const fetcher = readyFetcher({ blockers: [], analysis_runner: { enabled: true, reason: null } })
  globalThis.fetch = fetcher as unknown as typeof fetch
  render(<Settings />)
  const select = await screen.findByLabelText('Reasoning effort')
  fireEvent.change(select, { target: { value: 'high' } })
  fireEvent.click(screen.getByText('Save settings'))
  await waitFor(() =>
    expect(fetcher).toHaveBeenCalledWith(
      '/api/v1/settings',
      expect.objectContaining({
        method: 'PATCH',
        body: expect.stringContaining('"model_reasoning_effort":"high"'),
      }),
    ),
  )
})

const settingsData = {
  model: { mode: 'fake', name: 'fixture', base_url_configured: false, context_limit: 100 },
  data_dir: '/tmp/fixture',
  editable: {
    inference_concurrency: 2,
    research_workers: 1,
    auto_discovery: false,
    external_literature_enabled: false,
    analysis_execution_enabled: false,
    model_reasoning_effort: 'medium',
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

it('renders Record connections panel in Settings', async () => {
  globalThis.fetch = vi.fn(async (url: string) => {
    if (url.endsWith('/ready')) {
      return new Response(JSON.stringify({ blockers: [], analysis_runner: { enabled: true, reason: null } }))
    }
    if (url.endsWith('/workspaces')) {
      return new Response(JSON.stringify({ items: [{ id: 'ws-1', name: 'Fixture', kind: 'synthetic' }] }))
    }
    if (url.endsWith('/connections')) {
      return new Response(
        JSON.stringify({
          items: [
            {
              id: 'conn-1',
              workspace_id: 'ws-1',
              provider_base: 'https://sandbox.example.org/R4',
              provider_host: 'sandbox.example.org',
              patient_id: 'pat-1',
              scopes: ['patient/Patient.read'],
              status: 'connected',
              created_at: '2026-12-05T01:00:00Z',
              last_sync_at: null,
              last_error: null,
            },
          ],
        }),
      )
    }
    return new Response(JSON.stringify(settingsData))
  }) as unknown as typeof fetch

  render(<Settings />)
  expect(await screen.findByRole('heading', { name: 'Record connections' })).toBeInTheDocument()
  expect(await screen.findByText('sandbox.example.org')).toBeInTheDocument()
  expect(await screen.findByText(/Mode: fake/)).toBeInTheDocument()
})
