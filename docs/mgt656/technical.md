# Technical challenge and testing strategy

MedTrack is a Django 5.2 + PostgreSQL app on Render (app) and Neon (database).
Staging: https://calm-light-staging.onrender.com · Production: https://calm-light-production.onrender.com

## Technical-challenge items

### 1. Delivery: CI, CD with a manual promote step, and a health check

- **What:** every pull request and every push to `main` runs three GitHub Actions jobs: **lint** (ruff, pinned version) and **test** (Django tests against a real Postgres 16 service, plus `manage.py check` and a check that no migration is missing) and **e2e** (browser tests, item 4). Merging to `main` deploys **staging** automatically. **Production** has auto-deploy turned off; we promote by clicking *Manual Deploy* on Render after the change has been checked on staging. Staging and production have separate Neon databases. Each deploy runs `build.sh`: install, `collectstatic`, `migrate`, `seed`.
- **Health check:** `GET /healthz` runs `SELECT 1` and returns `{"status": "ok"}` (200), or 503 if the database does not answer, so Render can tell a running process from a working app.
- **Files and PRs:** `.github/workflows/tests.yml`, `ruff.toml`, `build.sh`, `config/views.py` (`healthz`), `config/tests.py`. PR #3 (CI, healthz, Render), #19 (lint), #51 (e2e job).
- **See it working:** the *Checks* tab on any pull request shows **lint**, **test** and **e2e**; https://calm-light-production.onrender.com/healthz.
- **Merge blocked on failure:** the repo is public and `main` is protected: every change needs a pull request, 1 approving review, and green **lint**, **test** and **e2e** checks. Admins cannot bypass it and force pushes are blocked.

### 2. AI: structured LLM output that drives the app ("smart add")

- **What:** on *Add medication*, the user can paste the text from a prescription label. The server sends only that text to OpenRouter and asks for JSON that must match a schema (`response_format` = `json_schema`, `strict`): name, dose amount, unit, route, times per day, meal timing, each allowed to be `null`. The answer pre-fills the medication form. **Nothing is saved until the user checks the form and clicks Save.**
- **Not trusting the model:** `clean_label_fields` checks every value again in code (unit, route, frequency and meal timing must be one of our choices; dose must be a positive number) and drops anything else. Fields the model left empty or got wrong are listed to the user ("Please fill in: dose, unit"). Route and meal timing have a default in the form, so when the model leaves them empty they are listed as "Please check" instead. The prompt tells the model to return `null` rather than guess, and spells out how to read routes ("by mouth" = oral) and units for sprays, drops and insulin.
- **Failure handling:** missing key, network error, 30-second timeout, error response, empty reply or non-JSON reply all raise `AIUnavailable`; the user sees "AI fill isn't available right now" and the manual form still works. Failures are logged to stdout.
- **Privacy:** only the pasted label text is sent (no name, email or other medications), and the form reminds users not to paste personal details. Calls are made from the server; the browser never sees the key.
- **Files and PRs:** `meds/ai.py` (`parse_label`, `clean_label_fields`, `call_openrouter`, `LABEL_SCHEMA`), `meds/views.py` (`medication_fill`), `templates/meds/medication_form.html`. PR #17, #36 (prompt rules for route and units).
- **See it working:** log in as the member account → *Add medication* → paste `Metformin 500 mg tablet. Take 1 tablet by mouth twice daily with meals.` → *Fill in the form*.
- **How we chose the model:** with the course's OpenRouter key we tried `google/gemini-2.5-flash-lite`, `openai/gpt-4o-mini` and `deepseek/deepseek-v4-flash` on the same six real-style labels. Gemini and GPT-4o-mini filled the same fields; Gemini answered in under a second, DeepSeek sometimes took up to 10 seconds. Every call uses the course key's shared budget, which is why we also have item 3. The model is an environment variable (`OPENROUTER_MODEL`), so we can switch without a code change.

### 3. AI: per-user daily usage limit

- **What:** each AI call is stored as an `AIRequest` row (user, feature, succeeded, time). A user gets `AI_DAILY_LIMIT` calls per day (environment variable, default 20, counted from local midnight, America/New_York). The page shows how many are left and disables the button at zero; the server refuses extra calls even if the button is bypassed. Admins can see all AI requests in `/admin/`.
- **Why:** an AI key has a fixed budget; one user (or a script) should not be able to spend it for everyone.
- **Files and PRs:** `meds/models.py` (`AIRequest.used_today`), `meds/views.py`, `meds/migrations/0002_airequest.py`, `config/settings.py` (`AI_DAILY_LIMIT`). PR #17.
- **See it working:** the "N AI fills left today" line under the AI box goes down after each fill.

### 4. Quality: end-to-end browser tests (Playwright) in CI

