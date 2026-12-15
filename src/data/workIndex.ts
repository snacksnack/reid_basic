// The /work index as data (RC1-828): the four groups and the rows in page
// order. ProjectIndex renders these with their visuals; pageMarkdown renders
// the same rows into /work.md, so the page and its markdown copy can't drift.
//
// RC1-765: TPM work first, then the platform work that backs it, then the
// customer-engagement (FDE) builds, then the rest. Each group id is also the
// page anchor (/work#engagements).

import { launchPlanner } from './launchPlanner'
import { driftDetector } from './driftDetector'
import { incidentSummarizer } from './incidentSummarizer'
import { prReviewAgent } from './prReviewAgent'
import { automationSuite } from './automationSuite'
import { jobSearchAgent } from './jobSearchAgent'
import { concertIntelligence } from './concertIntelligence'
import { agentEvals } from './agentEvals'
import { fleetObservability } from './fleetObservability'
import { espMigrationAgent } from './espMigrationAgent'
import { apiCompatibilityLab } from './apiCompatibilityLab'
import { pocBenchmarkAgent } from './pocBenchmarkAgent'
import { customerInstallKit } from './customerInstallKit'
import { programCopilot } from './programCopilot'
import { orderIntakeDesk } from './orderIntakeDesk'
import type { ProjectCardContent } from './projectCard'

export type WorkGroupId = 'programs' | 'platform' | 'engagements' | 'other'

export const WORK_GROUPS: { id: WorkGroupId; label: string }[] = [
  { id: 'programs', label: 'Running programs' },
  { id: 'platform', label: 'Platform and reliability' },
  { id: 'engagements', label: 'Customer engagements' },
  { id: 'other', label: 'Other builds' },
]

export interface WorkRow {
  id: string
  group: WorkGroupId
  content: ProjectCardContent
  teaser?: boolean // also shown in the homepage's short index
}

// Listed in group order so the source reads in the same order as the page.
export const WORK_ROWS: WorkRow[] = [
  { id: 'launch-planner', group: 'programs', content: launchPlanner, teaser: true },
  { id: 'program-copilot', group: 'programs', content: programCopilot },
  { id: 'automation', group: 'programs', content: automationSuite },
  { id: 'drift', group: 'programs', content: driftDetector },
  { id: 'pr-agent', group: 'platform', content: prReviewAgent, teaser: true },
  { id: 'agent-evals', group: 'platform', content: agentEvals },
  { id: 'fleet-obs', group: 'platform', content: fleetObservability },
  { id: 'incident', group: 'platform', content: incidentSummarizer, teaser: true },
  { id: 'esp-migration', group: 'engagements', content: espMigrationAgent },
  { id: 'order-intake', group: 'engagements', content: orderIntakeDesk },
  { id: 'compat-lab', group: 'engagements', content: apiCompatibilityLab },
  { id: 'poc-benchmark', group: 'engagements', content: pocBenchmarkAgent },
  { id: 'install-kit', group: 'engagements', content: customerInstallKit },
  { id: 'job-scout', group: 'other', content: jobSearchAgent },
  { id: 'concert', group: 'other', content: concertIntelligence },
]
