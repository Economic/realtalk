"""Offline checks for the official calendar formats and daily release decision."""

from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SPEC = importlib.util.spec_from_file_location("release_calendar", SCRIPTS / "release-calendar.py")
calendar = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(calendar)
NOW = datetime(2026, 10, 28, 14, 17, tzinfo=timezone.utc)


class ReleaseCalendarTests(unittest.TestCase):
    def setUp(self):
        self.bls = (FIXTURES / "bls.ics").read_text()
        self.bea = (FIXTURES / "bea.json").read_text()
        self.schedule, _ = calendar.build_schedule(self.bls, self.bea, NOW)

    def test_bls_download_uses_contact_email_and_decodes_calendar(self):
        with patch.dict(os.environ, {"BLS_DOWNLOAD_EMAIL": "contact@example.org"}), patch.object(calendar, "urlopen") as fetch:
            fetch.return_value.__enter__.return_value.read.return_value = b"\xef\xbb\xbfBEGIN:VCALENDAR"
            self.assertEqual(calendar.download(calendar.BLS_URL), "BEGIN:VCALENDAR")
            request = fetch.call_args.args[0]
            self.assertIn("contact@example.org", request.get_header("User-agent"))
            self.assertEqual(request.full_url, calendar.BLS_URL)

    def test_missing_bls_contact_fails_before_network_request(self):
        for email in ("", "   "):
            with self.subTest(email=email), patch.dict(os.environ, {"BLS_DOWNLOAD_EMAIL": email}), patch.object(calendar, "urlopen") as fetch:
                with self.assertRaisesRegex(ValueError, "BLS_DOWNLOAD_EMAIL"):
                    calendar.download(calendar.BLS_URL)
                fetch.assert_not_called()

    def test_bea_download_does_not_send_bls_contact(self):
        with patch.dict(os.environ, {"BLS_DOWNLOAD_EMAIL": "contact@example.org"}), patch.object(calendar, "urlopen") as fetch:
            fetch.return_value.__enter__.return_value.read.return_value = b"{}"
            self.assertEqual(calendar.download(calendar.BEA_URL), "{}")
            self.assertNotIn("contact@example.org", str(fetch.call_args.args[0].header_items()))

    def test_download_failure_names_the_failed_source(self):
        with patch.dict(os.environ, {"BLS_DOWNLOAD_EMAIL": "contact@example.org"}), patch.object(calendar, "urlopen", side_effect=OSError("HTTP Error 403")):
            with self.assertRaises(OSError) as failure:
                calendar.download(calendar.BLS_URL)
            self.assertIn(calendar.BLS_URL, str(failure.exception))
            self.assertIn("403", str(failure.exception))

    def test_official_formats_filter_past_unrelated_cancelled_and_duplicate_events(self):
        events = self.schedule["events"]
        self.assertEqual(len(events), 6)
        self.assertEqual({event["release"] for event in events}, set(calendar.RELEASES))
        cpi = [event["at"] for event in events if event["source"] == "bls"]
        self.assertEqual(cpi, ["2026-11-10T13:30:00+00:00", "2026-12-10T13:30:00+00:00"])
        self.assertFalse(calendar.due(self.schedule, NOW))

    def test_due_after_release_time_and_only_on_release_date(self):
        self.assertFalse(calendar.due(self.schedule, datetime(2026, 10, 29, 12, 29, tzinfo=timezone.utc)))
        self.assertTrue(calendar.due(self.schedule, datetime(2026, 10, 29, 12, 30, tzinfo=timezone.utc)))
        self.assertFalse(calendar.due(self.schedule, datetime(2026, 10, 30, 14, 17, tzinfo=timezone.utc)))

    def test_eastern_date_is_used_at_utc_midnight(self):
        # Oct 30 00:17 UTC is still Oct 29 in Eastern time.
        self.assertTrue(calendar.due(self.schedule, datetime(2026, 10, 30, 0, 17, tzinfo=timezone.utc)))

    def test_bls_eastern_timezone_observes_summer_and_winter_offsets(self):
        text = self.bls.replace("20261110T083000", "20260710T083000")
        events = calendar.bls_events(text)
        stamps = {stamp.isoformat() for _, _, stamp in events}
        self.assertIn("2026-07-10T12:30:00+00:00", stamps)
        self.assertIn("2026-12-10T13:30:00+00:00", stamps)

    def test_bls_utc_timestamp_and_iana_timezone_are_supported(self):
        utc = self.bls.replace("DTSTART;TZID=US-Eastern:20261110T083000", "DTSTART:20261110T133000Z")
        self.assertEqual(calendar.build_schedule(utc, self.bea, NOW)[0], self.schedule)
        iana = self.bls.replace("TZID=US-Eastern", "TZID=America/New_York")
        self.assertEqual(calendar.build_schedule(iana, self.bea, NOW)[0], self.schedule)

    def test_missing_required_bea_release_fails_refresh(self):
        feed = json.loads(self.bea)
        del feed["Gross Domestic Product"]
        with self.assertRaises(KeyError):
            calendar.build_schedule(self.bls, json.dumps(feed), NOW)

    def test_empty_or_exhausted_source_fails_validation(self):
        with self.assertRaisesRegex(ValueError, "no upcoming Consumer Price Index"):
            calendar.build_schedule(self.bls.replace("Consumer Price Index", "Other release").replace("Consumer Price In\n dex", "Other release"), self.bea, NOW)
        with self.assertRaisesRegex(ValueError, "no upcoming"):
            calendar.due(self.schedule, datetime(2027, 1, 1, tzinfo=timezone.utc))

    def test_invalid_and_timezone_free_timestamps_fail(self):
        for timestamp in ("invalid", "2026-10-29T08:30:00"):
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                calendar.parse_timestamp(timestamp)

    def test_incomplete_bls_calendar_fails(self):
        with self.assertRaisesRegex(ValueError, "complete iCalendar"):
            calendar.build_schedule(self.bls.replace("END:VCALENDAR", ""), self.bea, NOW)

    def test_failed_download_or_invalid_feed_preserves_saved_file(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "schedule.json"
            output.write_text("previous schedule\n")
            fallback = Path(directory) / "fallback.json"
            fallback.write_text('{"releases": {}}')
            for responses in ([OSError("BLS offline")], [self.bls, OSError("BEA offline")], [self.bls, "{}"]):
                with self.subTest(responses=type(responses[-1]).__name__), patch.object(calendar, "download", side_effect=responses):
                    with self.assertRaises((OSError, KeyError)):
                        calendar.refresh(output, NOW, fallback)
                    self.assertEqual(output.read_text(), "previous schedule\n")

    def test_successful_refresh_writes_the_validated_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "schedule.json"
            fallback = Path(directory) / "fallback.json"
            fallback.write_text('{"releases": {}}')
            with patch.object(calendar, "download", side_effect=[self.bls, self.bea]):
                calendar.refresh(output, NOW, fallback)
            self.assertEqual(json.loads(output.read_text()), self.schedule)

    def test_due_cli_reports_missing_saved_schedule(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "release-calendar.py"), "due", "/nonexistent/realtalk-calendar.json"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("Calendar error", result.stderr)

    def year_end_feeds(self):
        # CPI ends on Dec 10 while BEA continues into the following year.
        bea = json.dumps({
            release: {"release_dates": ["2026-12-23T13:30:00Z", "2027-01-28T13:30:00Z"]}
            for release, source in calendar.RELEASES.items() if source == "bea"
        })
        return self.bls, bea

    def test_december_11_exhaustion_explains_last_date_and_repair(self):
        bls, bea = self.year_end_feeds()
        now = datetime(2026, 12, 11, 15, 23, tzinfo=timezone.utc)
        with self.assertRaises(ValueError) as caught:
            calendar.build_schedule(bls, bea, now)
        message = str(caught.exception)
        for detail in ("Consumer Price Index", "December 10, 2026", "2027",
                       calendar.SCHEDULE_PAGES["Consumer Price Index"], calendar.FALLBACK_NAME):
            self.assertIn(detail, message)
        old, _ = calendar.build_schedule(bls, bea, now.replace(day=7))
        with self.assertRaisesRegex(ValueError, "December 10, 2026"):
            calendar.due(old, now)

    def test_fallback_repairs_year_end_and_keeps_release_day_only(self):
        bls, bea = self.year_end_feeds()
        now = datetime(2026, 12, 11, 15, 23, tzinfo=timezone.utc)
        fallback = json.dumps({"releases": {
            "Consumer Price Index": {"dates": ["2027-01-13 08:30", "2027-02-11 08:30"]},
        }})
        schedule, notices = calendar.build_schedule(bls, bea, now, fallback)
        cpi = [event for event in schedule["events"] if event["source"] == "bls"]
        self.assertEqual(len(cpi), 2)
        self.assertIn("Using 2 Consumer Price Index dates for 2027", notices[0])
        self.assertFalse(calendar.due(schedule, now))
        self.assertTrue(calendar.due(schedule, now.replace(day=23)))
        self.assertFalse(calendar.due(schedule, datetime(2027, 1, 13, 13, 29, tzinfo=timezone.utc)))
        self.assertTrue(calendar.due(schedule, datetime(2027, 1, 13, 13, 30, tzinfo=timezone.utc)))
        self.assertFalse(calendar.due(schedule, datetime(2027, 1, 14, 15, 23, tzinfo=timezone.utc)))

    def test_feed_overrides_entire_fallback_year_per_release_in_eastern_time(self):
        feed = [
            ("bls", "Consumer Price Index", calendar.parse_timestamp("2027-01-15T13:30:00Z")),
            # Jan 1 UTC is still the previous Eastern calendar year.
            ("bea", "Gross Domestic Product", calendar.parse_timestamp("2027-01-01T00:30:00Z")),
        ]
        fallback = calendar.fallback_events(json.dumps({"releases": {
            "Consumer Price Index": {"dates": ["2027-01-13 08:30", "2027-02-11 08:30", "2028-01-12 08:30"]},
            "Gross Domestic Product": {"dates": ["2027-01-28 08:30"]},
        }}))
        merged, notices = calendar.merge_fallback(feed, fallback)
        self.assertEqual(merged, feed + fallback[2:])
        self.assertTrue(any("now lists 2027 Consumer Price Index" in notice for notice in notices))

    def test_fallback_local_times_observe_daylight_saving(self):
        events = calendar.fallback_events(json.dumps({"releases": {
            "Consumer Price Index": {"dates": ["2027-03-10 08:30", "2027-04-13 08:30"]},
        }}))
        self.assertEqual([stamp.isoformat() for _, _, stamp in events],
                         ["2027-03-10T13:30:00+00:00", "2027-04-13T12:30:00+00:00"])

    def test_missing_or_invalid_fallback_preserves_saved_calendar(self):
        invalid = ["[]", '{"releases": []}', '{"releases": {"Other": {"dates": []}}}',
                   '{"releases": {"Consumer Price Index": []}}',
                   '{"releases": {"Consumer Price Index": {"dates": ["2027-02-30 08:30"]}}}',
                   '{"releases": {"Consumer Price Index": {"dates": [null]}}}']
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "schedule.json"
            output.write_text("previous schedule\n")
            fallback = Path(directory) / "fallback.json"
            for text in [None] + invalid:
                with self.subTest(text=text):
                    if text is not None:
                        fallback.write_text(text)
                    with patch.object(calendar, "download", side_effect=[self.bls, self.bea]):
                        with self.assertRaises((OSError, ValueError)):
                            calendar.refresh(output, NOW, fallback)
                    self.assertEqual(output.read_text(), "previous schedule\n")

    def test_warnings_start_inside_45_days_and_name_the_source(self):
        stamp = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
        events = [(release, stamp) for release in calendar.RELEASES]
        outside = stamp - timedelta(days=calendar.WARNING_DAYS)
        self.assertEqual(calendar.runway_warnings(events, outside), [])
        warnings = calendar.runway_warnings(events, outside + timedelta(days=1))
        self.assertEqual(len(warnings), 3)
        self.assertIn("no 2027 dates", warnings[0])
        self.assertIn("https://www.bea.gov/news/schedule", warnings[-1])
        midyear = calendar.runway_warnings(
            [("Consumer Price Index", stamp.replace(month=6))], stamp.replace(month=6, day=1))
        self.assertIn("June 10, 2026.", midyear[0])
        self.assertNotIn("2027", midyear[0])

    def test_refresh_reports_fallback_use_and_short_coverage(self):
        bls, bea = self.year_end_feeds()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "schedule.json"
            fallback = Path(directory) / "fallback.json"
            fallback.write_text(json.dumps({"releases": {
                "Consumer Price Index": {"dates": ["2027-01-13 08:30"]},
            }}))
            with patch.object(calendar, "download", side_effect=[bls, bea]):
                messages = calendar.refresh(output, datetime(2026, 12, 11, tzinfo=timezone.utc), fallback)
            self.assertTrue(output.exists())
            self.assertTrue(any(level == "notice" and "Using 1" in text for level, text in messages))
            self.assertTrue(any(level == "warning" and "Consumer Price Index" in text for level, text in messages))

    def test_committed_fallback_dates_are_valid_sorted_and_sourced(self):
        data = json.loads(calendar.FALLBACK.read_text())
        calendar.fallback_events(json.dumps(data))
        for release, entry in data["releases"].items():
            self.assertEqual(entry["dates"], sorted(set(entry["dates"])))
            self.assertEqual(entry["source"], calendar.SCHEDULE_PAGES[release])

    def test_due_cli_keeps_stdout_boolean_and_annotates_warnings(self):
        stamp = datetime.now(timezone.utc) + timedelta(days=3)
        schedule = {"refreshed_at": stamp.isoformat(), "events": [
            {"source": source, "release": release, "at": stamp.isoformat()}
            for release, source in calendar.RELEASES.items()
        ]}
        with tempfile.TemporaryDirectory() as directory:
            saved = Path(directory) / "schedule.json"
            summary = Path(directory) / "summary.md"
            saved.write_text(json.dumps(schedule))
            result = subprocess.run([sys.executable, str(SCRIPTS / "release-calendar.py"), "due", str(saved)],
                                    capture_output=True, text=True,
                                    env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "false\n")
            self.assertIn("::warning title=Release calendar::", result.stderr)
            self.assertIn("Release dates run out soon", summary.read_text())

    def test_failed_due_check_annotates_errors_on_github(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "release-calendar.py"), "due", "/nonexistent/realtalk-calendar.json"],
            capture_output=True, text=True, env={**os.environ, "GITHUB_ACTIONS": "true"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error title=Release calendar::", result.stderr)
        self.assertEqual(calendar.command_text("50%\nnext\r"), "50%25%0Anext%0D")


if __name__ == "__main__":
    unittest.main()
