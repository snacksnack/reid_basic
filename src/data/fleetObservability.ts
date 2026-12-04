// Content for the Fleet Observability card (RC1-410).
// Source: github.com/snacksnack/tpm-automation-platform (epic RC1-298).
//
// The one row on this page that is not a discrete agent: it is the Datadog
// estate the other rows report into. Refreshed 2026-12-03 (RC1-732): spend
// from ml_obs.span.llm.total.cost by ml_app, env and service over the 30 days
// 2026-11-04 to 12-04 UTC; the object count from datadog/manifest.json in the
// platform repo (10 dashboards, 34 monitors, 14 SLOs, 8 synthetics, 1 log
// index), which the daily drift job matches as 67.
//
// A run counts as a test run when its service is evals or its env is dev,
// evals or a build phase (phase0..phase4). The service tag alone, as in
// RC1-637, filed workbook-to-app's and cik-triage's development spend as
// production; the env tag alone misses the scheduled jobs, which carry none.

import type { ProjectCardContent } from './projectCard'

export interface FleetApp {
  app: string // ml_app tag, as LLM Observability reports it
  production: number // USD over the window from the deployed service
  test: number // USD from eval and benchmark runs (service evals or dry-run)
  // Production runs in the window and what one run is for this app. Counted
  // from each app's top-level spans, not ml_obs.trace: hihelloreid-chat also
  // traces its retrieval step, so its trace count is about thirty times its
  // replies. Left off where a per-run figure would mislead:
  // test-only apps, whose traces range from one case to a whole sweep, and
  // program-copilot, with three production runs.
  runs?: number
  unit?: string
}

export const fleetObservability = {
  name: 'Fleet Observability',
  kicker: 'Platform',
  lead: 'Fourteen LLM systems under one pane, priced run by run.',
  tagline:
    'Every agent on this page reports into one Datadog estate. Traces and token counts reach LLM Observability, where a run is priced at the end of its own trace rather than estimated from a monthly bill, and spend has guardrails that fire before a runaway loop becomes an invoice. Sixty-seven dashboards, monitors, SLOs, synthetics and a log index are code, and a daily job goes red when the console and the repository disagree, in either direction, for a human to reconcile.',
  note: 'A daily aggregate cannot date a regression. Every number resolves to the raw event behind it, which is how a cost metric in nanodollars, scaled by a billion twice, was caught showing the largest spend as 0.00.',
  result:
    'Fourteen apps traced and 67 Datadog objects under daily drift detection. Every run is priced from its own trace, and eval, benchmark and development runs are told apart from production by their service and environment tags, so a build sprint never reads as customer spend.',

  technologies: [
    'Datadog (LLM Observability, APM, SLOs, Synthetics)',
    'Python',
    'GitHub Actions',
    'DORA metrics',
  ],

  links: [
    { label: 'GitHub ↗', href: 'https://github.com/snacksnack/tpm-automation-platform' },
  ],

  // A real window, not an illustration: every ml_app that reported cost to
  // LLM Observability in the 30 days, ranked by total, each bar split into
  // production and test runs by the rule at the top of this file. The top bar
  // is a build: workbook-to-app was developed in this window and has no
  // production traffic yet. Per-run cost is production only; pr-review-agent's
  // 354 traces are its 354 review workflows.
  apps: [
    { app: 'workbook-to-app', production: 0, test: 50.5979 },
    { app: 'pr-review-agent', production: 39.7688, test: 2.069, runs: 354, unit: 'review' },
    { app: 'cik-triage', production: 0, test: 21.0332 },
    { app: 'poc-benchmark-agent', production: 0, test: 3.5936 },
    { app: 'launch-planner', production: 0, test: 2.9456 },
    { app: 'esp-migration-agent', production: 0, test: 1.9232 },
    { app: 'incident-summarizer', production: 0.7981, test: 0.0549, runs: 130, unit: 'summary' },
    { app: 'kpi-agent', production: 0.7209, test: 0, runs: 8, unit: 'narrative' },
    { app: 'drift-digest', production: 0.5805, test: 0, runs: 29, unit: 'digest' },
    { app: 'tpm-platform', production: 0, test: 0.3916 },
    { app: 'release-notes', production: 0.0691, test: 0, runs: 34, unit: 'note' },
    { app: 'hihelloreid-chat', production: 0.0548, test: 0, runs: 15, unit: 'reply' },
    { app: 'concert-intelligence', production: 0.0251, test: 0, runs: 29, unit: 'run' },
    { app: 'program-copilot', production: 0.0014, test: 0.0017 },
  ] as FleetApp[],

  fleetCaption:
    'Datadog’s estimated cost by ml_app, 2026-11-04 to 12-04 UTC. Test runs are evals, benchmarks and development builds, tagged by service or environment. Per-run cost is production only.',
} as const satisfies ProjectCardContent & { apps: FleetApp[]; fleetCaption: string }
