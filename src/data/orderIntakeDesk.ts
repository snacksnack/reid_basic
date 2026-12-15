// Content for the Order Intake Desk card (RC1-821).
// Source: github.com/snacksnack/order-intake-desk (epic RC1-738), the fourth
// FDE build: messy customer orders turned into ERP orders a person approves.
// Every figure is quoted from docs/case-study.md in that repo: the headline
// from the recorded fault-injection run (eval/results/faults/), the model
// figure from ADR 0045's Result. RC1-757 fixes the headline: the fault result,
// never extraction accuracy. Everything in it is synthetic.

import type { ProjectCardContent } from './projectCard'
import type { ReconcileCheck } from './espMigrationAgent'

const REPO = 'https://github.com/snacksnack/order-intake-desk'

export const orderIntakeDesk = {
  name: 'Order Intake Desk',
  kicker: 'Order automation',
  lead: 'Turns messy customer orders into ERP orders a person approves, and never sends one twice.',
  tagline:
    "PDFs and emailed orders go in; approved orders in the ERP come out. A model reads each order and quotes where every value came from. Code checks those quotes, matches the catalog, and checks prices and stock against the ERP. Anything it can't settle stops as a blocker for a reviewer, and nothing is sent until an approver confirms the exact order. When the ERP's reply is lost, it looks the order up before sending again. Model accuracy fell short of its target: 289 of 300 blocking problems caught, where 95% was the bar. Synthetic: the distributor and its customers are fictional.",
  note: 'The model only reads. Code decides which product, whether the price is right, whether the order may be sent, and whether the ERP created it.',
  result:
    '30 lost replies forced across 70 approved orders: 0 duplicate orders, 0 orders shown as done that the ERP had not confirmed.',

  technologies: [
    'Python',
    'FastAPI',
    'React',
    'TypeScript',
    'Claude API',
    'Postgres (Neon)',
    'AWS S3',
    'Okta (OIDC)',
    'Fly.io',
    'Datadog',
  ],

  links: [
    { label: 'Demo videos ↗', href: `${REPO}/blob/main/docs/demo/README.md`, primary: true },
    { label: 'Case study ↗', href: `${REPO}/blob/main/docs/case-study.md` },
    { label: 'Live app, sign-in required ↗', href: 'https://orders.hihelloreid.com' },
    { label: 'GitHub ↗', href: REPO },
  ],

  // The case study's fault table: ten approved orders per failure, and the
  // orders counted in the ERP's own tables after every fault settled.
  faultsTitle: 'Forced failures',
  faultsVerdict: '0 duplicates',
  faults: [
    { label: 'The ERP saved the order but its reply never came back', measured: '10 for 10' },
    { label: 'The reply was lost and the lookup was slow to catch up', measured: '10 for 10' },
    { label: 'The worker crashed after the reply arrived', measured: '10 for 10' },
    { label: 'The ERP said "slow down" three times', measured: '10 for 10' },
    { label: 'The ERP was down twice', measured: '10 for 10' },
    { label: 'A second worker took over a stalled job', measured: '10 for 10' },
    { label: 'The same request was sent twice at once', measured: '10 for 10' },
  ] as ReconcileCheck[],
  faultsCaption:
    '70 approved orders, a failure forced into each. Counted in the ERP afterwards: 70 orders, none created twice.',
} as const satisfies ProjectCardContent & {
  faults: ReconcileCheck[]
  faultsTitle: string
  faultsVerdict: string
  faultsCaption: string
}
