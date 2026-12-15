// Writes the markdown copies of the site's pages, llms-full.txt, the route
// map Flask reads for rel="alternate" links (RC1-828), and sitemap.xml
// (RC1-829) into dist/. Runs
// as the last step of `npm run build`, after vite has copied public/ (and
// llms.txt) into dist/.

import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { SITE_PAGES, renderLlmsFull } from '../src/data/pageMarkdown'
import { renderSitemap } from '../src/data/sitemap'
import { readStamps, staleRoutes } from './pageStamps'

const dist = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist')

const routes: Record<string, string> = {}
for (const page of SITE_PAGES) {
  const out = join(dist, page.mdPath)
  mkdirSync(dirname(out), { recursive: true })
  writeFileSync(out, page.render())
  routes[page.path] = page.mdPath
}

const llmsTxt = readFileSync(join(dist, 'llms.txt'), 'utf-8')
writeFileSync(join(dist, 'llms-full.txt'), renderLlmsFull(llmsTxt))
writeFileSync(join(dist, 'markdown-routes.json'), JSON.stringify(routes, null, 2) + '\n')

const stamps = readStamps()
const stale = staleRoutes(stamps)
if (stale.length) {
  // CI's freshness test blocks this on main; warn rather than fail a deploy.
  console.warn(`page stamps stale for ${stale.join(', ')}: run npm run stamp:pages`)
}
writeFileSync(join(dist, 'sitemap.xml'), renderSitemap(stamps))

console.log(`wrote ${SITE_PAGES.length} markdown pages, llms-full.txt, markdown-routes.json, sitemap.xml`)
