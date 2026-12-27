# Habit Tracker Offline

Track habits, streaks and completion rates entirely offline - no account,
no cloud, no subscription, and no health data on someone else's server.
Everything stays in a local SQLite database on your own machine.

**Developer: Zeraig Amine** · Python 3, standard library only · MIT license

## Features

- Habits with a weekly target (1-7 check-ins per week), so "walk 5 times
  a week" is a first-class goal, not a failed daily streak
- Check-in by date with duplicate protection; future dates and dates
  before the habit was created are refused; `uncheck` removes a mistake
- Daily streaks (current and longest) and weekly streaks (consecutive
  ISO weeks that met the target), defined precisely below
- Completion rate over the last 7 and 30 days as a percent of target
  pace, plus the missed days of the last week
- Archive habits you pause: they leave the report and refuse check-ins
  until unarchived, without losing history
- CSV import (all-or-nothing, errors carry the line number, duplicates
  skipped), CSV and JSON export, and a printable HTML report
- Exports refuse to overwrite an existing file

## How streaks are counted

- **Daily streak:** consecutive calendar days with a check-in. The
  current streak counts back from today, or from yesterday when today
  has no check-in yet - today is not over, so it does not break it.
- **Weekly streak:** consecutive ISO weeks (Monday-Sunday) reaching the
  weekly target. The current week joins only once its target is met; an
  unfinished week below target does not break the streak.
- **Completion:** check-ins in the window divided by the expected
  check-ins at target pace (`target_per_week * days / 7`), capped at
  100%.

## Quick start

```bash
python habit_tracker.py --db mine.db add-habit "Morning walk" --target 5
python habit_tracker.py --db mine.db add-habit "Read 20 minutes" --target 7
python habit_tracker.py --db mine.db checkin "Morning walk"
python habit_tracker.py --db mine.db report
```

## Example (real output)

Habits created 2026-12-01; "Morning walk" checked in 2026-12-21 to
2026-12-26, "Read 20 minutes" on 2026-12-25 to 2026-12-27, then
`report --today 2026-12-27`:

```text
Morning walk  (target 5/week)
  today: not yet   this week: 6/5   total check-ins: 6
  daily streak: 6 (longest 6)   weekly streak: 1 (longest 1)
  last 7 days: 6 check-ins, 100.0% of target pace
  last 30 days: 6 check-ins, 28.0% of target pace
  missed (last 7 days): 2026-12-27

Read 20 minutes  (target 7/week)
  today: done   this week: 3/7   total check-ins: 3
  daily streak: 3 (longest 3)   weekly streak: 0 (longest 0)
  last 7 days: 3 check-ins, 42.9% of target pace
  last 30 days: 3 check-ins, 10.0% of target pace
  missed (last 7 days): 2026-12-21, 2026-12-22, 2026-12-23, 2026-12-24
```

The same data ships as `examples/checkins.csv`:

```bash
python habit_tracker.py --db mine.db import-csv examples/checkins.csv
python habit_tracker.py --db mine.db export-csv backup.csv
python habit_tracker.py --db mine.db export-json backup.json
python habit_tracker.py --db mine.db html report.html
```

## Commands

| Command | What it does |
| --- | --- |
| `add-habit NAME --target N` | Add a habit (target 1-7 per week) |
| `list [--archived]` | List habits |
| `checkin NAME [--date YYYY-MM-DD]` | Check in (default today) |
| `uncheck NAME --date YYYY-MM-DD` | Remove a check-in |
| `archive NAME` / `unarchive NAME` | Pause or resume a habit |
| `report [--today DATE] [--archived]` | Stats for all active habits |
| `stats NAME` | Stats for one habit |
| `import-csv FILE` | Import `habit,target_per_week,date,note` rows |
| `export-csv FILE` / `export-json FILE` | Export (never overwrites) |
| `html FILE` | Printable HTML report (never overwrites) |

## Limits

- One check-in per habit per day: this tracks days done, not repetitions
  or quantities (no "8 glasses of water" counter).
- No reminders or notifications - it is a local CLI, not a phone app.
- The SQLite database is not encrypted; anyone with the file can read it.

## Tests

```bash
python -m unittest discover -s tests
```

24 tests cover streak rules (including unfinished today/week),
completion math, duplicate/future/archived refusals, CSV round-trip and
all-or-nothing import, overwrite refusal, and HTML escaping.

## License

MIT - see [LICENSE](LICENSE). Developed by **Zeraig Amine**.
