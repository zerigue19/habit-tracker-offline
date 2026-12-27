#!/usr/bin/env python3
"""Habit Tracker Offline - track habits, streaks and completion locally.

Developer: Zeraig Amine
Python 3, standard library only (SQLite). No account, no cloud, no network.

Streak definitions (also stated in the README):
- Daily streak: consecutive calendar days with a check-in. The current
  daily streak counts back from today, or from yesterday when today has
  no check-in yet (today is not over, so it does not break the streak).
- Weekly streak: consecutive ISO weeks (Monday-Sunday) in which the
  number of check-ins reached the habit's weekly target. The current
  week joins the streak only once its target is met; an unfinished
  current week below target does not break the streak.
- Completion rate for the last N days: check-ins in the window divided
  by the expected check-ins at target pace (target_per_week * N / 7),
  capped at 100%.
"""

import argparse
import csv
import html
import io
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

VERSION = "1.0.0"
DEVELOPER = "Zeraig Amine"

SCHEMA = """
CREATE TABLE IF NOT EXISTS habits (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    target_per_week INTEGER NOT NULL CHECK (target_per_week BETWEEN 1 AND 7),
    created TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS checkins (
    habit_id INTEGER NOT NULL REFERENCES habits(id),
    day TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (habit_id, day)
);
"""


class HabitError(Exception):
    """User-facing error with a clear message."""


def parse_day(text, field="date"):
    try:
        return date.fromisoformat(text)
    except (ValueError, TypeError):
        raise HabitError(f"invalid {field}: {text!r} (expected YYYY-MM-DD)")


