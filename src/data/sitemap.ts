// sitemap.xml from the site's route list (RC1-829). Pure: SITE_PAGES plus the
// committed lastmod stamps in, XML out. Written into dist/ by
// scripts/build_markdown.ts, replacing the hand-maintained public/sitemap.xml.

import { SITE_ORIGIN, SITE_PAGES } from './pageMarkdown'

export interface PageStamp {
  sha256: string // fingerprint of the page's rendered markdown copy
  lastmod: string // YYYY-MM-DD: when that content last changed
}

export type PageStamps = Record<string, PageStamp>

const escapeXml = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

export function renderSitemap(stamps: PageStamps): string {
  const urls = SITE_PAGES.map((page) => {
    const lines = [`  <url>`, `    <loc>${escapeXml(SITE_ORIGIN + page.path)}</loc>`]
    const lastmod = stamps[page.path]?.lastmod
    if (lastmod) lines.push(`    <lastmod>${lastmod}</lastmod>`)
    lines.push(`  </url>`)
    return lines.join('\n')
  })
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ...urls,
    '</urlset>',
    '',
  ].join('\n')
}
