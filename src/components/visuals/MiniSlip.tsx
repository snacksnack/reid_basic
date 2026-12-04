import type { SlipScenario } from '../../data/programCopilot'
import './MiniSlip.css'

interface MiniSlipProps {
  scenarios: SlipScenario[]
  caption: string
}

const moved = (days: number) => (days === 0 ? 'no change' : `+${days} days`)

// The same what-if at two sizes (RC1-731): each story's forecast finish before
// and after, so the absorbed slip and the propagated one sit side by side.
export default function MiniSlip({ scenarios, caption }: MiniSlipProps) {
  return (
    <figure
      className="msl"
      role="img"
      aria-label={scenarios
        .map(
          (s) =>
            `${s.label}: ${s.moves
              .map((m) => `${m.key} ${m.from} to ${m.to}, ${moved(m.days)}`)
              .join('; ')}`,
        )
        .join('. ')}
    >
      {scenarios.map((s) => (
        <div className="msl-scenario" key={s.label}>
          <div className="msl-label">{s.label}</div>
          <ul className="msl-moves">
            {s.moves.map((m) => (
              <li className={`msl-move${m.days === 0 ? ' still' : ''}`} key={m.key}>
                <span className="msl-story">
                  {m.key} · {m.title}
                </span>
                <span className="msl-dates">
                  {m.from} → {m.to}
                </span>
                <span className="msl-delta">{moved(m.days)}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <figcaption className="msl-caption">{caption}</figcaption>
    </figure>
  )
}