def connect(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_habit(conn, name):
    row = conn.execute(
        "SELECT * FROM habits WHERE name_key = ?", (name.strip().lower(),)
    ).fetchone()
    if row is None:
        raise HabitError(f"unknown habit: {name!r} (add it first with add-habit)")
    return row


def add_habit(conn, name, target_per_week, created=None, note=""):
    name = name.strip()
    if not name:
        raise HabitError("habit name must not be empty")
    if not 1 <= target_per_week <= 7:
        raise HabitError("target per week must be between 1 and 7")
    created = created or date.today()
    try:
        cur = conn.execute(
            "INSERT INTO habits (name, name_key, target_per_week, created, note)"
            " VALUES (?, ?, ?, ?, ?)",
            (name, name.lower(), target_per_week, created.isoformat(), note),
        )
    except sqlite3.IntegrityError:
        raise HabitError(f"habit already exists: {name!r}")
    conn.commit()
    return cur.lastrowid


def set_archived(conn, name, archived):
    habit = get_habit(conn, name)
    conn.execute("UPDATE habits SET archived = ? WHERE id = ?",
                 (1 if archived else 0, habit["id"]))
    conn.commit()
    return habit["name"]


def checkin(conn, name, day=None, note="", today=None):
    habit = get_habit(conn, name)
    if habit["archived"]:
        raise HabitError(f"habit is archived: {habit['name']!r} (unarchive it first)")
    day = day or date.today()
    today = today or date.today()
    if day > today:
        raise HabitError(f"cannot check in for a future date: {day.isoformat()}")
    if day < date.fromisoformat(habit["created"]):
        raise HabitError(
            f"check-in {day.isoformat()} is before the habit was created "
            f"({habit['created']})")
    try:
        conn.execute("INSERT INTO checkins (habit_id, day, note) VALUES (?, ?, ?)",
                     (habit["id"], day.isoformat(), note))
    except sqlite3.IntegrityError:
        raise HabitError(f"already checked in: {habit['name']!r} on {day.isoformat()}")
    conn.commit()
    return habit["name"], day


def uncheck(conn, name, day):
    habit = get_habit(conn, name)
    cur = conn.execute("DELETE FROM checkins WHERE habit_id = ? AND day = ?",
                       (habit["id"], day.isoformat()))
    conn.commit()
    if cur.rowcount == 0:
        raise HabitError(f"no check-in to remove: {habit['name']!r} on {day.isoformat()}")
    return habit["name"], day


def checkin_days(conn, habit_id):
    rows = conn.execute(
        "SELECT day FROM checkins WHERE habit_id = ? ORDER BY day", (habit_id,))
    return [date.fromisoformat(r["day"]) for r in rows]


def daily_streaks(days, today):
    """Return (current, longest) consecutive-day streaks."""
    if not days:
        return 0, 0
    day_set = set(days)
    longest = run = 1
    for prev, cur in zip(days, days[1:]):
        run = run + 1 if cur - prev == timedelta(days=1) else 1
        longest = max(longest, run)
    anchor = today if today in day_set else today - timedelta(days=1)
    current = 0
    while anchor in day_set:
        current += 1
        anchor -= timedelta(days=1)
    return current, longest


def _week_start(day):
    return day - timedelta(days=day.weekday())


def weekly_streaks(days, target_per_week, today):
    """Return (current, longest) consecutive weeks meeting the target."""
    counts = {}
    for day in days:
        counts[_week_start(day)] = counts.get(_week_start(day), 0) + 1
    met = sorted(w for w, c in counts.items() if c >= target_per_week)
    if not met:
        return 0, 0
    longest = run = 1
    for prev, cur in zip(met, met[1:]):
        run = run + 1 if cur - prev == timedelta(weeks=1) else 1
        longest = max(longest, run)
    this_week = _week_start(today)
    anchor = this_week if this_week in counts and counts[this_week] >= target_per_week \
        else this_week - timedelta(weeks=1)
    current = 0
    while anchor in counts and counts[anchor] >= target_per_week:
        current += 1
        anchor -= timedelta(weeks=1)
    return current, longest


def completion(days, target_per_week, today, window):
    """Check-ins and target-pace completion percent over the last `window` days."""
    start = today - timedelta(days=window - 1)
    count = sum(1 for d in days if start <= d <= today)
    expected = target_per_week * window / 7
    percent = min(100.0, count / expected * 100) if expected else 0.0
    return count, round(percent, 1)


def habit_stats(conn, habit, today):
    days = checkin_days(conn, habit["id"])
    created = date.fromisoformat(habit["created"])
    d_cur, d_long = daily_streaks(days, today)
    w_cur, w_long = weekly_streaks(days, habit["target_per_week"], today)
    c7, p7 = completion(days, habit["target_per_week"], today, 7)
    c30, p30 = completion(days, habit["target_per_week"], today, 30)
    day_set = set(days)
    missed = []
    cursor = max(created, today - timedelta(days=6))
    while cursor <= today:
        if cursor not in day_set:
            missed.append(cursor.isoformat())
        cursor += timedelta(days=1)
    this_week = _week_start(today)
    week_count = sum(1 for d in days if _week_start(d) == this_week)
    return {
        "name": habit["name"],
        "target_per_week": habit["target_per_week"],
        "created": habit["created"],
        "archived": bool(habit["archived"]),
        "total_checkins": len(days),
        "checked_in_today": today in day_set,
        "this_week": week_count,
        "daily_streak_current": d_cur,
        "daily_streak_longest": d_long,
        "weekly_streak_current": w_cur,
        "weekly_streak_longest": w_long,
        "last_7_days": {"checkins": c7, "completion_percent": p7},
        "last_30_days": {"checkins": c30, "completion_percent": p30},
        "missed_last_7_days": missed,
    }


def all_stats(conn, today, include_archived=False):
    sql = "SELECT * FROM habits"
    if not include_archived:
        sql += " WHERE archived = 0"
    sql += " ORDER BY name_key"
    return [habit_stats(conn, h, today) for h in conn.execute(sql)]


def _write_new(path, text):
    try:
        with open(path, "x", encoding="utf-8", newline="") as fh:
            fh.write(text)
    except FileExistsError:
        raise HabitError(f"refusing to overwrite existing file: {path}")


def export_csv(conn, path):
    rows = conn.execute(
        "SELECT h.name AS habit, h.target_per_week, c.day AS date, c.note"
        " FROM checkins c JOIN habits h ON h.id = c.habit_id"
        " ORDER BY h.name_key, c.day")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["habit", "target_per_week", "date", "note"])
    count = 0
    for r in rows:
        writer.writerow([r["habit"], r["target_per_week"], r["date"], r["note"]])
        count += 1
    _write_new(path, buf.getvalue())
    return count


def export_json(conn, path, today):
    habits = []
    for h in conn.execute("SELECT * FROM habits ORDER BY name_key"):
        entry = habit_stats(conn, h, today)
        entry["checkins"] = [d.isoformat() for d in checkin_days(conn, h["id"])]
        habits.append(entry)
    payload = {"generated": today.isoformat(), "developer": DEVELOPER,
               "habits": habits}
    _write_new(path, json.dumps(payload, indent=2) + "\n")
    return len(habits)


