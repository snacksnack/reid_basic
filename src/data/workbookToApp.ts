// Content for the Workbook to App card (RC1-698).
// Source: the private workbook-to-app repo (epic RC1-604), the fourth FDE build:
// a simulated engagement that turns Aswath Damodaran's public FCFF valuation
// workbook into a web app. Figures are quoted from docs/phase4/report.md (the
// sealed evaluation of the frozen build) and docs/phase5/release-validation/
// report.md (the deployed image), which stay apart: the 2,996 of 3,000 result
// belongs to the frozen evaluated build, and the image's own evidence is
// parity with the host, not a second sealed score.
//
// The repo stays private (the author's permission does not cover a public copy
// of the workbook, ADR 0024), so the card links the live app and the
// workbook's public source page, never the workbook itself.

import type { ProjectCardContent } from './projectCard'

// One segment of a MiniVerdict bar: an outcome and how many cases had it.
export interface VerdictSegment {
  label: string
  count: number
  tone: 'agree' | 'refused' | 'other'
}

// One bar: a measured set and how its cases came out.
export interface VerdictRow {
  label: string
  segments: VerdictSegment[]
}

const APP = 'https://valuation.hihelloreid.com'
const WORKBOOK = 'https://pages.stern.nyu.edu/~adamodar/New_Home_Page/spreadsh.htm'

export const workbookToApp = {
  name: 'Workbook to App',
  kicker: 'Spreadsheet migration',
  lead: "Turns a public valuation spreadsheet into a web app that pulls a company's numbers from its SEC filings.",
  tagline:
    "A simulated customer engagement: Aswath Damodaran's public FCFF valuation workbook, delivered as a web app. Enter a ticker, review the facts pulled from SEC filings and where each came from, confirm what the app can't decide, enter a price, and get a value per share. The calculation is compiled from the workbook and runs in code with no model call. Anything it can't answer cleanly is refused with a named reason. Every contract decision and release call was a human's.",
  note: 'The lookup needs an analyst: it fills about 30% of figures on its own, and the rest wait for a confirmation or an entry. Working sessions can expire mid-task, so save often. Validation: author-only. The acceptance walkthrough was run by an automated AI test agent operated by the author. No outside person took part, so this is not independent review.',
  result:
    'Its calculations matched an independent spreadsheet engine (LibreOffice 26.2.4.2) on 2,996 of 3,000 sampled cases and refused the other 4 rather than guess, in a sealed evaluation of the frozen build. The deployed image then reproduced the host\'s verdict on all 4,220 test cases. No company in a 30-company sample passed every lookup check.',

  technologies: [
    'Python',
    'LibreOffice (reference engine)',
    'SEC EDGAR',
    'Fly.io',
    'Okta OIDC',
    'Docker',
    'GitHub Actions',
  ],

  links: [
    { label: 'Live app ↗', href: APP, primary: true },
    { label: 'The workbook (source page) ↗', href: WORKBOOK },
  ],

  // docs/phase4/report.md sections 1 and 2.1: the sealed evaluation's random
  // and constructed calculation cases, and the lookup's row-company pairs.
  verdicts: [
    {
      label: '3,000 random calculation cases',
      segments: [
        { label: 'agree', count: 2996, tone: 'agree' },
        { label: 'refused', count: 4, tone: 'refused' },
      ],
    },
    {
      label: '1,220 constructed edge cases',
      segments: [
        { label: 'agree', count: 1058, tone: 'agree' },
        { label: 'refused', count: 122, tone: 'refused' },
        { label: 'out of contract', count: 40, tone: 'other' },
      ],
    },
    {
      label: '15,600 lookup figures, 400 companies',
      segments: [
        { label: 'filled', count: 4747, tone: 'agree' },
        { label: 'waits for analyst', count: 4899, tone: 'other' },
        { label: 'not found', count: 5954, tone: 'refused' },
      ],
    },
  ] as VerdictRow[],

  verdictCaption:
    'Sealed evaluation of the frozen build. No calculation case disagreed with the reference engine; out of contract means inputs declared invalid before the run. Lookup counts are coverage, not correctness.',
} as const satisfies ProjectCardContent & {
  verdicts: VerdictRow[]
  verdictCaption: string
}
