# Sprint 4: Development

## Sprint goal

Remind users when a dose is due, and add end-to-end browser tests that run in CI, so the pages people actually see (and the A/B page the course bot uses) are tested in a real browser.

## What shipped

- **Medication reminders** ([issue #27](https://github.com/Calm-Light/CalmLight/issues/27), [PR #50](https://github.com/Calm-Light/CalmLight/pull/50)): a new *Reminders* page (button on Today) turns reminders on or off and sets, for each dose, when to be reminded: at the dose time or 5, 10, 15, 30 or 60 minutes before. While MedTrack is open, a card at the bottom of the page lists the doses that are due. It stays until the dose is recorded as taken or missed, or dismissed. Stopped medications never remind. The server decides what is due; the page asks every minute. Reminders work only while the app is open: no emails or phone notifications.
- **End-to-end browser tests** ([issue #49](https://github.com/Calm-Light/CalmLight/issues/49), [PR #51](https://github.com/Calm-Light/CalmLight/pull/51)): 10 Playwright tests drive headless Chromium against the app and a real Postgres. They cover the A/B page used the way the course bot uses it (new visitor each time, counting, `/stats`), Taken / Missed on Today, the phone layout, and the reminder card. They run as a separate **e2e** job on every pull request. Details are in [technical.md](../technical.md).

## What works on staging and production

Penelope tested on staging as the member account, on a laptop and a phone. With reminders off there was no card. She turned them on from the *Reminders: off* button on Today and saved; the doses whose time had passed and that were not recorded yet showed in the card. A dose set two minutes ahead appeared in the card by itself, without a refresh, within a minute of its time. Marking a dose Taken removed it from the card, and a dismissed reminder stayed gone after a refresh. Changing the 7:00 PM metformin to "15 minutes before" and saving kept that choice after a refresh. On the phone, the card does not cover any Taken / Missed button once you scroll down, and the buttons are in the same place on every row (the Sprint 3 fix). Everything from Sprint 3 still works: Today lists the 4 doses in time order, History filters by medication and by date range (including the stopped amoxicillin), adding "Metformin" shows the duplicate warning, and AI fill pre-fills the form.

After the production deploy on Dec 11 we logged in to production as the member account: Today showed *Reminders: on*, and the card listed the 8:00 and 9:00 AM doses whose time had passed and were not recorded yet. We did not record or dismiss doses on production, to leave the demo data as it is; those steps were tested on staging (above). The deploy did not change the A/B page or its counts.

## Working with our agents

The first browser test for the phone layout passed even on the old, broken layout from Sprint 3. The agent had used long medication names, which wrap anyway, so the test could not see the bug. We now break the code on purpose before trusting a test: we put back the old layout, counted an impression on every reload, removed the padding under the reminder card, and changed the card's text, and checked that the matching test failed each time. A test that has never failed has not proved anything.

## Backlog changes

- Not started: reset password ([issue #31](https://github.com/Calm-Light/CalmLight/issues/31)). It needs an email service to send reset links, and the grader accounts use example.com addresses that can't receive mail, so we kept it open in the backlog instead of shipping a half-working version.
- Still in the backlog: AI explainer ([#28](https://github.com/Calm-Light/CalmLight/issues/28)), weekly AI summary ([#29](https://github.com/Calm-Light/CalmLight/issues/29)), delete account ([#32](https://github.com/Calm-Light/CalmLight/issues/32)), export ([#33](https://github.com/Calm-Light/CalmLight/issues/33)), health profile ([#11](https://github.com/Calm-Light/CalmLight/issues/11)).
- A/B test: the course bot has been visiting our production A/B page since Dec 10. Our own test visits were only 4 (1 kudos, 3 thanks), so we kept the data, and we will not change production during the run window.
- Next: the final retrospective.