def import_csv(conn, path, today=None):
    """Import habit,target_per_week,date,note rows. All-or-nothing."""
    today = today or date.today()
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise HabitError(f"cannot read {path}: {exc.strerror or exc}")
    reader = csv.DictReader(io.StringIO(text))
    required = {"habit", "target_per_week", "date"}
    if reader.fieldnames is None or not required.issubset(
            {f.strip() for f in reader.fieldnames}):
        raise HabitError("CSV header must contain: habit,target_per_week,date[,note]")
    imported = skipped = 0
    try:
        for lineno, row in enumerate(reader, start=2):
            name = (row.get("habit") or "").strip()
            if not name:
                raise HabitError(f"line {lineno}: empty habit name")
            try:
                target = int((row.get("target_per_week") or "").strip())
            except ValueError:
                raise HabitError(f"line {lineno}: target_per_week is not a number")
            if not 1 <= target <= 7:
                raise HabitError(f"line {lineno}: target_per_week must be 1-7")
            try:
                day = parse_day((row.get("date") or "").strip())
            except HabitError:
                raise HabitError(f"line {lineno}: invalid date {row.get('date')!r}")
            if day > today:
                raise HabitError(f"line {lineno}: future date {day.isoformat()}")
            note = (row.get("note") or "").strip()
            existing = conn.execute(
                "SELECT * FROM habits WHERE name_key = ?", (name.lower(),)).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO habits (name, name_key, target_per_week, created)"
                    " VALUES (?, ?, ?, ?)",
                    (name, name.lower(), target, day.isoformat()))
                existing = conn.execute(
                    "SELECT * FROM habits WHERE name_key = ?",
                    (name.lower(),)).fetchone()
            else:
                if existing["target_per_week"] != target:
                    raise HabitError(
                        f"line {lineno}: target {target} conflicts with existing "
                        f"habit {existing['name']!r} target "
                        f"{existing['target_per_week']}")
                if day < date.fromisoformat(existing["created"]):
                    conn.execute("UPDATE habits SET created = ? WHERE id = ?",
                                 (day.isoformat(), existing["id"]))
            cur = conn.execute(
                "INSERT OR IGNORE INTO checkins (habit_id, day, note)"
                " VALUES (?, ?, ?)", (existing["id"], day.isoformat(), note))
            if cur.rowcount:
                imported += 1
            else:
                skipped += 1
    except HabitError:
        conn.rollback()
        raise
    conn.commit()
    return imported, skipped


