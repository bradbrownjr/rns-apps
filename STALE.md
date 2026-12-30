# Stale code: deferred cleanup

Intentional technical debt and leftovers kept on purpose, each with a condition
for removing it.

## Leftover test files in /tmp

**What:** on the development machine only, nothing in this repo:

- `/tmp/claude-1000/s/037766576953/scratchpad/rns-apps` and
  `/tmp/claude-1000/s/838863620187/scratchpad/rns-apps`: copies of this repo without git history,
  about 3,300 files. Compare them with the repo first, in case one holds an edit that
  was never committed.

**Why it still exists:** left by earlier work sessions and found on 2026-12-30, after
`/tmp` ran out of room for more files. Nobody has checked the contents in full.

**Before removing:** follow "Housekeeping" in the global `CLAUDE.md`. Look inside
each folder for unsaved work and anything worth keeping, check that no program or
open session uses it, and ask Brad about anything unclear.

**Remove when:** now, once those checks pass. Delete this entry when none of the paths
above exist. The system also deletes `/tmp` files that go unused for 10 days, so some
may already be gone.

**Added:** 2026-12-30.
