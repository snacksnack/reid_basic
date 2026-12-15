// `npm run stamp:pages`: refresh src/data/page-lastmod.json after a page's
// content changes (RC1-829). Commit the result with the change.

import { readStamps, restamp, staleRoutes, writeStamps } from './pageStamps'

const stamps = readStamps()
const stale = staleRoutes(stamps)
const today = new Date().toISOString().slice(0, 10)
writeStamps(restamp(stamps, today))
console.log(stale.length ? `restamped ${stale.join(', ')} to ${today}` : 'all page stamps current')
