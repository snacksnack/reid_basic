import type { ResumeData } from '../components/Resume'

const resume: ResumeData = {
  name: 'Reid Collins',
  title: 'Senior Technical Program Manager / Platform Engineer',
  contact: {
    location: 'Brooklyn, NY',
    email: 'hire.reid.collins@gmail.com',
    website: 'https://hihelloreid.com',
    linkedin: 'https://linkedin.com/in/reidcollins',
    github: 'https://github.com/snacksnack',
  },
  summary:
    'Senior Technical Program Manager / Platform Engineer building AI agents and workflow automation, on a hybrid background in software engineering, program leadership, and client-facing technical delivery. Track record spans large-scale platform migrations, ML/data platform delivery, and cross-functional initiatives on AWS, as well as production AI systems with the evaluation, observability, and cost controls to operate them.',
  skillCategories: [
    { category: 'Program Management', items: ['Agile', 'Scrum', 'Program Governance', 'Roadmap Execution', 'Release Planning', 'Release Management', 'RAID Management', 'Dependency Management', 'Stakeholder Management', 'KPI Dashboards'] },
    { category: 'AI & Agents', items: ['Claude API', 'multi-agent orchestration', 'tool use', 'RAG', 'evals', 'cost telemetry'] },
    { category: 'Languages', items: ['Python', 'Perl', 'Ruby', 'Bash'] },
    { category: 'Cloud & Infrastructure', items: ['AWS (ECS/Fargate, Lambda, SQS, EventBridge, SageMaker, S3, Athena, AWS SAM)'] },
    { category: 'Identity', items: ['Okta (OIDC SSO, SCIM provisioning)'] },
    { category: 'Data', items: ['MySQL', 'PostgreSQL', 'ClickHouse', 'Hive', 'DynamoDB'] },
    { category: 'Observability', items: ['Datadog (dashboards, monitors, SLOs)', 'Prometheus', 'Grafana', 'distributed tracing', 'structured logging'] },
    { category: 'Developer Tools', items: ['Git (GitHub, Bitbucket)', 'Docker', 'OpenAPI', 'Claude Code', 'Jira', 'Confluence', 'Notion', 'n8n'] },
    { category: 'Certifications', items: ['AWS Solutions Architect – Associate', 'Certified Scrum Master (CSM)'] },
  ],
  experience: [
    {
      company: 'Zeta Global (acquired Marigold, November 2025)',
      role: 'Senior Technical Program Manager / Platform Engineer',
      period: '2021 – 2026',
      achievementGroups: [
        {
          heading: 'Program Leadership & Delivery',
          items: [
            'Owned program delivery for a portfolio of platform-migration initiatives, coordinating engineering, SRE, and product teams to land each on schedule and within budget',
            'Led migration from Phabricator to Bitbucket across engineering, SRE, and client development teams (3 repositories), defining migration strategy, redesigning branching models, enabling automated commits via bot/service accounts, and enforcing mandatory code review on all commits to reduce production issues by 20%',
            'Directed migration from on-prem Jira to Jira Cloud across 20 projects and 15 teams, redefining workflows for cloud constraints and incompatible plugins, establishing ticket migration cutoffs, and managing external contractors within budget',
            'Led program governance (roadmap execution, release planning, decision & RAID logs, and dependency tracking) while building Jira/Notion/n8n automation that cut manual reporting ~2 hrs/week and stale tickets 20%',
          ],
        },
        {
          heading: 'Machine Learning / Data Platform',
          items: [
            'Led onboarding of 100+ clients to the ML platform over two quarters, translating client data requirements into ClickHouse-to-S3 + EventBridge ingestion for multi-terabyte datasets (10–50GB per client) and coordinating cross-account, multi-region (US/APAC/Japan) access, cutting average onboarding time by 30%',
            'Engineered nightly data pipelines on Athena and S3, coding ClickHouse queries with client-driven export controls and cross-team S3 access via AWS SAM, plus monitoring to ensure reliable ingestion',
            'Drove release delivery of three production ML models (Propensity-to-Purchase, Discount Optimization, and Send Time Optimization) on a serverless platform (Lambda, SQS, EventBridge, SageMaker), owning release planning, deployment readiness, and cross-functional dependencies through production launch',
            'Delivered a queue-driven (SQS) export pipeline on a scheduled cadence to return model scores to clients, safely handling concurrent multi-exports',
            'Shipped a run-tracking service (Lambda + DynamoDB) storing training/scoring runs by month with a query API, giving teams operational visibility into model-run history',
          ],
        },
        {
          heading: 'Platform & Backend Systems',
          items: [
            'Developed a containerized API proxy and token management system on AWS ECS/Fargate, improving authentication reliability and horizontal scalability, sustaining a 400K messages/hour SLA (100K per container across 4 containers)',
            'Drove zero-downtime migration from Oracle to MySQL, including schema redesign, data migration strategy, and implementing code changes to eliminate legacy database dependencies, eliminating over $100K in annual Oracle licensing and support costs',
            'Coordinated seamless migration of image caching infrastructure from Akamai to Cloudflare across 125 client domains, updating application code and partnering with clients to manage certificate changes with zero service disruption',
            'Developed backend services for authentication, campaign data, service health, and DynamoDB integrations in high-throughput systems',
            'Defined API contracts using Swagger/OpenAPI to support cross-team and client-facing integrations, improving implementation clarity across engineering, SRE, and partner teams',
          ],
        },
        {
          heading: 'Observability & Reliability',
          items: [
            'Led development of a custom observability framework (structured logging, distributed tracing, Prometheus, Grafana) for high-throughput, time-sensitive systems processing thousands of event-based messages per minute',
            'Built AI-powered incident summarization system using AWS Lambda, SAM, DynamoDB, Claude, Slack, and Jira to ingest CloudWatch alarms and Bitbucket pipeline failures, consolidating repeat alerts from the same failing service into single incidents and generating operational summaries, cutting post-mortem turnaround from days to hours; later rebuilt and extended it as a live personal system with Datadog and GitHub Actions ingestion (incidents.hihelloreid.com)',
          ],
        },
      ],
    },
    {
      company: 'Cheetah Digital',
      role: 'Technical Program Manager / Software Developer',
      period: '2015 – 2021',
      achievements: [
        'Led Agile delivery processes as Scrum Master across multiple engineering teams, improving planning accuracy and execution consistency',
        'Built backend services and data-processing systems supporting high-volume client workloads',
        'Partnered directly with enterprise clients to scope integrations, troubleshoot data and workflow issues, and translate client requirements into backend delivery plans',
      ],
    },
    {
      company: 'CheetahMail / Experian',
      role: 'Solutions Developer / Client Solutions Team',
      period: '2008 – 2015',
      achievements: [
        'Served as developer and Scrum Master across product development and client solutions teams, partnering with clients, account teams, and engineering to deliver custom technical solutions',
        'Designed and implemented client-specific remarketing and personalization campaigns using behavioral data from Coremetrics, Google Analytics, and Omniture, including abandoned-cart and browse-recovery workflows',
        'Built automated ETL pipelines to ingest, parse, validate, and transform client data feeds in text and XML formats into BerkeleyDB/CDB-backed systems',
        'Integrated client imports, exports, and APIs, translating business requirements into scalable data workflows and third-party platform integrations',
      ],
    },
  ],
  // Timeline bar labels only. The experience section and the PDF name Zeta
  // Global as employer of record; the bar keeps Marigold visible at a glance.
  timelineEntries: [
    {
      company: 'Marigold → Zeta Global',
      role: 'Senior Technical Program Manager / Platform Engineer',
      period: '2021 – 2026',
    },
    {
      company: 'Cheetah Digital',
      role: 'Technical Program Manager / Software Developer',
      period: '2015 – 2021',
    },
    {
      company: 'CheetahMail / Experian',
      role: 'Solutions Developer / Client Solutions Team',
      period: '2008 – 2015',
    },
  ],
  education: [
    {
      school: 'Tulane University',
      degree: 'Bachelor of Arts, International Relations',
      period: '',
    },
  ],
  certifications: [
    {
      name: 'AWS Solutions Architect – Associate',
      issuer: 'Amazon Web Services',
    },
    {
      name: 'Certified Scrum Master (CSM)',
      issuer: 'Scrum Alliance',
    },
  ],
}

export default resume
