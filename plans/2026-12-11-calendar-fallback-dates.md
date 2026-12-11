# Plan: Fallback release dates for the calendar's year-end gap

Date: 2026-12-11
Branch: `calendar-fallback-dates`

## Problem

The December 11 daily run (48812992374) failed because the saved calendar's last
CPI date was December 10. The December 7 refresh succeeded, but the BLS feed did
not yet cover 2027. BEA still has dates through December 2027. The prior accepted
exhaustion risk has materialized after a successful refresh, blocking all builds.
The maintainer requested adopting productivity_pay_gap PR #39's solution.

## Decisions so far

- Adapt that repository's fallback dates, feed precedence, warnings, and errors.
- Store official 2027 CPI dates in `.github/release-dates-fallback.json`, with
  the source webpage and Eastern local times. Support all three realtalk release
  types, including BEA, but add fallback dates only for CPI.
- Use fallback dates only when the feed lists no dates for that release and
  Eastern calendar year. Feed coverage supersedes the entire fallback year.
- Warn within 45 days of the final known date; report fallback use and supersession
  in annotations and summaries. Exhaustion remains an error, with repair steps.
- Keep the current release-day-only daily schedule, download behavior, workflow
  permissions, calendar writer, and publish gates. No next-day follow-up changes.
- Add regression tests for the December 11 failure and recovery, precedence,
  daylight saving, malformed fallback preservation, warnings, and CLI output.
- Open a PR and ask the maintainer when ready. After merge, Calendar refresh
  must save the augmented schedule. Do not merge or publish in this task.

## Accepted risks

- Hand-copied dates can be wrong or rescheduled before the feed covers the year.
  Check the official schedule; the feed takes over when it covers that year.
- A partially populated feed year suppresses all fallback dates for that release
  and year, matching the adopted rule. Do not invent a second merge policy.
- Fallback dates cover missing years, not network failures. Existing download
  failures preserve the saved schedule and remain visible.
- Warning annotations do not send email. Keep current notification rules.
- Other scheduling, API availability, and manual retry risks remain accepted.

## Implementation and verification

1. Commit this plan and run the design-only panel.
2. Adapt the code and CPI fallback file, document repair steps, run all offline
   automation tests and workflow linting, and verify official CPI dates.
3. Inspect commit reviews and run the checkpoint panel. Record findings and
   validation here, push the branch, open a PR, and await its required checks.
