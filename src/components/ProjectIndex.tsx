import { useState } from 'react'
import ProjectIndexRow from './ProjectIndexRow'
import MiniGantt from './MiniGantt'
import MiniDag from './visuals/MiniDag'
import MiniFunnel from './visuals/MiniFunnel'
import MiniReview from './visuals/MiniReview'
import MiniStageStrip from './visuals/MiniStageStrip'
import MiniBoard from './visuals/MiniBoard'
import MiniScorecard from './visuals/MiniScorecard'
import MiniTrend from './visuals/MiniTrend'
import MiniFleet from './visuals/MiniFleet'
import MiniReconcile from './visuals/MiniReconcile'
import MiniBlindspot from './visuals/MiniBlindspot'
import MiniCeiling from './visuals/MiniCeiling'
import MiniHandoff from './visuals/MiniHandoff'
import MiniSlip from './visuals/MiniSlip'
import AppShot from './visuals/AppShot'
import { launchPlanner } from '../data/launchPlanner'
import { driftDetector } from '../data/driftDetector'
import { incidentSummarizer } from '../data/incidentSummarizer'
import { prReviewAgent } from '../data/prReviewAgent'
import { automationSuite } from '../data/automationSuite'
import { jobSearchAgent } from '../data/jobSearchAgent'
import { concertIntelligence } from '../data/concertIntelligence'
import { agentEvals } from '../data/agentEvals'
import { fleetObservability } from '../data/fleetObservability'
import { espMigrationAgent } from '../data/espMigrationAgent'
import { apiCompatibilityLab } from '../data/apiCompatibilityLab'
import { pocBenchmarkAgent } from '../data/pocBenchmarkAgent'
import { customerInstallKit } from '../data/customerInstallKit'
import { programCopilot } from '../data/programCopilot'
import { orderIntakeDesk } from '../data/orderIntakeDesk'
import type { ProjectCardContent } from '../data/projectCard'
import './ProjectIndex.css'

// The Projects section as one aligned index (RC1-216): hairline-separated rows,
// each a single scannable line, expanding in place onto the full detail.
// Replaces the stacked cards, which ran ~2,200px and offered nothing to compare
// across. Nothing is dropped — every tagline, visual, note, chip and link lives
// behind its row.
//
// RC1-226 moved the full index to its own page at /work and left a three-row
// teaser on the résumé, so the same component renders in two lengths.

interface Entry {
  id: string
  group: GroupId
  content: ProjectCardContent
  visual: React.ReactNode
  teaser?: boolean // also shown in the homepage's short index
}

// RC1-765: the full index reads in four headed groups, TPM work first, then the
// platform work that backs it, then the customer-engagement (FDE) builds, then
// the rest. Each heading carries an anchor (/work#engagements) so an
// application can link straight to the group it is about. The teaser stays a
// flat three-row list.
type GroupId = 'programs' | 'platform' | 'engagements' | 'other'

const GROUPS: { id: GroupId; label: string }[] = [
  { id: 'programs', label: 'Running programs' },
  { id: 'platform', label: 'Platform and reliability' },
  { id: 'engagements', label: 'Customer engagements' },
  { id: 'other', label: 'Other builds' },
]

// Listed in group order so the source reads in the same order as the page.
const ENTRIES: Entry[] = [
  {
    id: 'launch-planner',
    group: 'programs',
    content: launchPlanner,
    visual: <MiniGantt tasks={launchPlanner.gantt} compact />,
    teaser: true,
  },
  // Program Copilot (RC1-731): the app is behind sign-in, so the screenshot
  // leads as the proof it exists; the what-if below it carries the scheduling claim.
  {
    id: 'program-copilot',
    group: 'programs',
    content: programCopilot,
    visual: (
      <>
        <AppShot {...programCopilot.screenshot} />
        <MiniSlip scenarios={programCopilot.scenarios} caption={programCopilot.slipCaption} />
      </>
    ),
  },
  {
    id: 'automation',
    group: 'programs',
    content: automationSuite,
    visual: <MiniStageStrip stages={automationSuite.stages} />,
  },
  // Drift Detector (RC1-765): cross-team dependency slips are a program
  // management problem, so it sits with the planners, not the platform rows.
  {
    id: 'drift',
    group: 'programs',
    content: driftDetector,
    visual: <MiniDag chains={driftDetector.chains} />,
  },
  {
    id: 'pr-agent',
    group: 'platform',
    content: prReviewAgent,
    visual: (
      <MiniReview
        summary={prReviewAgent.reviewSummary}
        findings={prReviewAgent.findings}
        verdict={prReviewAgent.verdict}
      />
    ),
    teaser: true,
  },
  // The harness that measures eight of the systems on this page.
  {
    id: 'agent-evals',
    group: 'platform',
    content: agentEvals,
    visual: <MiniTrend series={agentEvals.series} caption={agentEvals.trendCaption} />,
  },
  // Not an agent but the Datadog estate the other rows report into (RC1-410).
  {
    id: 'fleet-obs',
    group: 'platform',
    content: fleetObservability,
    visual: <MiniFleet apps={fleetObservability.apps} caption={fleetObservability.fleetCaption} />,
  },
  {
    id: 'incident',
    group: 'platform',
    content: incidentSummarizer,
    visual: (
      <MiniFunnel
        sources={incidentSummarizer.sources}
        collapse={incidentSummarizer.collapse}
        incident={incidentSummarizer.incident}
      />
    ),
    teaser: true,
  },
  {
    id: 'esp-migration',
    group: 'engagements',
    content: espMigrationAgent,
    visual: (
      <MiniReconcile
        checks={espMigrationAgent.checks}
        caption={espMigrationAgent.reconcileCaption}
      />
    ),
  },
  // RC1-821: second in the group, the fullest FDE build (deployed, recorded,
  // a measured headline); its fault table reuses the reconciliation visual.
  {
    id: 'order-intake',
    group: 'engagements',
    content: orderIntakeDesk,
    visual: (
      <MiniReconcile
        checks={orderIntakeDesk.faults}
        caption={orderIntakeDesk.faultsCaption}
        title={orderIntakeDesk.faultsTitle}
        verdict={orderIntakeDesk.faultsVerdict}
      />
    ),
  },
  // No status chip since RC1-622: the integration inventory is declared by the
  // customer rather than discovered from their code, a permanent limit on scope
  // and not a stage of work. The card's own copy says so.
  {
    id: 'compat-lab',
    group: 'engagements',
    content: apiCompatibilityLab,
    visual: (
      <MiniBlindspot
        breaks={apiCompatibilityLab.breaks}
        caption={apiCompatibilityLab.blindCaption}
      />
    ),
  },
  // Its headline is a refusal, which is the point of the row (RC1-635).
  {
    id: 'poc-benchmark',
    group: 'engagements',
    content: pocBenchmarkAgent,
    visual: (
      <MiniCeiling
        shapes={pocBenchmarkAgent.shapes}
        ceiling={pocBenchmarkAgent.ceiling}
        caption={pocBenchmarkAgent.ceilingCaption}
      />
    ),
  },
  {
    id: 'install-kit',
    group: 'engagements',
    content: customerInstallKit,
    visual: (
      <MiniHandoff steps={customerInstallKit.steps} caption={customerInstallKit.handoffCaption} />
    ),
  },
  {
    id: 'job-scout',
    group: 'other',
    content: jobSearchAgent,
    visual: (
      <MiniBoard
        roles={jobSearchAgent.roles}
        sortNote={jobSearchAgent.boardSortNote}
        caption={jobSearchAgent.boardCaption}
      />
    ),
  },
  {
    id: 'concert',
    group: 'other',
    content: concertIntelligence,
    visual: (
      <MiniScorecard
        show={concertIntelligence.show}
        dimensions={concertIntelligence.dimensions}
        caption={concertIntelligence.scoreCaption}
      />
    ),
  },
]

