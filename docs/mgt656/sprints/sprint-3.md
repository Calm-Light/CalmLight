# Sprint 3: Development

## Sprint goal

Turn MedTrack into a daily dose checklist: users set the times they take each medication, see today's doses, mark each one as taken or missed, and look back at their history.

## What shipped

- **Today's schedule** ([issue #24](https://github.com/Calm-Light/CalmLight/issues/24), [PR #41](https://github.com/Calm-Light/CalmLight/pull/41)): each medication now has dose times (one per dose, no duplicates). A new *Today* page lists every dose for today in time order; medications without times get a "Set times" link.
- **Mark a dose as taken or missed** ([issue #25](https://github.com/Calm-Light/CalmLight/issues/25), [PR #42](https://github.com/Calm-Light/CalmLight/pull/42)): Taken / Missed buttons on each dose; the answer can be changed. One record per scheduled dose, and the record keeps the dose as it was that day.
- **History** ([issue #26](https://github.com/Calm-Light/CalmLight/issues/26), [PR #43](https://github.com/Calm-Light/CalmLight/pull/43)): a table of past doses, filtered by medication and date range, 50 per page. Stopped medications stay in the history.
- **Duplicate warning** ([issue #30](https://github.com/Calm-Light/CalmLight/issues/30), [PR #44](https://github.com/Calm-Light/CalmLight/pull/44)): adding a medication you already take shows the existing entry first; you can open it, add anyway, or cancel.
- **How #42–#44 reached main:** they were stacked on each other's branches. Changing their base to `main` failed with a GitHub CLI error, so they merged into the branch below instead; [PR #45](https://github.com/Calm-Light/CalmLight/pull/45) brought exactly that reviewed code into `main` (approved again by Jennifer).
- **Branch protection** is on for `main`: a pull request, 1 approval and green lint + test checks are required, with no bypass.

## What works on staging

At https://calm-light-staging.onrender.com, as the member account: set dose times when adding or editing a medication; the Today page with 4 demo doses; Taken / Missed and changing the answer; History with filters, including the stopped amoxicillin; the duplicate warning.
Everything from Sprint 2 still works. On staging and then on production, an agent ran these checks as the member account in Chrome, once at laptop size and once at phone size (a 390-pixel-wide phone screen emulated in Chrome, not a real phone): Today listed the 4 doses in time order (8:00 AM fluticasone and metformin, 9:00 AM lisinopril, 7:00 PM metformin); a dose marked Taken, then changed to Missed, kept its answer after a refresh; History filtered by medication and by date range, and showed amoxicillin with a "stopped" label; adding "Metformin" showed "Is this a duplicate?" and Cancel added nothing; AI fill pre-filled the form and saved nothing; and a test medication was added, edited, stopped, restarted and deleted. All checks passed in all four runs, and at phone size no page scrolled sideways.

## Working with our agents

Before opening the pull requests, we had a second agent review the code on its own. It found real problems that all tests had passed: a Today page left open past midnight would record the dose on the next day; changing the medication name after the duplicate warning let "Add it anyway" skip the check; and the seed command would crash a deploy if a tester had added a second "Metformin". We fixed each one and added a test for it. Lesson: passing tests only show what we thought to test; an independent review finds the cases nobody wrote down.

## Backlog changes for next sprint

- Moved to Sprint 4: reset password ([issue #31](https://github.com/Calm-Light/CalmLight/issues/31)). Also in Sprint 4: medication reminders ([issue #27](https://github.com/Calm-Light/CalmLight/issues/27)).
- Sprint 4 also: the A/B test run on production (delete our test visits first), and the final retrospective.
- Later: AI explainer ([issue #28](https://github.com/Calm-Light/CalmLight/issues/28)), weekly AI summary ([issue #29](https://github.com/Calm-Light/CalmLight/issues/29)), delete account ([issue #32](https://github.com/Calm-Light/CalmLight/issues/32)), export ([issue #33](https://github.com/Calm-Light/CalmLight/issues/33)), health profile ([issue #11](https://github.com/Calm-Light/CalmLight/issues/11)).
