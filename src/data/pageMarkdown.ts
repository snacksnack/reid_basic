// Markdown copies of the site's pages for agents that don't run JavaScript
// (RC1-828, llmstxt.org convention: the page URL plus ".md"). Rendered at
// build time by scripts/build_markdown.ts from the same data files the React
// pages read, so a copy can't drift from its page. Pure: data in, text out.
//
// SITE_PAGES is the one route list for generated artifacts (markdown copies
// now, the sitemap in RC1-829). tests/pageMarkdown.test.ts fails when a route
// in App.tsx has no entry here.

import resume from './resume'
import { WORK_GROUPS, WORK_ROWS } from './workIndex'
import { launchPlanner } from './launchPlanner'
import { incidentSummarizer } from './incidentSummarizer'
import { prReviewAgent } from './prReviewAgent'
import type { ResumeData } from '../components/Resume'

export const SITE_ORIGIN = 'https://www.hihelloreid.com'

export interface SitePage {
  path: string // the HTML route, e.g. /work
  mdPath: string // its markdown copy, e.g. /work.md
  render: () => string
}

export const markdownPathFor = (path: string): string =>
  path === '/' ? '/index.md' : `${path.replace(/\/+$/, '')}.md`

const isPlainObject = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v)

const absolute = (href: string): string => (href.startsWith('/') ? SITE_ORIGIN + href : href)

// Card labels carry arrow glyphs for the page ("Live demo ↗"); drop them here.
const cleanLabel = (label: unknown): string => String(label).replace(/\s*[→↗]\s*$/, '')