// The thesis line counts the systems rather than hardcoding a number, so adding
// an entry can't leave the copy claiming the wrong total. A row carrying a
// status is counted separately (RC1-612): a system still being built is not a
// shipped one, and the sentence has to survive the next row that isn't.
const NUMBER_WORDS = [
  'zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten',
  'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen',
  'nineteen', 'twenty',
]
const numberWord = (n: number) => NUMBER_WORDS[n] ?? String(n)
const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

// The flagship opens on load; the rest start closed. Keyed off the data's own
// `flagship` flag rather than a hardcoded id.
const initialOpen = (entries: Entry[]) =>
  Object.fromEntries(entries.map((e) => [e.id, Boolean(e.content.flagship)]))

interface ProjectIndexProps {
  // The résumé's short index: the three teaser rows plus a link out to /work,
  // instead of the full index with an expand-all control.
  teaser?: boolean
}

export default function ProjectIndex({ teaser = false }: ProjectIndexProps) {
  const entries = teaser ? ENTRIES.filter((e) => e.teaser) : ENTRIES
  const [open, setOpen] = useState<Record<string, boolean>>(() => initialOpen(entries))

  const allOpen = entries.every((e) => open[e.id])
  const total = ENTRIES.length
  const building = ENTRIES.filter((e) => e.content.status).length
  const shipped = total - building

  const toggle = (id: string) => setOpen((prev) => ({ ...prev, [id]: !prev[id] }))
  const toggleAll = () =>
    setOpen(Object.fromEntries(entries.map((e) => [e.id, !allOpen])))

  const renderRow = (e: Entry) => (
    <ProjectIndexRow
      key={e.id}
      id={e.id}
      content={e.content}
      open={Boolean(open[e.id])}
      onToggle={() => toggle(e.id)}
    >
      {e.visual}
    </ProjectIndexRow>
  )

  return (
    <>
      <div className="pi-thesis-row">
        <p className="pi-thesis">
          {capitalize(numberWord(shipped))} shipped systems on one thesis:{' '}
          <em>the model proposes, deterministic code decides, a human approves.</em>{' '}
          {building > 0 &&
            `${capitalize(numberWord(building))} more ${building === 1 ? 'is' : 'are'} still being built, and ${building === 1 ? 'says' : 'say'} so. `}
          {teaser
            ? `${capitalize(numberWord(entries.length))} of them below.`
            : 'Each row opens onto how it works.'}
        </p>
        {!teaser && (
          <button type="button" className="pi-all" onClick={toggleAll}>
            {allOpen ? 'Collapse all' : 'Expand all'}
          </button>
        )}
      </div>

      {teaser ? (
        <div className="pi-index">{entries.map(renderRow)}</div>
      ) : (
        GROUPS.map((g) => (
          <section key={g.id} className="pi-group" id={g.id} aria-labelledby={`${g.id}-h`}>
            <h2 className="pi-group-h" id={`${g.id}-h`}>
              <a href={`#${g.id}`}>{g.label}</a>
            </h2>
            <div className="pi-index">
              {entries.filter((e) => e.group === g.id).map(renderRow)}
            </div>
          </section>
        ))
      )}

      {teaser && (
        <p className="pi-more-row">
          <a className="pi-more" href="/work">
            See all {numberWord(total)} projects →
          </a>
        </p>
      )}
    </>
  )
}
