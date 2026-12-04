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
import MiniVerdict from './visuals/MiniVerdict'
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
import { workbookToApp } from '../data/workbookToApp'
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
  content: ProjectCardContent
  visual: React.ReactNode
  teaser?: boolean // also shown in the homepage's short index
}

const ENTRIES: Entry[] = [
  {
    id: 'launch-planner',
    content: launchPlanner,
    visual: <MiniGantt tasks={launchPlanner.gantt} compact />,
    teaser: true,
  },
  // Second (RC1-731): the newest system and the closest to program management
  // itself, so it sits beside the flagship planner rather than among the FDE
  // engagement rows.
  {
    id: 'program-copilot',
    content: programCopilot,
    visual: <MiniSlip scenarios={programCopilot.scenarios} caption={programCopilot.slipCaption} />,
  },
  // Third (was second, RC1-549): the lead FDE project, the engagement story
  // applications open with.
  {
    id: 'esp-migration',
    content: espMigrationAgent,
    visual: (
      <MiniReconcile
        checks={espMigrationAgent.checks}
        caption={espMigrationAgent.reconcileCaption}
      />
    ),
  },
  // Fourth (RC1-612): the newest work and the second FDE row, so it sits with
  // the engagement story above it rather than at the bottom. Carried an
  // "In progress" chip until RC1-622, which was the wrong shape of claim: the
  // gap it was hedging against is that the integration inventory is declared
  // by the customer rather than discovered from their code, and closing that
  // needs a codebase this will never be pointed at. A permanent limit on
  // scope is not a progress state, and a chip promising a finish line that
  // cannot arrive reads as abandoned rather than as honest. The honesty lives
  // in the card's own copy, which says outright that this is an argument that
  // holds rather than a finished tool.
  {
    id: 'compat-lab',
    content: apiCompatibilityLab,
    visual: (
      <MiniBlindspot
        breaks={apiCompatibilityLab.breaks}
        caption={apiCompatibilityLab.blindCaption}
      />
    ),
  },
  // Fifth (RC1-635): the third FDE row, kept with the other two engagement
  // stories. Its headline is a refusal, which is the point of the row.
  {
    id: 'poc-benchmark',
    content: pocBenchmarkAgent,
    visual: (
      <MiniCeiling
        shapes={pocBenchmarkAgent.shapes}
        ceiling={pocBenchmarkAgent.ceiling}
        caption={pocBenchmarkAgent.ceilingCaption}
      />
    ),
  },
  // Sixth (RC1-645): the third FDE build, the ESP agent installed and supported
  // in a customer's own cloud, kept with the engagement rows above it.
  {
    id: 'install-kit',
    content: customerInstallKit,
    visual: (
      <MiniHandoff steps={customerInstallKit.steps} caption={customerInstallKit.handoffCaption} />
    ),
  },
  // Seventh (RC1-698): the fourth FDE build, kept with the engagement rows
  // above it. Its headline keeps the frozen evaluation and the deployed image
  // apart, and its refusals get their own color rather than reading as misses.
  {
    id: 'workbook-to-app',
    content: workbookToApp,
    visual: <MiniVerdict rows={workbookToApp.verdicts} caption={workbookToApp.verdictCaption} />,
  },
  // Eighth (was second, RC1-410): the most engineered system on the page, and
  // the row whose own numbers the harness below it produced.
  {
    id: 'pr-agent',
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
  // Still above most of the rows it grades: the harness that measures eight
  // of the systems on this page.
  {
    id: 'agent-evals',
    content: agentEvals,
    visual: <MiniTrend series={agentEvals.series} caption={agentEvals.trendCaption} />,
  },
  // Not an agent but the Datadog estate the other rows report into (RC1-410),
  // so it sits with the three it is read alongside rather than among the agents.
  {
    id: 'fleet-obs',
    content: fleetObservability,
    visual: <MiniFleet apps={fleetObservability.apps} caption={fleetObservability.fleetCaption} />,
  },
  {
    id: 'drift',
    content: driftDetector,
    visual: <MiniDag chains={driftDetector.chains} />,
  },
  {
    id: 'incident',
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
    id: 'job-scout',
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
    id: 'automation',
    content: automationSuite,
    visual: <MiniStageStrip stages={automationSuite.stages} />,
  },
  {
    id: 'concert',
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

      <div className="pi-index">
        {entries.map((e) => (
          <ProjectIndexRow
            key={e.id}
            id={e.id}
            content={e.content}
            open={Boolean(open[e.id])}
            onToggle={() => toggle(e.id)}
          >
            {e.visual}
          </ProjectIndexRow>
        ))}
      </div>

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
