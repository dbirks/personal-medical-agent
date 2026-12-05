import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import Evidence from './Evidence'
it('renders evidence and filters by kind and status', async () => { const fetcher = vi.fn(async (url: string) => new Response(JSON.stringify(url.endsWith('/workspaces') ? {items:[{id:'w'}]} : {items:[{id:'v',title:'Fixture source',kind:'fhir',status:'active',access_level:'record',acquired_at:'2026-01-01'}],next_cursor:null}))); globalThis.fetch = fetcher as typeof fetch; render(<MemoryRouter><Evidence/></MemoryRouter>); expect(await screen.findByText('Fixture source')).toBeInTheDocument(); fireEvent.change(screen.getByLabelText('Kind'), {target:{value:'publication'}}); fireEvent.change(screen.getByLabelText('Status'), {target:{value:'active'}}); await waitFor(() => expect(fetcher.mock.calls.some(([url]) => url.includes('kind=publication') && url.includes('status=active'))).toBe(true)) })
