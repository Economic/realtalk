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

## Results

- Added the 12 official 2027 CPI dates, rechecked against the BLS CPI schedule
  webpage on December 11. Adapted fallback merging, 45-day warnings, notices,
  and actionable exhaustion errors from productivity_pay_gap PR #39.
- All 54 offline automation tests pass. New cases cover the December 11
  exhaustion and recovery, continued BEA builds, feed-year precedence, Eastern
  year boundaries and daylight saving, preservation on invalid fallback input,
  warnings, and CLI annotations without corrupting boolean stdout.
- Real branch Calendar refresh dry run 48815660523 passed. Its artifact contains
  38 events: 12 CPI dates through December 10, 2027 and 13 dates each for GDP and
  Personal Income and Outlays through December 22, 2027. The log confirms use
  of all 12 fallback dates. Save and notify jobs were skipped as intended.
- Design review 805 passed. Initial checkpoint 812 found a low-severity test
  maintenance issue: tests depended on the current committed fallback dates.
  Switched the regression to an independent fixture and allowed removal of all
  obsolete entries in the committed-file validation. Recorded the fix and closed
  the job. Final checkpoint 821 passed code, Claude code, design, and security
  reviewers with no findings. Implementation and fix commit reviews also passed.
- `git diff --check` passed. Workflow YAML and R/package/pipeline code are
  unchanged, so no workflow lint or live `tar_make()` was needed. The PR runs
  the normal package and pkgdown checks.
- PR: https://github.com/Economic/realtalk/pull/62. Await maintainer review and
  merge. Then run Calendar refresh on main to update the saved schedule.
  No saved calendar, package data, tag, or release was changed by this task.
