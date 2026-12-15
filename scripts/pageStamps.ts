// Page lastmod stamps (RC1-829). Heroku builds have no .git, so a page's
// lastmod can't come from git at build time. Instead src/data/page-lastmod.json
// records each page's content fingerprint and the date it last changed;
// `npm run stamp:pages` refreshes it, and tests/sitemap.test.ts fails CI when
// a page's content changed without a new stamp. A date moves only when the
// page's content does, never on a deploy.

import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { SITE_PAGES } from '../src/data/pageMarkdown'
import type { PageStamps } from '../src/data/sitemap'

export const STAMPS_FILE = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'data', 'page-lastmod.json')

export const digest = (text: string): string => createHash('sha256').update(text).digest('hex')

export const readStamps = (): PageStamps => JSON.parse(readFileSync(STAMPS_FILE, 'utf8')) as PageStamps

// Pages whose current content no longer matches their stamp (or have none).
export function staleRoutes(stamps: PageStamps): string[] {
  return SITE_PAGES.filter((p) => stamps[p.path]?.sha256 !== digest(p.render())).map((p) => p.path)
}

// New stamps: unchanged pages keep their date, changed or new pages get today.
export function restamp(stamps: PageStamps, today: string): PageStamps {
  const next: PageStamps = {}
  for (const page of SITE_PAGES) {
    const sha256 = digest(page.render())
    const prior = stamps[page.path]
    next[page.path] = prior?.sha256 === sha256 ? prior : { sha256, lastmod: today }
  }
  return next
}

export const writeStamps = (stamps: PageStamps) =>
  writeFileSync(STAMPS_FILE, JSON.stringify(stamps, null, 2) + '\n')