- **What:** 10 tests drive a real headless Chromium against Django's live test server and a real Postgres. They cover what the Django test client can't see: JavaScript, CSS layout, and the A/B page used the way the course bot uses it.
  - **A/B page:** each test visitor is a new browser context (no cookies), like the bot. One impression per visitor (a reload or the redirect after a click doesn't add one), at most one click per visitor, a visitor's variant never changes, 20 new visitors get both variants, and `/stats` reports the variant that was clicked more as `preferred`.
  - **Today page:** marking a dose Taken, then Missed. On 375 px and 430 px phones the buttons are below the text and nothing is wider than the screen; on a laptop they are on the right. This is the bug from issue #47: the 430 px case fails on the old layout.
  - **Reminders (#27, PR #50):** the card shows the medication name and dose, *Dismiss* is remembered on the next page, recording the dose removes it, there is no card when reminders are off, turning them on in settings makes it appear, and on a phone the card never covers the last Taken / Missed buttons.
- **Checking the tests:** we broke the code on purpose (the card text, the old `flex-wrap` layout, an impression counted on every reload, no padding under the reminder card) and checked that the matching tests fail.
- **Files and PRs:** `e2e/tests.py`, `requirements-dev.txt`, `.github/workflows/tests.yml` (job **e2e**). PR #51 (issue #49).
- **See it working:** the **e2e** check on any pull request. Locally: `pip install -r requirements-dev.txt`, `python -m playwright install chromium`, then `E2E=1 python manage.py test --tag=e2e`.
- **Failure handling:** without `E2E=1` and without Playwright, the tests are skipped with a message, so `manage.py test` still works on a laptop with no browser. CI sets `E2E=1`, so a missing browser fails the job instead of being skipped.

## Testing strategy

| Level | What we test | Where |
|---|---|---|
| Unit | AI output cleaning (valid values kept, invalid values dropped, odd types, whole-number doses shown as plain digits), prompt and schema sent to OpenRouter, JSON parsing, A/B preferred-variant rule, medication rules (dose > 0, end date not before start date), current vs. past medications (stopped, or end date passed) | `meds/tests.py`, `abtest/tests.py` |
| View / integration (Django test client + real Postgres) | Every page and form: login required (except `/`, which shows the home page to logged-out visitors), a user only sees their own medications and gets a 404 when editing, stopping, restarting or deleting someone else's, changes only on POST, stop and restart keep the planned end date, validation errors shown, AI fill pre-fills but saves nothing, daily limit (including per user), signup and login with email (stored lower case, duplicate emails rejected in any capitalization, seeded accounts still log in), 404 and 500 pages, seed command is safe to run twice, A/B impressions and clicks counted once per visitor, `/stats` JSON, `/healthz` with the database up and down. Sprint 3: dose times (one per dose, no duplicates), Today page order and stopped medications left out, Taken / Missed (only your own doses, only a scheduled time, changing the answer, a page from an earlier day saves nothing), History filters and paging, duplicate warning (any capitalization, confirm only for the same name). Sprint 4: reminders (off by default; due at the chosen time and not a minute before; name and dose; gone once the dose is recorded; none for stopped, ended or not-yet-started medications or for other users; settings saved and kept after logging out; only the offered reminder times accepted; editing a medication keeps the reminder for times that didn't change) | `accounts/tests.py`, `meds/tests.py`, `abtest/tests.py`, `config/tests.py` |
| End-to-end (Playwright, headless Chromium, live server + Postgres) | The A/B page as the bot uses it, the Today page at phone and laptop widths, the reminder card (see item 4) | `e2e/tests.py` |
| Static | ruff lint; `manage.py check`; no missing migrations | CI |
| Manual | After each merge, the reviewer tries the new story on staging (desktop and phone); before a production deploy we repeat the main flows on staging, then check production | PR checklists |

Tests were added with each story, in the same pull request: PR #15 (add medication), #17 and #36 (smart add, daily limit), #34 (edit, stop, restart, delete), #35 (email signup, 404 and 500 pages), #37 (health check, demo data), #41 (dose times, Today page), #42 (taken / missed), #43 (history), #44 (duplicate warning), merged into main by #41 and #45; #50 (reminders); #51 (browser tests).

**What we mock:** every call to OpenRouter (`requests.post` or `call_openrouter`), so tests never use the network, never spend credits and give the same result every run. We mock a database failure only in the `/healthz` test. The database itself is not mocked: tests run against Postgres in CI, the same database we use in production.

**What we don't test automatically, and why:**
- The real model's answers: they change between runs and models, and the course rules say tests must not call the real LLM. We check a few real labels by hand when we change the prompt or model, and the code-side validation limits what a bad answer can do.
- Every page in a real browser: the browser tests cover the A/B page, the Today page and reminders, the parts that depend on JavaScript or layout. The other pages are plain server-rendered forms, covered by the view tests and checked by hand on staging (desktop and phone).
- A reminder at a real future time: the browser test uses a dose that is due now. When a reminder becomes due (and not a minute before) is tested on the server with a fixed clock.
- Render and Neon configuration: checked by `/healthz` and by trying the deployed app after each deploy.
