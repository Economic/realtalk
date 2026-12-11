#!/usr/bin/env python3
"""Refresh the saved BLS/BEA calendar, or check whether a release is due today."""

# Fallback dates and warnings adapted from Economic/productivity_pay_gap PR #39.

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


EASTERN = ZoneInfo("America/New_York")
BLS_URL = "https://www.bls.gov/schedule/news_release/bls.ics"
BEA_URL = "https://apps.bea.gov/API/signup/release_dates.json"
RELEASES = {
    "Consumer Price Index": "bls",
    "Gross Domestic Product": "bea",
    "Personal Income and Outlays": "bea",
}

# Where a maintainer finds dates that an agency feed does not list yet.
SCHEDULE_PAGES = {
    "Consumer Price Index": "https://www.bls.gov/schedule/news_release/cpi.htm",
    "Gross Domestic Product": "https://www.bea.gov/news/schedule",
    "Personal Income and Outlays": "https://www.bea.gov/news/schedule",
}
FEEDS = {"bls": "BLS calendar feed", "bea": "BEA release-date feed"}
FALLBACK_NAME = ".github/release-dates-fallback.json"
FALLBACK = Path(__file__).resolve().parents[2] / FALLBACK_NAME
# Calendar refresh runs weekly, so this gives about six warnings before a gap.
WARNING_DAYS = 45


def download(url):
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}
    if url == BLS_URL:
        email = os.environ.get("BLS_DOWNLOAD_EMAIL", "").strip()
        if not email:
            raise ValueError("Set BLS_DOWNLOAD_EMAIL to a contact email for BLS calendar downloads.")
        # The browser User-Agent returns 403 on GitHub; a contact email succeeds.
        headers["User-Agent"] = f"realtalk calendar {email}"
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8-sig")
    except OSError as error:
        raise OSError(f"Could not download {url}: {error}") from error


