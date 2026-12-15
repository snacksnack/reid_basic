// RC1-828: markdown copies of the site's pages.

import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  SITE_PAGES,
  markdownPathFor,
  renderLlmsFull,
  renderProjectPage,
  renderWorkPage,
  renderResumePage,
} from '../src/data/pageMarkdown'
import { WORK_GROUPS, WORK_ROWS } from '../src/data/workIndex'

// The routes App.tsx serves: '/' plus every key of its PAGES map.
const appSource = readFileSync(join(__dirname, '..', 'src', 'App.tsx'), 'utf8')
const appRoutes = [
  '/',
  ...[...appSource.matchAll(/^\s+'(\/[^']*)':\s*\(\)\s*=>/gm)].map((m) => m[1]),
]

describe('route coverage', () => {
  it('finds the App.tsx routes', () => {
    expect(appRoutes).toContain('/work')
    expect(appRoutes.length).toBeGreaterThan(2)
  })

  it('has a markdown copy for every App.tsx route', () => {
    const covered = new Set(SITE_PAGES.map((p) => p.path))
    for (const route of appRoutes) expect(covered, route).toContain(route)
  })

  it('maps routes to .md paths', () => {
    expect(markdownPathFor('/')).toBe('/index.md')
    expect(markdownPathFor('/work')).toBe('/work.md')
    expect(markdownPathFor('/projects/launch-planner/')).toBe('/projects/launch-planner.md')
    for (const p of SITE_PAGES) expect(p.mdPath).toBe(markdownPathFor(p.path))
  })
})

describe('rendered pages', () => {
  it('renders every page as non-empty markdown with an h1', () => {
    for (const p of SITE_PAGES) expect(p.render(), p.path).toMatch(/^# \S/)
  })

  it('/work lists every group and every row', () => {
    const md = renderWorkPage()
    for (const g of WORK_GROUPS) expect(md).toContain(`## ${g.label}`)
    for (const r of WORK_ROWS) expect(md).toContain(`### ${r.content.name}`)
  })

  it('the resume copy carries the summary and every employer', () => {
    const md = renderResumePage()
    expect(md).toContain('## Summary')
    expect(md).toContain('Zeta Global')
    expect(md).toContain('Cheetah Digital')
  })

  it('labels diagram sample data as illustrative', () => {
    const md = renderProjectPage('/projects/x', {
      name: 'X',
      lead: 'Does a thing.',
      findings: [{ severity: 'high', message: 'Token in log' }],
      pipeline: [{ key: 'one', title: 'Step one', blurb: 'Runs first.' }],
    })
    const [real, sample] = md.split('## Illustrative example')
    expect(real).toContain('- **Step one**: Runs first.')
    expect(real).not.toContain('key: one')
    expect(real).not.toContain('Token in log')
    expect(sample).toContain('Token in log')
  })
})

describe('llms-full.txt', () => {
  it('is llms.txt followed by every page', () => {
    const full = renderLlmsFull('# Guide\n')
    expect(full.startsWith('# Guide')).toBe(true)
    for (const p of SITE_PAGES) expect(full).toContain(p.mdPath)
  })
})
