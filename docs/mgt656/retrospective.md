# Retrospective

## What went well

- **We set up the delivery pipeline first.** Sprint 1 shipped a walking skeleton with CI, a health check and a staging deploy. From Sprint 2, production had its own Neon database and was updated only by a manual deploy after we had checked staging. Later we protected `main`: a merge needs a review and green **lint**, **test** and **e2e** checks.
- **User needs became small, testable stories.** Each feature started as a user story with acceptance criteria, and each story came with its tests in the same pull request. By Sprint 4 we had view tests for every feature and 10 browser tests in CI.
- **Checking every change on staging found real problems that the tests had missed:** signup errors that looked like ordinary password tips (Sprint 1), a dose of 500 shown as "5E+2" ([PR #17](https://github.com/Calm-Light/CalmLight/pull/17)), a 502 page when the AI answered slowly ([PR #38](https://github.com/Calm-Light/CalmLight/pull/38)), and Taken / Missed buttons in different places on a 430 px iPhone ([issue #47](https://github.com/Calm-Light/CalmLight/issues/47)).

## What we would do differently

- **Write dependencies and acceptance criteria before the sprint starts.** Reset password ([issue #31](https://github.com/Calm-Light/CalmLight/issues/31)) needs an email service, and the A/B run needed rules for production data. We should have settled both when planning, not near the end.
- **Avoid stacked pull requests.** In Sprint 3, PRs #42–#44 were built on each other's branches. When changing their base failed, they had to reach `main` through [PR #45](https://github.com/Calm-Light/CalmLight/pull/45). Small PRs based on `main` would have been simpler.
- **Test more screen widths, on real phones, earlier.** At 375–390 px every row on Today wrapped the same way, so the layout bug only showed on a wider iPhone.
- **Update the docs in the same PR as the code.** Several small fixes ("9 tests" instead of 10, "pop-up" instead of "card") came from docs falling behind the code.

## How our way of working with AI agents changed

- **Sprints 1–2:** the agent wrote most of the code, and we checked the result on staging. The "5E+2" bug taught us to test what the user sees, not only the stored values.
- **Sprint 3:** before opening PRs, a second agent reviewed the code on its own. It found three bugs that all tests had passed, for example a Today page left open past midnight that recorded the dose on the next day.
- **Sprint 4:** we stopped trusting a new test until we had seen it fail, so we broke the code on purpose for each one.
- **Docs, too:** an agent-drafted sprint report said we had marked a dose as taken on production, but nobody had. A reviewer caught it by checking production's data.

What we learned: an agent works best with clear, specific instructions, and its output needs the same critical review as a teammate's. The agent may draft code and docs, but a person confirms every claim about what we saw.