def parse_timestamp(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError(f"Release timestamp has no timezone: {value}")
    return stamp.astimezone(timezone.utc)


def bls_events(text):
    """Read the event properties used by BLS, including folded ICS lines."""
    lines = []
    for line in text.splitlines():
        if line.startswith((" ", "\t")) and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    if not lines or lines[0] != "BEGIN:VCALENDAR" or lines[-1] != "END:VCALENDAR":
        raise ValueError("BLS did not return a complete iCalendar file.")

    events = []
    event = None
    for line in lines:
        if line == "BEGIN:VEVENT":
            event = {}
        elif line == "END:VEVENT":
            if event is None:
                raise ValueError("BLS calendar has an unmatched event ending.")
            if event.get("SUMMARY", (None, ""))[1] == "Consumer Price Index" and event.get(
                "STATUS", (None, "")
            )[1] != "CANCELLED":
                properties, value = event["DTSTART"]
                stamp = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
                if value.endswith("Z"):
                    stamp = stamp.replace(tzinfo=timezone.utc)
                else:
                    tzid = properties.get("TZID", "").strip('"')
                    # This is the name of BLS's embedded Eastern VTIMEZONE.
                    zone = "America/New_York" if tzid == "US-Eastern" else tzid
                    if not zone:
                        raise ValueError("BLS CPI release has no timezone.")
                    stamp = stamp.replace(tzinfo=ZoneInfo(zone))
                events.append(("bls", "Consumer Price Index", stamp.astimezone(timezone.utc)))
            event = None
        elif event is not None:
            key, separator, value = line.partition(":")
            if separator:
                name, *parameters = key.split(";")
                properties = dict(parameter.split("=", 1) for parameter in parameters)
                event[name] = (properties, value)
    if event is not None:
        raise ValueError("BLS calendar has an unfinished event.")
    return events


def bea_events(text):
    feed = json.loads(text)
    events = []
    for release in ("Gross Domestic Product", "Personal Income and Outlays"):
        for value in feed[release]["release_dates"]:
            events.append(("bea", release, parse_timestamp(value)))
    return events


def fallback_events(text):
    """Read hand-kept dates, written as Eastern local times."""
    data = json.loads(text)
    releases = data.get("releases") if isinstance(data, dict) else None
    if not isinstance(releases, dict):
        raise ValueError(f"{FALLBACK_NAME} needs a releases object.")
    events = []
    for release, entry in releases.items():
        if release not in RELEASES:
            raise ValueError(f"{FALLBACK_NAME} names an unrecognized release: {release}")
        dates = entry.get("dates") if isinstance(entry, dict) else None
        if not isinstance(dates, list):
            raise ValueError(f"{FALLBACK_NAME} needs a dates list for {release}.")
        for value in dates:
            try:
                local = datetime.strptime(value, "%Y-%m-%d %H:%M")
            except (TypeError, ValueError) as error:
                raise ValueError(
                    f"{FALLBACK_NAME} has a {release} date that is not YYYY-MM-DD HH:MM: {value!r}"
                ) from error
            stamp = local.replace(tzinfo=EASTERN).astimezone(timezone.utc)
            events.append((RELEASES[release], release, stamp))
    return events


def merge_fallback(feed, fallback):
    """Add fallback dates for each release and year that the agency feed does not cover."""
    def year(stamp):
        return stamp.astimezone(EASTERN).year

    covered = {(release, year(stamp)) for _, release, stamp in feed}
    merged = list(feed)
    used, ignored = {}, set()
    for event in fallback:
        key = (event[1], year(event[2]))
        if key in covered:
            ignored.add(key)
        else:
            merged.append(event)
            used[key] = used.get(key, 0) + 1
    notices = [
        f"Using {count} {release} dates for {year} from {FALLBACK_NAME}: "
        f"the {FEEDS[RELEASES[release]]} lists none for that year."
        for (release, year), count in sorted(used.items(), key=lambda item: (item[0][1], item[0][0]))
    ] + [
        f"The {FEEDS[RELEASES[release]]} now lists {year} {release} dates, so the {year} dates "
        f"for it in {FALLBACK_NAME} are ignored. You can remove them."
        for release, year in sorted(ignored, key=lambda key: (key[1], key[0]))
    ]
    return merged, notices


def describe_day(day):
    return f"{day:%B} {day.day}, {day.year}"


def missing_dates(release, last):
    """Explain a release with no dates after `last`, and how to add them."""
    agency = RELEASES[release].upper()
    if last is None:
        gap = f"{release} has no known dates."
    else:
        gap = f"{release} has no known dates after {describe_day(last)}"
        # Late in the year, the usual cause is that next year's dates are missing.
        gap += f" (no {last.year + 1} dates)." if last.month >= 10 else "."
    return (
        f"{gap} The {FEEDS[RELEASES[release]]} does not list later dates yet. If {agency} has "
        f"published them at {SCHEDULE_PAGES[release]}, add them to {FALLBACK_NAME}, merge the "
        "change into main, and run Calendar refresh."
    )


def last_dates(events):
    """The last known Eastern date of each release, or None."""
    return {
        release: max((stamp.astimezone(EASTERN).date() for name, stamp in events if name == release), default=None)
        for release in RELEASES
    }


def runway_warnings(events, now, days=WARNING_DAYS):
    """Warn about releases whose last known date is less than `days` away."""
    today = now.astimezone(EASTERN).date()
    return [
        "Release dates run out soon. " + missing_dates(release, last)
        for release, last in last_dates(events).items()
        if last is None or (last - today).days < days
    ]


def validate_schedule(schedule, now):
    parse_timestamp(schedule["refreshed_at"])
    events = []
    for event in schedule["events"]:
        if RELEASES.get(event["release"]) != event["source"]:
            raise ValueError("Saved calendar contains an unrecognized release.")
        events.append((event["release"], parse_timestamp(event["at"])))
    require_upcoming(events, now)
    return events


def require_upcoming(events, now):
    """Fail unless each release has a date today or later."""
    today = now.astimezone(EASTERN).date()
    for release, last in last_dates(events).items():
        if last is None or last < today:
            raise ValueError(
                f"Calendar has no upcoming {release} release. " + missing_dates(release, last)
            )


def build_schedule(bls_text, bea_text, now, fallback_text=None):
    """Return the validated schedule and notices about fallback dates."""
    events, notices = bls_events(bls_text) + bea_events(bea_text), []
    if fallback_text is not None:
        events, notices = merge_fallback(events, fallback_events(fallback_text))
    # Check before dropping past dates, so errors name the last known date.
    require_upcoming([(release, stamp) for _, release, stamp in events], now)
    today = now.astimezone(EASTERN).date()
    events = sorted(
        {
            (source, release, stamp)
            for source, release, stamp in events
            if stamp.astimezone(EASTERN).date() >= today
        },
        key=lambda event: (event[2], event[1]),
    )
    schedule = {
        "refreshed_at": now.astimezone(timezone.utc).isoformat(),
        "events": [
            {"source": source, "release": release, "at": stamp.isoformat()}
            for source, release, stamp in events
        ],
    }
    validate_schedule(schedule, now)
    return schedule, notices


def refresh(output, now, fallback=FALLBACK):
    """Save a validated schedule and return notices and warnings."""
    fallback_text = Path(fallback).read_text(encoding="utf-8")
    schedule, notices = build_schedule(download(BLS_URL), download(BEA_URL), now, fallback_text)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Keep an existing schedule intact if either feed or its validation fails.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as handle:
        temporary = Path(handle.name)
        json.dump(schedule, handle, indent=2)
        handle.write("\n")
    temporary.replace(output)
    warnings = runway_warnings(validate_schedule(schedule, now), now)
    return [("notice", text) for text in notices] + [("warning", text) for text in warnings]


def command_text(text):
    """Escape text for a GitHub workflow command."""
    return str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotate(messages):
    """Show messages as GitHub annotations and in the step summary."""
    if not messages:
        return
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    lines = ["### Release calendar messages", ""]
    for level, text in messages:
        # stderr keeps stdout clean for the due command's true or false.
        print(f"::{level} title=Release calendar::{command_text(text)}", file=sys.stderr)
        lines.append(f"- **{level.capitalize()}:** {text}")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n\n")


def due(schedule, now):
    events = validate_schedule(schedule, now)
    today = now.astimezone(EASTERN).date()
    return any(stamp.astimezone(EASTERN).date() == today and stamp <= now for _, stamp in events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    refresh_parser = commands.add_parser("refresh", help="Download and validate both agency calendars")
    refresh_parser.add_argument("--output", required=True)
    due_parser = commands.add_parser("due", help="Print true if a release is due today, otherwise false")
    due_parser.add_argument("schedule")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    try:
        if args.command == "refresh":
            annotate(refresh(args.output, now))
        else:
            schedule = json.loads(Path(args.schedule).read_text(encoding="utf-8"))
            print("true" if due(schedule, now) else "false")
            annotate([("warning", text) for text in runway_warnings(validate_schedule(schedule, now), now)])
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Calendar error: {error}", file=sys.stderr)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error title=Release calendar::{command_text(error)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
