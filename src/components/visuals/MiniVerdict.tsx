import type { VerdictRow } from '../../data/workbookToApp'
import './MiniVerdict.css'

interface MiniVerdictProps {
  rows: VerdictRow[]
  caption: string
}

const fmt = (n: number) => n.toLocaleString('en-US')

// How each measured set came out (RC1-698): one stacked bar per set, every
// segment labeled with its count, so a refusal reads as its own outcome rather
// than as a gap in the agreement bar.
export default function MiniVerdict({ rows, caption }: MiniVerdictProps) {
  return (
    <figure
      className="mvd"
      role="img"
      aria-label={rows
        .map((r) => `${r.label}: ${r.segments.map((s) => `${fmt(s.count)} ${s.label}`).join(', ')}`)
        .join('. ')}
    >
      {rows.map((r) => {
        const total = r.segments.reduce((sum, s) => sum + s.count, 0)
        return (
          <div className="mvd-row" key={r.label}>
            <div className="mvd-label">{r.label}</div>
            <div className="mvd-bar">
              {r.segments.map((s) => (
                <span
                  key={s.label}
                  className={`mvd-seg ${s.tone}`}
                  style={{ width: `${Math.max((s.count / total) * 100, 1.5)}%` }}
                />
              ))}
            </div>
            <ul className="mvd-legend">
              {r.segments.map((s) => (
                <li key={s.label} className={`mvd-key ${s.tone}`}>
                  {fmt(s.count)} {s.label}
                </li>
              ))}
            </ul>
          </div>
        )
      })}
      <figcaption className="mvd-caption">{caption}</figcaption>
    </figure>
  )
}
