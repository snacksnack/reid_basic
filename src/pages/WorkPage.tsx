import { useEffect, useState } from 'react'
import TestbedStatusBar from '../testbed/TestbedStatusBar'
import ProjectIndex from '../components/ProjectIndex'
import ContactModal from '../components/ContactModal'
import ChatBot, { type FabCta, type PromptChip } from '../components/ChatBot'
import resume from '../data/resume'
import { downloadHref } from '../data/visitTag'
import './ProjectPage.css'

// This page is about the projects, so the starter chips lead with a projects
// question; role fit keeps its slot since the FAB label still points to it.
const WORK_CHIPS: PromptChip[] = [
  {
    label: 'Walk me through these projects',
    value: 'Give me an overview of Reid’s personal projects.',
  },
  { label: 'See how he fits your role', match: true },
  {
    label: 'Which project shows his TPM skills?',
    value: 'Which of Reid’s projects best shows his TPM skills?',
  },
]

// No `match`: on this page the pill opens plain chat, not role-fit mode.
const WORK_FAB_CTA: FabCta = { label: 'Ask about my projects' }

// The project index on its own shareable URL (RC1-226). Unlike the two project
// overview pages, this one carries the site's status bar rather than the
// pp-nav — /work is a top-level destination, so the availability line and the
// PDF/DOCX/Contact actions belong on it. (Only one sticky bar: the status bar
// and .pp-nav both pin to top: 0 and would overlap.)
//
// The index below renders its own thesis line, so the hero deliberately stops
// at the title instead of repeating it.
export default function WorkPage() {
  const [contactOpen, setContactOpen] = useState(false)

  useEffect(() => {
    document.title = 'Work — Reid Collins'
    // A group anchor (/work#engagements, RC1-765) lands on its group; anything
    // else starts at the top. The index renders client-side, so the browser's
    // own hash jump has nothing to land on and is redone here.
    const target = window.location.hash
      ? document.getElementById(decodeURIComponent(window.location.hash.slice(1)))
      : null
    if (target) target.scrollIntoView()
    else window.scrollTo(0, 0)
  }, [])

  return (
    <div className="tb-skin pp-page">
      <TestbedStatusBar
        location={resume.contact?.location}
        onContactClick={() => setContactOpen(true)}
        currentPath="/work"
      />

      <header className="pp-hero wp-hero">
        <a className="pp-nav-back wp-back" href="/">
          ← Reid Collins
        </a>
        <span className="pp-kicker">Projects</span>
        <h1 className="pp-hero-title">Selected work</h1>
      </header>

      <ProjectIndex />

      <footer className="pp-foot">
        <a className="pp-btn pp-btn-primary" href={downloadHref('pdf')}>
          Download résumé
        </a>
        <button className="pp-btn" type="button" onClick={() => setContactOpen(true)}>
          Contact Reid
        </button>
        <a className="pp-nav-back" href="/">
          ← Back to résumé
        </a>
      </footer>

      <ChatBot chips={WORK_CHIPS} fabCta={WORK_FAB_CTA} />
      <ContactModal isOpen={contactOpen} onClose={() => setContactOpen(false)} />
    </div>
  )
}
