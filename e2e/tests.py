"""End-to-end tests in a real browser (Playwright + headless Chromium) against Django's live test server.

They check what the Django test client can't: JavaScript (the reminder pop-ups), CSS layout on a phone,
and the A/B page the way the course bot will use it (a real browser, a new visitor each time).

Run them with:  E2E=1 python manage.py test --tag=e2e
Needs:          pip install -r requirements-dev.txt && python -m playwright install chromium
Without E2E=1 and without Playwright installed they are skipped (with a message), so `manage.py test`
still works on a laptop without a browser. CI sets E2E=1, so there a missing browser fails the job.
"""

import os
from datetime import time, timedelta
from decimal import Decimal
from unittest import SkipTest

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from django.utils import timezone

from abtest.models import Click, Impression
from meds.models import DoseLog, Medication, ReminderSettings

# Playwright's sync API runs an event loop in this thread; Django refuses database calls from a thread with a
# running loop unless this is set. Only the test process is affected.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

PASSWORD = "e2e-pass-4821"
PHONE = {"width": 375, "height": 740}
DESKTOP = {"width": 1280, "height": 900}


@tag("e2e")
class BrowserTestCase(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            if os.environ.get("E2E") == "1":
                raise
            raise SkipTest("Playwright is not installed; set E2E=1 and install it to run browser tests.") from None
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def new_page(self, viewport=DESKTOP):
        """A fresh browser context = a brand-new visitor with no cookies."""
        context = self.browser.new_context(viewport=viewport)
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(10_000)
        return page

    def url(self, path):
        return f"{self.live_server_url}{path}"

    def log_in(self, page, username):
        page.goto(self.url("/login/"))
        page.fill("input[name=username]", username)
        page.fill("input[name=password]", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(lambda url: "/login/" not in url)  # wait until the login has redirected


class ABTestPageTests(BrowserTestCase):
    """The A/B page as the course bot sees it: each new browser context is a new visitor."""

    def visit(self):
        page = self.new_page()
        response = page.goto(self.url(f"/{settings.ABTEST_HASH}/"))
        self.assertEqual(response.status, 200)
        return page

    def button_text(self, page):
        self.assertEqual(page.locator("button#abtest").count(), 1)
        return page.locator("button#abtest").inner_text().strip()

    def test_one_impression_and_at_most_one_click_per_visitor(self):
        page = self.visit()
        variant = self.button_text(page)
        self.assertIn(variant, ["kudos", "thanks"])
        for member in settings.TEAM_MEMBERS:
            self.assertIn(member, page.content())

        page.reload()
        self.assertEqual(self.button_text(page), variant)  # same visitor keeps the same variant
        self.assertEqual(Impression.objects.count(), 1)  # reload is not a new impression

        page.click("button#abtest")  # POST, then redirect back to the page
        page.wait_for_load_state()
        self.assertEqual(self.button_text(page), variant)
        page.click("button#abtest")
        page.wait_for_load_state()
        self.assertEqual(Impression.objects.count(), 1)  # the redirect after a click is not an impression
        self.assertEqual(list(Click.objects.values_list("variant", flat=True)), [variant])  # one click, not two

        stats = self.new_page().goto(self.url(f"/{settings.ABTEST_HASH}/stats")).json()
        self.assertEqual(stats["preferred"], variant)
        self.assertEqual(stats[variant], {"impressions": 1, "clicks": 1, "rate": 1.0})

    def test_new_visitors_get_both_variants(self):
        # 20 new visitors all getting the same variant at 50/50 has a chance of about 1 in 500,000.
        seen = {self.button_text(self.visit()) for _ in range(20)}
        self.assertEqual(seen, {"kudos", "thanks"})
        self.assertEqual(Impression.objects.count(), 20)

    def test_stats_follow_the_variant_people_click_more(self):
        clicked = {"kudos": 0, "thanks": 0}
        for _ in range(12):
            page = self.visit()
            variant = self.button_text(page)
            if variant == "thanks":  # like the bot: always click one variant, never the other
                page.click("button#abtest")
                page.wait_for_load_state()
                clicked[variant] += 1
        if not clicked["thanks"]:
            self.skipTest("no visitor got 'thanks' in 12 tries (about 1 in 4,000); nothing to compare")
        stats = self.new_page().goto(self.url(f"/{settings.ABTEST_HASH}/stats")).json()
        self.assertEqual(stats["preferred"], "thanks")
        self.assertEqual(stats["thanks"]["clicks"], clicked["thanks"])
        self.assertEqual(stats["kudos"]["clicks"], 0)


class MemberBrowserTestCase(BrowserTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("member@example.com", password=PASSWORD)
        self.today = timezone.localdate()

    def make_med(self, name, times, **extra):
        fields = {"dose_amount": Decimal("500"), "dose_unit": "mg", "times_per_day": len(times),
                  "start_date": self.today - timedelta(days=3), **extra}
        med = Medication.objects.create(user=self.user, name=name, **fields)
        med.set_dose_times(times)
        return med


class TodayPageTests(MemberBrowserTestCase):
    def test_mark_a_dose_taken_then_missed(self):
        med = self.make_med("metformin", [time(8, 0)])
        page = self.new_page()
        self.log_in(page, "member@example.com")
        page.goto(self.url("/today/"))
        page.get_by_role("button", name="Taken").click()
        page.get_by_text("Marked metformin (8:00 AM) as taken.").wait_for()
        self.assertEqual(page.get_by_role("button", name="Taken").get_attribute("aria-pressed"), "true")
        page.get_by_role("button", name="Missed").click()
        page.get_by_text("Marked metformin (8:00 AM) as missed.").wait_for()
        self.assertEqual(DoseLog.objects.get(medication=med, date=self.today).status, "missed")

    def test_buttons_below_the_text_on_a_phone_and_on_the_right_on_a_laptop(self):
        # A short row and a long row. Before #48, a short row put its buttons on the right on a wide phone.
        self.make_med("zinc", [time(9, 0)], dose_amount=Decimal("1"))
        self.make_med("metformin", [time(8, 0)], meal_timing="with")
        cases = [(PHONE, True), ({"width": 430, "height": 900}, True), (DESKTOP, False)]
        for viewport, below in cases:
            with self.subTest(width=viewport["width"]):
                page = self.new_page(viewport)
                self.log_in(page, "member@example.com")
                page.goto(self.url("/today/"))
                rows = page.locator("li.list-group-item")
                self.assertEqual(rows.count(), 2)
                for i in range(2):
                    text = rows.nth(i).locator(":scope > div").bounding_box()  # time, name, dose
                    buttons = rows.nth(i).locator("form.dose-actions").bounding_box()
                    if below:
                        self.assertGreaterEqual(buttons["y"], text["y"] + text["height"])
                    else:
                        self.assertLess(buttons["y"], text["y"] + text["height"])
                        self.assertGreaterEqual(buttons["x"], text["x"] + text["width"])
                # Nothing wider than the screen (no sideways scrolling on a phone).
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), viewport["width"])


class ReminderPopupTests(MemberBrowserTestCase):
    def setUp(self):
        super().setUp()
        # A dose due this very minute, so its reminder is due now (no clock mocking across the live server).
        if timezone.localtime().time() >= time(23, 57):
            self.skipTest("too close to midnight: the dose would be checked on the next day")
        self.now_time = timezone.localtime().replace(second=0, microsecond=0).time()
        self.med = self.make_med("fluticasone", [self.now_time], dose_amount=Decimal("2"), dose_unit="puff")

    def popups(self, page):
        """One line per due dose in the reminder card."""
        return page.locator("#reminders li[data-key]")

    def test_reminder_pops_up_with_name_and_dose_and_dismiss_is_remembered(self):
        ReminderSettings.objects.create(user=self.user, enabled=True)
        page = self.new_page(PHONE)
        self.log_in(page, "member@example.com")
        popup = self.popups(page)
        popup.first.wait_for()
        self.assertEqual(popup.count(), 1)
        self.assertIn("fluticasone · 2 puff(s)", popup.first.inner_text())
        self.assertTrue(page.locator("#reminders").is_visible())
        popup.first.get_by_role("button", name="Dismiss reminder for fluticasone").click()
        self.assertEqual(popup.count(), 0)
        self.assertFalse(page.locator("#reminders").is_visible())  # empty card is hidden
        page.goto(self.url("/history/"))  # another page: still dismissed
        page.wait_for_load_state("networkidle")
        self.assertEqual(self.popups(page).count(), 0)

    def test_recording_the_dose_removes_the_reminder(self):
        ReminderSettings.objects.create(user=self.user, enabled=True)
        page = self.new_page()
        self.log_in(page, "member@example.com")
        self.popups(page).first.wait_for()
        page.locator("#reminders").get_by_role("link", name="Open Today to record it").click()
        page.get_by_role("button", name="Taken").click()
        page.get_by_text("as taken.").wait_for()
        page.wait_for_load_state("networkidle")
        self.assertEqual(self.popups(page).count(), 0)
        self.assertFalse(page.locator("#reminders").is_visible())

    def test_card_never_covers_the_last_dose_buttons_on_a_phone(self):
        ReminderSettings.objects.create(user=self.user, enabled=True)
        for minutes_ago in (10, 20, 30):  # more doses due now, so the card is tall
            dose_at = timezone.localtime() - timedelta(minutes=minutes_ago)
            if dose_at.date() == self.today:
                self.make_med(f"med-{minutes_ago}", [dose_at.time().replace(second=0, microsecond=0)])
        page = self.new_page(PHONE)
        self.log_in(page, "member@example.com")
        page.goto(self.url("/today/"))
        self.popups(page).first.wait_for()
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        card = page.locator("#reminders").bounding_box()
        last_buttons = page.locator("form.dose-actions").last.bounding_box()
        self.assertLessEqual(last_buttons["y"] + last_buttons["height"], card["y"])

    def test_no_pop_up_when_reminders_are_off(self):
        page = self.new_page()
        self.log_in(page, "member@example.com")
        page.wait_for_load_state("networkidle")
        self.assertEqual(self.popups(page).count(), 0)

    def test_turn_on_in_settings_then_pop_up_appears(self):
        page = self.new_page()
        self.log_in(page, "member@example.com")
        page.goto(self.url("/reminders/"))
        page.get_by_label("Show reminders while MedTrack is open").check()
        page.get_by_role("button", name="Save").click()
        page.get_by_text("Saved. Reminders are on.").wait_for()
        self.popups(page).first.wait_for()
        self.assertIn("fluticasone", self.popups(page).first.inner_text())
