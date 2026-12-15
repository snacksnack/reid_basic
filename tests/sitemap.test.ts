// RC1-829: generated sitemap and the committed page lastmod stamps.
// On a freshness failure: `npm run stamp:pages` and commit the result.

import { describe, expect, it } from 'vitest'
import { SITE_ORIGIN, SITE_PAGES } from '../src/data/pageMarkdown'
import { renderSitemap } from '../src/data/sitemap'
import { digest, readStamps, restamp, staleRoutes } from '../scripts/pageStamps'

const SITEMAP_NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'
// W3C Datetime as the 0.9 schema's tLastmod allows: a date, or a date-time with zone.
const W3C_DATETIME = /^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2}))?$/

describe('page lastmod stamps', () => {
  it('match the current content of every page (else run npm run stamp:pages)', () => {
    expect(staleRoutes(readStamps())).toEqual([])
  })

  it('restamp keeps unchanged dates and stamps changed pages with today', () => {
    const current = readStamps()
    const changed = { ...current, '/work': { sha256: 'old', lastmod: '2020-01-01' } }
    const next = restamp(changed, '2030-06-01')
    expect(next['/work']).toEqual({ sha256: digest(SITE_PAGES[1].render()), lastmod: '2030-06-01' })
    expect(next['/']).toEqual(current['/'])
  })
})

describe('sitemap.xml', () => {
  const xml = renderSitemap(readStamps())
  const doc = new DOMParser().parseFromString(xml, 'application/xml')

  it('is well-formed XML in the sitemap 0.9 namespace', () => {
    expect(doc.getElementsByTagName('parsererror')).toHaveLength(0)
    expect(doc.documentElement.localName).toBe('urlset')
    expect(doc.documentElement.namespaceURI).toBe(SITEMAP_NS)
  })

  it('follows the 0.9 schema rules for each url', () => {
    const urls = Array.from(doc.documentElement.children)
    expect(urls.length).toBeGreaterThan(0)
    expect(urls.length).toBeLessThanOrEqual(50000)
    for (const url of urls) {
      expect(url.localName).toBe('url')
      const children = Array.from(url.children).map((c) => c.localName)
      expect(children[0]).toBe('loc')
      expect(children.every((c) => ['loc', 'lastmod', 'changefreq', 'priority'].includes(c))).toBe(true)
      const loc = url.getElementsByTagName('loc')[0].textContent ?? ''
      expect(loc.startsWith(SITE_ORIGIN + '/')).toBe(true)
      expect(loc.length).toBeLessThanOrEqual(2048)
      const lastmod = url.getElementsByTagName('lastmod')[0]?.textContent ?? ''
      expect(lastmod).toMatch(W3C_DATETIME)
    }
  })

  it('lists every site page, and no markdown copies', () => {
    const locs = Array.from(doc.getElementsByTagName('loc')).map((l) => l.textContent)
    expect(locs).toEqual(SITE_PAGES.map((p) => SITE_ORIGIN + p.path))
    expect(locs).toContain(`${SITE_ORIGIN}/projects/pr-review-agent`)
    expect(locs.some((l) => l?.endsWith('.md'))).toBe(false)
  })
})