// "reviewSummary" -> "Review summary"
const humanize = (key: string): string => {
  const words = key.replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

// --- generic value rendering (project pages) ---------------------------------

const NAMING_KEYS = ['title', 'label', 'name', 'rule', 'key', 'question']
// Internal ids: printed only when nothing better names the item.
const ID_KEYS = new Set(['key', 'id'])
// Fields whose value reads as the item's prose, so they print without a label.
const PROSE_KEYS = new Set(['blurb', 'text', 'description', 'detail', 'body', 'summary', 'message'])

function renderInline(value: unknown): string {
  if (Array.isArray(value)) return value.map(renderInline).join(', ')
  if (isPlainObject(value)) return renderItem(value)
  return String(value).replace(/\s*\n\s*/g, ' ').trim()
}

function renderItem(item: unknown): string {
  if (!isPlainObject(item)) return renderInline(item)
  const namingKey = NAMING_KEYS.find((k) => typeof item[k] === 'string')
  const parts: string[] = []
  for (const [k, v] of Object.entries(item)) {
    if (k === namingKey || v === undefined || v === null || v === '') continue
    if (ID_KEYS.has(k) && namingKey) continue
    parts.push(PROSE_KEYS.has(k) ? renderInline(v) : `${k}: ${renderInline(v)}`)
  }
  const head = namingKey ? `**${item[namingKey]}**` : ''
  const rest = parts.join('; ')
  return head && rest ? `${head}: ${rest}` : head || rest
}

function renderSection(value: unknown): string {
  if (Array.isArray(value)) return value.map((v) => `- ${renderItem(v)}`).join('\n')
  if (isPlainObject(value)) {
    return Object.entries(value)
      .filter(([, v]) => v !== undefined && v !== null)
      .map(([k, v]) => `- ${k}: ${renderInline(v)}`)
      .join('\n')
  }
  return renderInline(value)
}

// --- shared project header --------------------------------------------------

function renderLinks(links: unknown): string[] {
  if (!Array.isArray(links)) return []
  return links
    .filter(isPlainObject)
    .map((l) => `- [${cleanLabel(l.label)}](${absolute(String(l.href))})`)
}

function projectFacts(c: Record<string, unknown>): string[] {
  const lines: string[] = []
  if (c.status) lines.push(`Status: ${renderInline(c.status)}`)
  const principle = c.principle ?? c.note
  if (principle) lines.push(`Design principle: ${renderInline(principle)}`)
  if (c.result) lines.push(`Headline result: ${renderInline(c.result)}`)
  if (Array.isArray(c.technologies)) lines.push(`Technologies: ${c.technologies.join(', ')}`)
  if (isPlainObject(c.evals) && c.evals.blurb) lines.push(`Continuous evals: ${renderInline(c.evals.blurb)}`)
  return lines
}

// Rendered in the header, or presentation-only: not repeated as sections.
const PROJECT_HEADER_KEYS = new Set([
  'name', 'kicker', 'lead', 'tagline', 'status', 'principle', 'note', 'result',
  'technologies', 'evals', 'demoUrl', 'repoUrl', 'links', 'flagship', 'overviewPath',
  'screenshot',
])

// Sample data behind a page's diagram (a sample review, incident, or plan).
// The pages present these as illustrations; the copy must too, or an agent
// reads "Jira API token interpolated into the debug log" as a real finding.
const ILLUSTRATIVE_KEYS = new Set(['reviewSummary', 'findings', 'verdict', 'incident', 'collapse', 'sources', 'gantt'])

export function renderProjectPage(path: string, content: Record<string, unknown>): string {
  const out: string[] = [`# ${content.name}`, '', `> ${renderInline(content.lead)}`, '']
  if (content.tagline) out.push(renderInline(content.tagline), '')
  const facts = projectFacts(content)
  if (facts.length) out.push(...facts.map((f) => `- ${f}`), '')
  const links = renderLinks(content.links)
  if (links.length) out.push('## Links', '', ...links, '')
  const illustrative: string[] = []
  for (const [key, value] of Object.entries(content)) {
    if (PROJECT_HEADER_KEYS.has(key) || value === undefined || value === null) continue
    const body = renderSection(value)
    if (!body) continue
    if (ILLUSTRATIVE_KEYS.has(key)) illustrative.push(`### ${humanize(key)}`, '', body, '')
    else out.push(`## ${humanize(key)}`, '', body, '')
  }
  if (illustrative.length) {
    out.push(
      '## Illustrative example',
      '',
      "Sample data from the page's diagram, showing the shape of the system's output. Not real findings or events.",
      '',
      ...illustrative,
    )
  }
  out.push(`Source page: ${SITE_ORIGIN}${path}`, '')
  return out.join('\n')
}

// --- /work ---------------------------------------------------------------------

export function renderWorkPage(): string {
  const out: string[] = [
    "# Work: Reid Collins's projects",
    '',
    `${WORK_ROWS.length} systems in ${WORK_GROUPS.length} groups. Source page: ${SITE_ORIGIN}/work`,
    '',
  ]
  for (const group of WORK_GROUPS) {
    out.push(`## ${group.label}`, '')
    for (const row of WORK_ROWS.filter((r) => r.group === group.id)) {
      const c = row.content as unknown as Record<string, unknown>
      out.push(`### ${c.name}`, '', renderInline(c.lead), '')
      if (c.tagline) out.push(renderInline(c.tagline), '')
      const facts = projectFacts(c)
      if (c.overviewPath) facts.push(`Full write-up: ${SITE_ORIGIN}${markdownPathFor(String(c.overviewPath))}`)
      if (facts.length) out.push(...facts.map((f) => `- ${f}`), '')
      const links = renderLinks(c.links)
      if (links.length) out.push(...links, '')
    }
  }
  return out.join('\n')
}

// --- / (the resume) ------------------------------------------------------------

export function renderResumePage(data: ResumeData = resume): string {
  const out: string[] = [`# ${data.name}`, '', data.title, '']
  const contact = data.contact ?? {}
  const contactLines = [
    contact.location && `Location: ${contact.location}`,
    contact.email && `Email: ${contact.email}`,
    contact.linkedin && `LinkedIn: ${contact.linkedin}`,
    contact.github && `GitHub: ${contact.github}`,
  ].filter(Boolean) as string[]
  if (contactLines.length) out.push(...contactLines.map((l) => `- ${l}`), '')
  if (data.summary) out.push('## Summary', '', data.summary, '')
  if (data.skillCategories?.length) {
    out.push('## Skills', '')
    for (const s of data.skillCategories) out.push(`- **${s.category}**: ${s.items.join(', ')}`)
    out.push('')
  }
  if (data.experience?.length) {
    out.push('## Experience', '')
    for (const e of data.experience) {
      out.push(`### ${e.role}, ${e.company} (${e.period})`, '')
      if (e.summary) out.push(e.summary, '')
      for (const g of e.achievementGroups ?? []) {
        out.push(`#### ${g.heading}`, '', ...g.items.map((i) => `- ${i}`), '')
      }
      if (e.achievements?.length) out.push(...e.achievements.map((i) => `- ${i}`), '')
    }
  }
  if (data.education?.length) {
    out.push('## Education', '')
    for (const ed of data.education) out.push(`- ${ed.degree}, ${ed.school}${ed.period ? ` (${ed.period})` : ''}`)
    out.push('')
  }
  if (data.certifications?.length) {
    out.push('## Certifications', '')
    for (const c of data.certifications) out.push(`- ${c.name}${c.issuer ? `, ${c.issuer}` : ''}`)
    out.push('')
  }
  out.push(
    '## More',
    '',
    `- Projects: ${SITE_ORIGIN}/work.md`,
    `- Site guide for agents: ${SITE_ORIGIN}/llms.txt`,
    `- Source page: ${SITE_ORIGIN}/`,
    '',
  )
  return out.join('\n')
}

// --- route list --------------------------------------------------------------

const project = (path: string, content: unknown): SitePage => ({
  path,
  mdPath: markdownPathFor(path),
  render: () => renderProjectPage(path, content as Record<string, unknown>),
})

export const SITE_PAGES: SitePage[] = [
  { path: '/', mdPath: markdownPathFor('/'), render: () => renderResumePage() },
  { path: '/work', mdPath: markdownPathFor('/work'), render: renderWorkPage },
  project('/projects/launch-planner', launchPlanner),
  project('/projects/incident-summarizer', incidentSummarizer),
  project('/projects/pr-review-agent', prReviewAgent),
]

// llms-full.txt: the llms.txt guide followed by every page's markdown copy.
export function renderLlmsFull(llmsTxt: string): string {
  const pages = SITE_PAGES.map((p) => `<!-- ${SITE_ORIGIN}${p.mdPath} -->\n\n${p.render().trim()}`)
  return [llmsTxt.trim(), ...pages].join('\n\n---\n\n') + '\n'
}
