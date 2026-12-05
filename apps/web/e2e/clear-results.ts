import { rmSync } from 'node:fs'
import { join } from 'node:path'

import { OUT } from './helpers'

// The accessibility results and walkthrough evidence are appended screen by screen. Start each
// run with empty files for the kinds it writes, so the counts are this run's screens only (a
// leftover file once made 44 kiosk screens count twice). A mocked run (`e2e:screens`) owns the
// screens and staff files; a real-API run (`e2e:walkthroughs`) owns demo-day and walkthroughs.
export default function clearResults() {
  const kinds =
    process.env.E2E_API === '1' ? ['demo-day', 'walkthroughs', 'walkthroughs-staff'] : ['screens', 'staff']
  for (const kind of kinds) {
    rmSync(join(OUT, `a11y-${kind}.jsonl`), { force: true })
    rmSync(join(OUT, `${kind}.jsonl`), { force: true })
  }
}