def html_report(conn, path, today):
    stats = all_stats(conn, today, include_archived=True)
    rows = []
    for s in stats:
        rows.append(
            "<tr><td>{name}</td><td>{target}/week</td><td>{week}</td>"
            "<td>{dcur} (best {dlong})</td><td>{wcur} (best {wlong})</td>"
            "<td>{p7}%</td><td>{p30}%</td><td>{total}</td>"
            "<td>{state}</td></tr>".format(
                name=html.escape(s["name"]), target=s["target_per_week"],
                week=s["this_week"], dcur=s["daily_streak_current"],
                dlong=s["daily_streak_longest"], wcur=s["weekly_streak_current"],
                wlong=s["weekly_streak_longest"],
                p7=s["last_7_days"]["completion_percent"],
                p30=s["last_30_days"]["completion_percent"],
                total=s["total_checkins"],
                state="archived" if s["archived"] else "active"))
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Habit report - {today.isoformat()}</title>
<style>body{{font-family:sans-serif;margin:2em}}table{{border-collapse:collapse}}
th,td{{border:1px solid #999;padding:4px 10px;text-align:left}}</style></head>
<body><h1>Habit report - {today.isoformat()}</h1>
<table><tr><th>Habit</th><th>Target</th><th>This week</th><th>Daily streak</th>
<th>Weekly streak</th><th>Last 7 days</th><th>Last 30 days</th>
<th>Total check-ins</th><th>State</th></tr>
{''.join(rows) if rows else '<tr><td colspan="9">No habits yet.</td></tr>'}
</table><p>Generated offline by Habit Tracker Offline {VERSION} - {DEVELOPER}</p>
</body></html>
"""
    _write_new(path, doc)
    return len(stats)


def format_stats(s):
    lines = [
        f"{s['name']}  (target {s['target_per_week']}/week"
        f"{', archived' if s['archived'] else ''})",
        f"  today: {'done' if s['checked_in_today'] else 'not yet'}"
        f"   this week: {s['this_week']}/{s['target_per_week']}"
        f"   total check-ins: {s['total_checkins']}",
        f"  daily streak: {s['daily_streak_current']} "
        f"(longest {s['daily_streak_longest']})"
        f"   weekly streak: {s['weekly_streak_current']} "
        f"(longest {s['weekly_streak_longest']})",
        f"  last 7 days: {s['last_7_days']['checkins']} check-ins, "
        f"{s['last_7_days']['completion_percent']}% of target pace",
        f"  last 30 days: {s['last_30_days']['checkins']} check-ins, "
        f"{s['last_30_days']['completion_percent']}% of target pace",
        f"  missed (last 7 days): "
        f"{', '.join(s['missed_last_7_days']) or 'none'}",
    ]
    return "\n".join(lines)


def build_parser():
    p = argparse.ArgumentParser(
        prog="habit_tracker.py",
        description="Offline habit tracker with streaks (SQLite, no account).")
    p.add_argument("--db", default="habits.db", help="SQLite database file")
    p.add_argument("--version", action="version",
                   version=f"Habit Tracker Offline {VERSION} - {DEVELOPER}")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("add-habit", help="add a habit")
    a.add_argument("name")
    a.add_argument("--target", type=int, default=7,
                   help="target check-ins per week, 1-7 (default 7)")
    a.add_argument("--created", help="creation date YYYY-MM-DD (default today)")
    a.add_argument("--note", default="")

    sub.add_parser("list", help="list habits").add_argument(
        "--archived", action="store_true", help="include archived habits")

    c = sub.add_parser("checkin", help="check in a habit")
    c.add_argument("name")
    c.add_argument("--date", help="YYYY-MM-DD (default today)")
    c.add_argument("--note", default="")

    u = sub.add_parser("uncheck", help="remove a check-in")
    u.add_argument("name")
    u.add_argument("--date", required=True)

    for cmd in ("archive", "unarchive"):
        sub.add_parser(cmd).add_argument("name")

    r = sub.add_parser("report", help="report for all active habits")
    r.add_argument("--today", help="treat this date as today (YYYY-MM-DD)")
    r.add_argument("--archived", action="store_true")

    s = sub.add_parser("stats", help="stats for one habit")
    s.add_argument("name")
    s.add_argument("--today")

    sub.add_parser("export-csv").add_argument("path")
    sub.add_parser("export-json").add_argument("path")
    sub.add_parser("import-csv").add_argument("path")
    h = sub.add_parser("html", help="write an HTML report")
    h.add_argument("path")
    h.add_argument("--today")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    conn = connect(args.db)
    try:
        if args.command == "add-habit":
            created = parse_day(args.created, "created") if args.created else None
            add_habit(conn, args.name, args.target, created, args.note)
            print(f"Added habit {args.name!r} (target {args.target}/week).")
        elif args.command == "list":
            sql = "SELECT * FROM habits"
            if not args.archived:
                sql += " WHERE archived = 0"
            rows = list(conn.execute(sql + " ORDER BY name_key"))
            if not rows:
                print("No habits yet. Add one with add-habit.")
            for h in rows:
                print(f"- {h['name']}  target {h['target_per_week']}/week"
                      f"  since {h['created']}"
                      f"{'  [archived]' if h['archived'] else ''}")
        elif args.command == "checkin":
            day = parse_day(args.date) if args.date else None
            name, day = checkin(conn, args.name, day, args.note)
            print(f"Checked in {name!r} on {day.isoformat()}.")
        elif args.command == "uncheck":
            name, day = uncheck(conn, args.name, parse_day(args.date))
            print(f"Removed check-in {name!r} on {day.isoformat()}.")
        elif args.command in ("archive", "unarchive"):
            name = set_archived(conn, args.name, args.command == "archive")
            print(f"{'Archived' if args.command == 'archive' else 'Unarchived'}"
                  f" {name!r}.")
        elif args.command == "report":
            today = parse_day(args.today, "today") if args.today else date.today()
            stats = all_stats(conn, today, args.archived)
            if not stats:
                print("No active habits.")
            print("\n\n".join(format_stats(s) for s in stats))
        elif args.command == "stats":
            today = parse_day(args.today, "today") if args.today else date.today()
            print(format_stats(habit_stats(conn, get_habit(conn, args.name), today)))
        elif args.command == "export-csv":
            print(f"Exported {export_csv(conn, args.path)} check-ins to {args.path}.")
        elif args.command == "export-json":
            n = export_json(conn, args.path, date.today())
            print(f"Exported {n} habits to {args.path}.")
        elif args.command == "import-csv":
            imported, skipped = import_csv(conn, args.path)
            print(f"Imported {imported} check-ins ({skipped} duplicates skipped).")
        elif args.command == "html":
            today = parse_day(args.today, "today") if args.today else date.today()
            n = html_report(conn, args.path, today)
            print(f"Wrote HTML report for {n} habits to {args.path}.")
    except HabitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
