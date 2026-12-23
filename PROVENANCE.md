# Provenance

Code and data copied from other repositories under the same GitHub folder.
When a file listed here changes, check whether the source needs the same
change, and offer it upstream.

## Copied

| Local path | Source repo | Source path | Source commit | Copied | Local changes |
|------------|-------------|-------------|---------------|--------|---------------|
| lib/geo.py | bpq-apps | apps/predict/geo.py | 3aba9dc | 2026-10-06 | `regions.json` path points at `data/` |
| lib/ionosphere.py | bpq-apps | apps/predict/ionosphere.py | 802d4f1 | 2026-10-06 | `datetime.utcnow()` replaced with timezone-aware `datetime.now(timezone.utc)` |
| data/regions.json | bpq-apps | apps/predict/regions.json | 3aba9dc | 2026-10-06 | none |
| data/forms/*.frm | bpq-apps | apps/forms/*.frm | c2f6ed5 | 2026-10-06 | none |
| pages/about.mu (`LAKEHOUSE`) | mainelan | identity/lakehouse.txt | 5cb07d7 | 2026-12-23 | none |
| data/question_pools/*.json | bpq-apps | apps/question_pools/*.json | untracked | 2026-10-06 | none (bpq-apps git-ignores these; hamtest.py downloads them) |

## Ported

These were rewritten for NomadNet rather than copied, so they don't sync
line for line. A bug fixed in one may still exist in the other.

| Local path | Source repo | Source path |
|------------|-------------|-------------|
| lib/formsfmt.py, pages/forms.mu | bpq-apps | apps/forms.py |
| lib/ical.py, pages/calendar.mu | bpq-apps | apps/eventcal.py |
| lib/htmltext.py | bpq-apps | apps/htmlview.py |
| pages/antenna.mu | bpq-apps | apps/antenna.py |
| pages/dict.mu | bpq-apps | apps/dict.py |
| pages/gopher.mu | bpq-apps | apps/gopher.py |
| pages/hamqsl.mu | bpq-apps | apps/hamqsl.py |
| pages/hamtest.mu | bpq-apps | apps/hamtest.py |
| pages/news.mu | bpq-apps | apps/rss-news.py |
| pages/predict.mu | bpq-apps | apps/predict.py |
| pages/qrz.mu | bpq-apps | apps/qrz3.py |
| pages/repeater.mu | bpq-apps | apps/repeater.py |
| pages/space.mu | bpq-apps | apps/space.py |
| pages/wall.mu | bpq-apps | apps/wall.py |
| pages/wiki.mu | bpq-apps | apps/wiki.py |
| pages/www.mu | bpq-apps | apps/www.py |
| pages/wx.mu | bpq-apps | apps/wx.py |
| pages/wx-me.mu | bpq-apps | apps/wx-me.py |
