import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import Home from './Home'
it('renders profile with qualitative assessments and no percentages', async () => {globalThis.fetch = vi.fn(async (url: string) => new Response(JSON.stringify(url.endsWith('/workspaces') ? {items:[{id:'w'}]} : {workspace_id:'w',medications:[{claim_id:'c',statement:'Fixture statement',assessment:'provisionally_supported',staleness:'stale',evidence_count:2}],coverage:[{status:'partial'}],active_investigations:{running:1,waiting:0,queued:0,top:[]},open_questions:1,recent_changes:[],hypotheses_detail_count:1,limitations:['Fixture limitation']}))) as typeof fetch; const {container} = render(<MemoryRouter><Home/></MemoryRouter>); expect(await screen.findByText('Fixture statement')).toBeInTheDocument(); expect(screen.getByText('Provisionally supported')).toBeInTheDocument(); expect(container.textContent).not.toContain('%')})
