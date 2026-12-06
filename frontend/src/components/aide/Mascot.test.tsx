import { render } from '@testing-library/react'
import type { ReactElement } from 'react'
import { describe, expect, it } from 'vitest'
import Mascot from './Mascot'

const CONTENT_EYES = 'M14 24q2-2 4 0M26 24q2-2 4 0'
const ASLEEP_EYES = 'M13 25h5M26 25h5'
const MOUTH = 'M20 28q2 2 4 0'

function svg(ui: ReactElement): SVGSVGElement {
  const { container } = render(ui)
  return container.querySelector('svg') as SVGSVGElement
}

function paths(root: Element, d: string): number {
  return root.querySelectorAll(`path[d="${d}"]`).length
}

describe('Mascot', () => {
  it('draws two dot eyes and a mouth when awake', () => {
    const root = svg(<Mascot mood="awake" />)
    expect(root.querySelectorAll('circle')).toHaveLength(2)
    expect(paths(root, MOUTH)).toBe(1)
    expect(paths(root, ASLEEP_EYES)).toBe(0)
  })

  it('draws ^ ^ eyes and a mouth when content', () => {
    const root = svg(<Mascot mood="content" />)
    expect(paths(root, CONTENT_EYES)).toBe(1)
    expect(paths(root, MOUTH)).toBe(1)
    expect(root.querySelectorAll('circle')).toHaveLength(0)
  })

  it('draws flat eyes and two z marks, and no mouth, when asleep', () => {
    const root = svg(<Mascot mood="asleep" />)
    expect(paths(root, ASLEEP_EYES)).toBe(1)
    expect(root.querySelectorAll('.mascot-z')).toHaveLength(2)
    expect(paths(root, MOUTH)).toBe(0)
  })

  it('defaults to awake and decorative', () => {
    const root = svg(<Mascot />)
    expect(root).toHaveAttribute('aria-hidden', 'true')
    expect(root).not.toHaveAttribute('role')
    expect(root.querySelectorAll('circle')).toHaveLength(2)
  })

  it('becomes an announced image when given a title', () => {
    const root = svg(<Mascot mood="content" title="Aide is content" />)
    expect(root).toHaveAttribute('role', 'img')
    expect(root).not.toHaveAttribute('aria-hidden')
    expect(root.querySelector('title')?.textContent).toBe('Aide is content')
  })

  it('keeps the 44×40 aspect ratio at any size', () => {
    const root = svg(<Mascot size={30} />)
    expect(root).toHaveAttribute('viewBox', '0 0 44 40')
    expect(root.getAttribute('width')).toBe('30')
    expect(Number(root.getAttribute('height'))).toBeCloseTo(30 * (40 / 44), 4)
  })
})
