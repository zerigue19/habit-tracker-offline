import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import habit_tracker as ht

TODAY = date(2026, 12, 27)  # a Sunday


class HabitTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "habits.db"
        self.conn = ht.connect(self.db)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add(self, name="Read", target=5, created=date(2026, 12, 1)):
        ht.add_habit(self.conn, name, target, created)

    def check(self, name, *days):
        for d in days:
            ht.checkin(self.conn, name, d, today=TODAY)

    def stats(self, name="Read"):
        return ht.habit_stats(self.conn, ht.get_habit(self.conn, name), TODAY)

    def test_add_and_list_case_insensitive(self):
        self.add()
        self.assertEqual(ht.get_habit(self.conn, "read")["name"], "Read")
        with self.assertRaises(ht.HabitError):
            self.add("READ")

    def test_target_validation(self):
        for bad in (0, 8):
            with self.assertRaises(ht.HabitError):
                ht.add_habit(self.conn, f"H{bad}", bad)

    def test_empty_name_rejected(self):
        with self.assertRaises(ht.HabitError):
            ht.add_habit(self.conn, "  ", 3)

    def test_duplicate_checkin_refused(self):
        self.add()
        self.check("Read", TODAY)
        with self.assertRaises(ht.HabitError):
            self.check("Read", TODAY)

    def test_future_checkin_refused(self):
        self.add()
        with self.assertRaises(ht.HabitError):
            ht.checkin(self.conn, "Read", TODAY + timedelta(days=1), today=TODAY)

    def test_checkin_before_creation_refused(self):
        self.add(created=date(2026, 12, 10))
        with self.assertRaises(ht.HabitError):
            self.check("Read", date(2026, 12, 9))

    def test_unknown_habit(self):
        with self.assertRaises(ht.HabitError):
            ht.checkin(self.conn, "Nope", TODAY, today=TODAY)

    def test_daily_streak_current_and_longest(self):
        self.add(target=7)
        days = [date(2026, 12, d) for d in (20, 21, 22, 23, 25, 26, 27)]
        self.check("Read", *days)
        s = self.stats()
        self.assertEqual(s["daily_streak_current"], 3)
        self.assertEqual(s["daily_streak_longest"], 4)

    def test_daily_streak_survives_unfinished_today(self):
        self.add(target=7)
        self.check("Read", date(2026, 12, 25), date(2026, 12, 26))
        self.assertEqual(self.stats()["daily_streak_current"], 2)
        self.assertFalse(self.stats()["checked_in_today"])

    def test_daily_streak_broken(self):
        self.add(target=7)
        self.check("Read", date(2026, 12, 20), date(2026, 12, 21))
        self.assertEqual(self.stats()["daily_streak_current"], 0)

    def test_weekly_streak_target_aware(self):
        # Target 3/week. Weeks of Dec 7, 14, 21 (Mon) each get 3 check-ins.
        self.add(target=3, created=date(2026, 12, 1))
        days = [date(2026, 12, d) for d in (7, 9, 11, 14, 16, 18, 21, 23, 25)]
        self.check("Read", *days)
        s = self.stats()
        self.assertEqual(s["weekly_streak_current"], 3)
        self.assertEqual(s["weekly_streak_longest"], 3)
        self.assertEqual(s["this_week"], 3)

    def test_weekly_streak_unfinished_week_does_not_break(self):
        self.add(target=3, created=date(2026, 12, 1))
        days = [date(2026, 12, d) for d in (14, 16, 18, 21)]  # this week: 1/3
        self.check("Read", *days)
        self.assertEqual(self.stats()["weekly_streak_current"], 1)

    def test_completion_rates(self):
        self.add(target=7)
        self.check("Read", *[TODAY - timedelta(days=i) for i in range(7)])
        s = self.stats()
        self.assertEqual(s["last_7_days"], {"checkins": 7,
                                            "completion_percent": 100.0})
        self.assertEqual(s["last_30_days"]["checkins"], 7)
        self.assertEqual(s["last_30_days"]["completion_percent"], 23.3)

    def test_completion_capped_at_100(self):
        self.add(target=1)
        self.check("Read", *[TODAY - timedelta(days=i) for i in range(7)])
        self.assertEqual(self.stats()["last_7_days"]["completion_percent"], 100.0)

    def test_missed_days_last_7(self):
        self.add(target=7)
        self.check("Read", TODAY, TODAY - timedelta(days=2))
        missed = self.stats()["missed_last_7_days"]
        self.assertEqual(len(missed), 5)
        self.assertIn((TODAY - timedelta(days=1)).isoformat(), missed)
        self.assertNotIn(TODAY.isoformat(), missed)

    def test_archive_blocks_checkin_and_hides_from_report(self):
        self.add()
        ht.set_archived(self.conn, "Read", True)
        with self.assertRaises(ht.HabitError):
            self.check("Read", TODAY)
        self.assertEqual(ht.all_stats(self.conn, TODAY), [])
        self.assertEqual(len(ht.all_stats(self.conn, TODAY, True)), 1)
        ht.set_archived(self.conn, "Read", False)
        self.check("Read", TODAY)
        self.assertEqual(self.stats()["total_checkins"], 1)

    def test_uncheck(self):
        self.add()
        self.check("Read", TODAY)
        ht.uncheck(self.conn, "Read", TODAY)
        self.assertEqual(self.stats()["total_checkins"], 0)
        with self.assertRaises(ht.HabitError):
            ht.uncheck(self.conn, "Read", TODAY)

    def test_csv_export_import_roundtrip(self):
        self.add(target=3)
        self.check("Read", date(2026, 12, 21), date(2026, 12, 23))
        out = Path(self.tmp.name) / "out.csv"
        self.assertEqual(ht.export_csv(self.conn, out), 2)
        other = ht.connect(Path(self.tmp.name) / "other.db")
        imported, skipped = ht.import_csv(other, out, today=TODAY)
        self.assertEqual((imported, skipped), (2, 0))
        imported, skipped = ht.import_csv(other, out, today=TODAY)
        self.assertEqual((imported, skipped), (0, 2))  # duplicates skipped
        other.close()

    def test_import_all_or_nothing_with_line_number(self):
        bad = Path(self.tmp.name) / "bad.csv"
        bad.write_text("habit,target_per_week,date,note\n"
                       "Read,3,2026-12-21,\n"
                       "Read,3,not-a-date,\n", encoding="utf-8")
        with self.assertRaises(ht.HabitError) as ctx:
            ht.import_csv(self.conn, bad, today=TODAY)
        self.assertIn("line 3", str(ctx.exception))
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) c FROM habits").fetchone()["c"], 0)

    def test_import_conflicting_target_refused(self):
        self.add(target=3)
        f = Path(self.tmp.name) / "x.csv"
        f.write_text("habit,target_per_week,date\nRead,5,2026-12-21\n",
                     encoding="utf-8")
        with self.assertRaises(ht.HabitError):
            ht.import_csv(self.conn, f, today=TODAY)

    def test_export_refuses_overwrite(self):
        self.add()
        out = Path(self.tmp.name) / "out.csv"
        ht.export_csv(self.conn, out)
        with self.assertRaises(ht.HabitError):
            ht.export_csv(self.conn, out)
        j = Path(self.tmp.name) / "out.json"
        ht.export_json(self.conn, j, TODAY)
        with self.assertRaises(ht.HabitError):
            ht.export_json(self.conn, j, TODAY)

    def test_json_export_content(self):
        self.add(target=3)
        self.check("Read", TODAY)
        j = Path(self.tmp.name) / "out.json"
        self.assertEqual(ht.export_json(self.conn, j, TODAY), 1)
        payload = json.loads(j.read_text(encoding="utf-8"))
        self.assertEqual(payload["habits"][0]["name"], "Read")
        self.assertEqual(payload["habits"][0]["checkins"], ["2026-12-27"])

    def test_html_report_escapes_and_refuses_overwrite(self):
        ht.add_habit(self.conn, "<script>alert(1)</script>", 3,
                     date(2026, 12, 1))
        out = Path(self.tmp.name) / "report.html"
        self.assertEqual(ht.html_report(self.conn, out, TODAY), 1)
        text = out.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", text)
        self.assertIn("&lt;script&gt;", text)
        with self.assertRaises(ht.HabitError):
            ht.html_report(self.conn, out, TODAY)

    def test_cli_end_to_end(self):
        db = str(Path(self.tmp.name) / "cli.db")
        self.assertEqual(ht.main(["--db", db, "add-habit", "Walk",
                                  "--target", "5",
                                  "--created", "2026-12-01"]), 0)
        self.assertEqual(ht.main(["--db", db, "checkin", "Walk",
                                  "--date", "2026-12-26"]), 0)
        self.assertEqual(ht.main(["--db", db, "report",
                                  "--today", "2026-12-27"]), 0)
        self.assertEqual(ht.main(["--db", db, "checkin", "Walk",
                                  "--date", "2026-12-26"]), 1)  # duplicate


if __name__ == "__main__":
    unittest.main()
