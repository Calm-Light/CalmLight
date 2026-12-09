import re
import runpy
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from meds import ai
from meds.models import AIRequest, DoseLog, DoseTime, Medication, ReminderSettings
from meds.reminders import due_reminders

PASSWORD = "a-long-pass-987"
VALID = {
    "name": "metformin",
    "dose_amount": "500",
    "dose_unit": "mg",
    "route": "oral",
    "times_per_day": "2",
    "meal_timing": "with",
    "start_date": "2026-11-01",
    "end_date": "",
    "time_1": "08:00",
    "time_2": "20:00",
}


def make_user(username):
    return get_user_model().objects.create_user(username, password=PASSWORD)


class AddMedicationTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)

    def post(self, **changes):
        return self.client.post(reverse("medication_add"), {**VALID, **changes})

    def test_add_page_requires_login(self):
        self.client.logout()
        url = reverse("medication_add")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_add_page_loads_with_today_as_start_date(self):
        response = self.client.get(reverse("medication_add"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{timezone.localdate():%Y-%m-%d}"')

    def test_valid_medication_is_saved_for_the_logged_in_user(self):
        response = self.post()
        self.assertRedirects(response, reverse("home"))
        med = Medication.objects.get()
        self.assertEqual(med.user, self.user)
        self.assertEqual(med.dose_amount, Decimal("500"))
        self.assertEqual(med.times_per_day, 2)
        self.assertEqual(med.meal_timing, "with")
        self.assertIsNone(med.end_date)

    def test_success_message_and_med_appear_on_list(self):
        response = self.client.post(reverse("medication_add"), VALID, follow=True)
        self.assertContains(response, "Added metformin.")
        self.assertContains(response, "500 mg")
        self.assertContains(response, "Twice daily")

    def test_required_fields(self):
        for field in ["name", "dose_amount", "dose_unit", "times_per_day", "start_date"]:
            with self.subTest(field=field):
                response = self.post(**{field: ""})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "This field is required.")
                self.assertContains(response, "alert alert-danger")
        self.assertEqual(Medication.objects.count(), 0)

    def test_dose_must_be_positive(self):
        for amount in ["0", "-5"]:
            with self.subTest(amount=amount):
                response = self.post(dose_amount=amount)
                self.assertContains(response, "is-invalid")
                self.assertContains(response, "Dose must be more than 0.")
        self.assertEqual(Medication.objects.count(), 0)

    def test_end_date_cannot_be_before_start_date(self):
        response = self.post(start_date="2026-11-10", end_date="2026-11-09")
        self.assertContains(response, "End date cannot be earlier than the start date.")
        self.assertEqual(Medication.objects.count(), 0)

    def test_end_date_on_start_date_is_allowed(self):
        self.post(start_date="2026-11-10", end_date="2026-11-10")
        self.assertEqual(Medication.objects.get().end_date, date(2026, 11, 10))

    def test_invalid_choice_is_rejected(self):
        response = self.post(route="by-magic")
        self.assertContains(response, "Select a valid choice.")
        self.assertEqual(Medication.objects.count(), 0)

    def test_route_and_meal_timing_are_separate_fields(self):
        self.post(route="nasal", meal_timing="before")
        med = Medication.objects.get()
        self.assertEqual((med.route, med.meal_timing), ("nasal", "before"))

    def test_user_field_cannot_be_posted(self):
        other = make_user("bob@example.com")
        self.post(user=other.pk)
        self.assertEqual(Medication.objects.get().user, self.user)


class MedicationListTests(TestCase):
    def setUp(self):
        self.alice = make_user("alice@example.com")
        self.bob = make_user("bob@example.com")
        start = date(2026, 11, 1)
        Medication.objects.create(user=self.alice, name="metformin", dose_amount=Decimal("500"),
                                  dose_unit="mg", times_per_day=2, start_date=start)
        Medication.objects.create(user=self.bob, name="warfarin", dose_amount=Decimal("5"),
                                  dose_unit="mg", times_per_day=1, start_date=start)

    def test_list_shows_only_own_medications(self):
        self.client.login(username="alice@example.com", password=PASSWORD)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "metformin")
        self.assertNotContains(response, "warfarin")

    def test_medications_persist_after_logout_and_login(self):
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.client.post(reverse("logout"))
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.assertContains(self.client.get(reverse("home")), "metformin")

    def test_empty_state(self):
        make_user("carol@example.com")
        self.client.login(username="carol@example.com", password=PASSWORD)
        self.assertContains(self.client.get(reverse("home")), "You haven't added any medications yet.")

    def test_dose_display_drops_trailing_zeros(self):
        med = Medication(dose_amount=Decimal("1.50"), dose_unit="tablet")
        self.assertEqual(med.dose, "1.5 tablet(s)")


class MedicationSeedTests(TestCase):
    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_adds_demo_medications_once(self):
        call_command("seed", stdout=mock.MagicMock())
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        self.assertEqual(member.medications.count(), 4)
        self.assertEqual(member.medications.active().count(), 3)
        self.assertEqual([m.name for m in member.medications.past()], ["amoxicillin"])
        self.assertTrue(all(m.start_date <= timezone.localdate() - timedelta(days=1) for m in member.medications.all()))
        admin = get_user_model().objects.get(username="admin@example.com")
        self.assertEqual(admin.medications.count(), 0)

    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_adds_stopped_demo_even_if_member_takes_amoxicillin(self):
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        member.medications.filter(name="amoxicillin").update(discontinued_on=None)  # a tester restarted it
        call_command("seed", stdout=mock.MagicMock())
        self.assertEqual(member.medications.past().filter(name="amoxicillin").count(), 1)
        self.assertEqual(member.medications.active().filter(name="amoxicillin").count(), 1)

    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_runs_when_member_has_two_medications_with_the_same_name(self):
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        for name in ["metformin", "amoxicillin"]:
            copy = member.medications.filter(name=name).first()
            copy.pk = None
            copy.save()  # a tester added the same medication twice
        call_command("seed", stdout=mock.MagicMock())  # must not raise MultipleObjectsReturned
        self.assertEqual(member.medications.filter(name="metformin").count(), 2)


@override_settings(OPENROUTER_API_KEY="test-key", OPENROUTER_MODEL="test-model")
class OpenRouterClientTests(SimpleTestCase):
    @mock.patch("meds.ai.requests.post")
    def test_returns_message_text(self, post):
        post.return_value.json.return_value = {"choices": [{"message": {"content": "hi"}}]}
        self.assertEqual(ai.call_openrouter([{"role": "user", "content": "x"}]), "hi")

    @mock.patch("meds.ai.requests.post", side_effect=ai.requests.ConnectionError("down"))
    def test_network_failure_raises_ai_unavailable(self, post):
        with self.assertRaises(ai.AIUnavailable):
            ai.call_openrouter([{"role": "user", "content": "x"}])

    @mock.patch("meds.ai.requests.post", side_effect=ai.requests.Timeout("slow"))
    def test_timeout_raises_ai_unavailable(self, post):
        with self.assertRaises(ai.AIUnavailable):
            ai.call_openrouter([{"role": "user", "content": "x"}])
        self.assertEqual(post.call_args.kwargs["timeout"], (5, ai.TIMEOUT_SECONDS))

    def test_ai_timeouts_leave_margin_under_gunicorn_timeout(self):
        # Not a hard cap on the call (the read timeout restarts with each byte), but with a normal answer
        # connect + read stays well under gunicorn's limit, so a slow AI shows our message, not a 502 page.
        gunicorn_conf = runpy.run_path(str(Path(settings.BASE_DIR) / "gunicorn.conf.py"))
        self.assertLessEqual(5 + ai.TIMEOUT_SECONDS, gunicorn_conf["timeout"] - 20)

    @override_settings(OPENROUTER_API_KEY="")
    def test_missing_key_raises_ai_unavailable(self):
        with self.assertRaises(ai.AIUnavailable):
            ai.call_openrouter([])


class CleanLabelFieldsTests(SimpleTestCase):
    """The AI's answer is never trusted as-is."""

    def test_keeps_valid_values(self):
        fields, missing = ai.clean_label_fields({
            "name": "  Metformin  ", "dose_amount": 500, "dose_unit": "mg", "route": "oral",
            "times_per_day": 2, "meal_timing": "with",
        })
        self.assertEqual(fields, {"name": "Metformin", "dose_amount": Decimal("500"), "dose_unit": "mg",
                                  "route": "oral", "times_per_day": 2, "meal_timing": "with"})
        self.assertEqual(missing, [])

    def test_drops_invalid_values_and_reports_them_missing(self):
        fields, missing = ai.clean_label_fields({
            "name": "", "dose_amount": -5, "dose_unit": "spoonful", "route": "by magic",
            "times_per_day": 7, "meal_timing": "whenever",
        })
        self.assertEqual(fields, {})
        self.assertEqual(missing, ["name", "dose", "unit", "route", "how often", "meal instructions"])

    def test_nulls_and_odd_types(self):
        fields, _ = ai.clean_label_fields({"name": None, "dose_amount": True, "times_per_day": "2"})
        self.assertEqual(fields, {})
        self.assertEqual(ai.clean_label_fields("not a dict"), ({}, list(ai.FIELD_LABELS.values())))

    def test_dose_amount_from_string_and_float(self):
        self.assertEqual(ai.clean_label_fields({"dose_amount": "2.5"})[0]["dose_amount"], Decimal("2.5"))
        self.assertEqual(ai.clean_label_fields({"dose_amount": 0.5})[0]["dose_amount"], Decimal("0.5"))
        self.assertNotIn("dose_amount", ai.clean_label_fields({"dose_amount": "NaN"})[0])

    def test_whole_number_doses_show_as_plain_digits(self):
        for raw, shown in [(500, "500"), (10, "10"), (1000, "1000"), ("100.00", "100"), (2.5, "2.5"), (0.25, "0.25")]:
            self.assertEqual(str(ai.clean_label_fields({"dose_amount": raw})[0]["dose_amount"]), shown)


@override_settings(OPENROUTER_API_KEY="test-key", OPENROUTER_MODEL="test-model")
class ParseLabelTests(SimpleTestCase):
    @mock.patch("meds.ai.requests.post")
    def test_sends_schema_and_only_label_text(self, post):
        post.return_value.json.return_value = {"choices": [{"message": {"content": '{"name": "metformin"}'}}]}
        fields, _ = ai.parse_label("Metformin 500 mg twice daily")
        self.assertEqual(fields, {"name": "metformin"})
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "Metformin 500 mg twice daily"})

    @mock.patch("meds.ai.call_openrouter", return_value='```json\n{"name": "lisinopril"}\n```')
    def test_accepts_json_in_code_fence(self, _):
        self.assertEqual(ai.parse_label("x")[0], {"name": "lisinopril"})

    @mock.patch("meds.ai.call_openrouter", return_value="Sorry, I can't help with that.")
    def test_non_json_reply_raises_ai_unavailable(self, _):
        with self.assertRaises(ai.AIUnavailable):
            ai.parse_label("x")

    @mock.patch("meds.ai.requests.post")
    def test_empty_content_raises_ai_unavailable(self, post):
        post.return_value.json.return_value = {"choices": [{"message": {"content": None}}]}
        with self.assertRaises(ai.AIUnavailable):
            ai.parse_label("x")

    @mock.patch("meds.ai.call_openrouter", return_value="{}")
    def test_long_text_is_truncated(self, call):
        ai.parse_label("a" * 5000)
        self.assertEqual(len(call.call_args.args[0][1]["content"]), ai.MAX_LABEL_CHARS)


FILLED = ({"name": "metformin", "dose_amount": Decimal("500"), "dose_unit": "mg", "route": "oral",
           "times_per_day": 2, "meal_timing": "with"}, [])


@override_settings(AI_DAILY_LIMIT=3)
class SmartAddViewTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.url = reverse("medication_fill")

    def fill(self, text="Metformin 500 mg tablet, take 1 twice daily with meals"):
        return self.client.post(self.url, {"label_text": text})

    @mock.patch("meds.views.ai.parse_label", return_value=FILLED)
    def test_fills_form_but_saves_nothing(self, parse):
        response = self.fill()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="metformin"')
        self.assertContains(response, '<option value="mg" selected>')
        self.assertContains(response, "Check every field before you save")
        self.assertEqual(Medication.objects.count(), 0)
        parse.assert_called_once()

    @override_settings(OPENROUTER_API_KEY="test-key", OPENROUTER_MODEL="test-model")
    @mock.patch("meds.ai.call_openrouter", return_value='{"name": "metformin", "dose_amount": 500}')
    def test_filled_dose_shows_plain_digits(self, _):
        response = self.fill()
        self.assertContains(response, 'name="dose_amount" value="500"')
        self.assertNotContains(response, "5E+2")

    @mock.patch("meds.views.ai.parse_label", return_value=({"name": "metformin"}, ["dose", "unit", "how often"]))
    def test_lists_fields_the_user_must_fill(self, _):
        self.assertContains(self.fill(), "Please fill in: dose, unit, how often, dose times.")

    @mock.patch("meds.views.ai.parse_label",
                return_value=({"name": "metformin"}, ["dose", "route", "meal instructions"]))
    def test_fields_with_a_default_are_listed_to_check_not_to_fill(self, _):
        response = self.fill()
        self.assertContains(response, "Please fill in: dose, dose times.")
        self.assertContains(response, "Please check: route, meal instructions.")

    @mock.patch("meds.views.ai.parse_label", return_value=({"name": "metformin"}, ["route"]))
    def test_only_route_missing_asks_only_for_dose_times(self, _):
        response = self.fill()
        self.assertContains(response, "Please fill in: dose times.")  # labels never give clock times
        self.assertContains(response, "Please check: route.")

    def test_prompt_explains_route_and_spray_units(self):
        self.assertIn("by mouth", ai.LABEL_PROMPT)
        self.assertIn('"puff"', ai.LABEL_PROMPT)

    @mock.patch("meds.views.ai.parse_label", side_effect=ai.AIUnavailable("down"))
    def test_ai_failure_shows_message_and_keeps_manual_form(self, _):
        response = self.fill()
        self.assertContains(response, "AI fill isn&#x27;t available right now")
        self.assertContains(response, 'name="dose_amount"')
        usage = AIRequest.objects.get()
        self.assertFalse(usage.succeeded)

    @mock.patch("meds.views.ai.parse_label", return_value=({}, list(ai.FIELD_LABELS.values())))
    def test_nothing_found(self, _):
        self.assertContains(self.fill("hello"), "couldn&#x27;t find medication details")

    @mock.patch("meds.views.ai.parse_label", return_value=FILLED)
    def test_daily_limit_blocks_extra_calls(self, parse):
        for _ in range(3):
            self.fill()
        response = self.fill()
        self.assertContains(response, "reached today&#x27;s limit")
        self.assertEqual(parse.call_count, 3)
        self.assertContains(response, "0 AI fills left today")

    @mock.patch("meds.views.ai.parse_label", return_value=FILLED)
    def test_limit_is_per_user(self, parse):
        for _ in range(3):
            self.fill()
        make_user("bob@example.com")
        self.client.login(username="bob@example.com", password=PASSWORD)
        self.fill()
        self.assertEqual(parse.call_count, 4)

    @mock.patch("meds.views.ai.parse_label")
    def test_empty_text_does_not_call_ai(self, parse):
        response = self.fill("")
        self.assertContains(response, "This field is required.")
        parse.assert_not_called()
        self.assertEqual(AIRequest.objects.count(), 0)

    def test_requires_login_and_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        self.assertRedirects(self.fill(), f"{reverse('login')}?next={self.url}", fetch_redirect_response=False)

    @mock.patch("meds.views.ai.parse_label", return_value=FILLED)
    def test_user_can_save_the_filled_form(self, _):
        self.fill()
        self.client.post(reverse("medication_add"), {**VALID})
        self.assertEqual(Medication.objects.get().user, self.user)


class EditStopDeleteTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.other = make_user("bob@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.today = timezone.localdate()
        self.med = self.make_med(self.user, "metformin", start_date=self.today - timedelta(days=30))

    @staticmethod
    def make_med(user, name, **extra):
        fields = {"dose_amount": Decimal("500"), "dose_unit": "mg", "times_per_day": 2,
                  "start_date": date(2026, 11, 1), **extra}
        return Medication.objects.create(user=user, name=name, **fields)

    def url(self, name, med=None):
        return reverse(name, args=[(med or self.med).pk])

    # --- edit ---
    def test_edit_page_shows_current_values_without_ai_card(self):
        response = self.client.get(self.url("medication_edit"))
        self.assertContains(response, "Edit metformin")
        self.assertContains(response, 'value="metformin"')
        self.assertContains(response, 'value="500.00"')
        self.assertNotContains(response, "Fill in with AI")
        self.assertContains(response, self.url("medication_delete"))

    def test_edit_saves_changes(self):
        data = {**VALID, "dose_amount": "1000", "times_per_day": "3", "route": "oral", "meal_timing": "after",
                "start_date": "2026-10-01", "end_date": "2027-01-31", "time_3": "13:00"}
        response = self.client.post(self.url("medication_edit"), data, follow=True)
        self.assertRedirects(response, reverse("home"))
        self.assertContains(response, "Saved changes to metformin.")
        self.med.refresh_from_db()
        self.assertEqual((self.med.dose_amount, self.med.times_per_day, self.med.meal_timing),
                         (Decimal("1000"), 3, "after"))
        self.assertEqual((self.med.start_date, self.med.end_date), (date(2026, 10, 1), date(2027, 1, 31)))
        self.assertContains(response, "1000 mg")

    def test_edit_rejects_invalid_values_and_keeps_old_data(self):
        response = self.client.post(self.url("medication_edit"),
                                    {**VALID, "name": "", "start_date": "2026-11-10", "end_date": "2026-11-01"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Edit metformin")  # heading keeps the saved name
        self.assertContains(response, "End date cannot be earlier than the start date.")
        self.med.refresh_from_db()
        self.assertEqual(self.med.name, "metformin")
        self.assertIsNone(self.med.end_date)

    def test_edit_cannot_change_the_owner(self):
        self.client.post(self.url("medication_edit"), {**VALID, "user": self.other.pk})
        self.med.refresh_from_db()
        self.assertEqual(self.med.user, self.user)

    # --- stop / restart ---
    def test_stop_asks_first_and_get_changes_nothing(self):
        response = self.client.get(self.url("medication_stop"))
        self.assertContains(response, "Stop taking metformin?")
        self.med.refresh_from_db()
        self.assertIsNone(self.med.discontinued_on)

    def test_stop_moves_medication_to_past(self):
        response = self.client.post(self.url("medication_stop"), follow=True)
        self.med.refresh_from_db()
        self.assertEqual((self.med.discontinued_on, self.med.end_date), (self.today, None))
        self.assertEqual(list(response.context["medications"]), [])
        self.assertEqual(list(response.context["past_medications"]), [self.med])
        self.assertContains(response, "Past medications")
        self.assertContains(response, f"Stopped {self.today:%b} {self.today.day}, {self.today.year}")
        self.assertContains(response, "You aren't taking any medications right now.")

    def test_stop_and_restart_keep_the_planned_end_date(self):
        # Reported in review: end Nov 24, stopped by mistake, restarted -> must still end Nov 24.
        planned_end = self.today + timedelta(days=7)
        self.med.end_date = planned_end
        self.med.save()
        self.client.post(self.url("medication_stop"))
        self.med.refresh_from_db()
        self.assertEqual((self.med.discontinued_on, self.med.end_date), (self.today, planned_end))
        self.assertIn(self.med, Medication.objects.past())
        self.client.post(self.url("medication_resume"))
        self.med.refresh_from_db()
        self.assertEqual((self.med.discontinued_on, self.med.end_date), (None, planned_end))
        self.assertIn(self.med, Medication.objects.active())

    def test_restart_after_end_date_passed_explains_why_it_stays_past(self):
        old = self.make_med(self.user, "amoxicillin", start_date=self.today - timedelta(days=10),
                            end_date=self.today - timedelta(days=1), discontinued_on=self.today - timedelta(days=5))
        response = self.client.post(self.url("medication_resume", old), follow=True)
        old.refresh_from_db()
        self.assertIsNone(old.discontinued_on)
        self.assertEqual(list(response.context["past_medications"]), [old])
        self.assertContains(response, "has passed, so it stays under Past medications")

    def test_stop_before_start_date_does_not_break_the_date_rule(self):
        future = self.make_med(self.user, "lisinopril", start_date=self.today + timedelta(days=3))
        self.client.post(self.url("medication_stop", future))
        future.refresh_from_db()
        self.assertEqual(future.discontinued_on, self.today)
        self.assertIsNone(future.end_date)
        self.assertIn(future, Medication.objects.past())

    def test_restart_undoes_stop(self):
        self.client.post(self.url("medication_stop"))
        response = self.client.post(self.url("medication_resume"), follow=True)
        self.med.refresh_from_db()
        self.assertIsNone(self.med.discontinued_on)
        self.assertIsNone(self.med.end_date)  # it had no end date before the stop, and still has none
        self.assertEqual(list(response.context["medications"]), [self.med])
        self.assertContains(response, "Restarted metformin.")

    def test_restart_requires_post(self):
        self.assertEqual(self.client.get(self.url("medication_resume")).status_code, 405)

    def test_medication_past_its_end_date_is_in_past_list(self):
        ended = self.make_med(self.user, "amoxicillin", start_date=self.today - timedelta(days=10),
                              end_date=self.today - timedelta(days=1))
        ends_today = self.make_med(self.user, "ibuprofen", start_date=self.today - timedelta(days=2),
                                   end_date=self.today)
        response = self.client.get(reverse("home"))
        self.assertEqual(list(response.context["medications"]), [ends_today, self.med])
        self.assertEqual(list(response.context["past_medications"]), [ended])
        self.assertNotContains(response, self.url("medication_resume", ended))  # nothing to restart

    # --- delete ---
    def test_delete_asks_first_and_get_changes_nothing(self):
        response = self.client.get(self.url("medication_delete"))
        self.assertContains(response, "Delete metformin?")
        self.assertTrue(Medication.objects.filter(pk=self.med.pk).exists())

    def test_delete_removes_medication(self):
        response = self.client.post(self.url("medication_delete"), follow=True)
        self.assertRedirects(response, reverse("home"))
        self.assertContains(response, "Deleted metformin.")
        self.assertFalse(Medication.objects.filter(pk=self.med.pk).exists())

    # --- access ---
    def test_other_users_medication_is_404_for_every_action(self):
        bobs = self.make_med(self.other, "warfarin")
        for name in ["medication_edit", "medication_stop", "medication_resume", "medication_delete"]:
            with self.subTest(name):
                self.assertEqual(self.client.post(self.url(name, bobs), VALID).status_code, 404)
                if name != "medication_resume":
                    self.assertEqual(self.client.get(self.url(name, bobs)).status_code, 404)
        bobs.refresh_from_db()
        self.assertEqual((bobs.name, bobs.discontinued_on), ("warfarin", None))

    def test_actions_require_login(self):
        self.client.logout()
        for name in ["medication_edit", "medication_stop", "medication_delete"]:
            with self.subTest(name):
                url = self.url(name)
                self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")
        self.client.post(self.url("medication_delete"))
        self.assertTrue(Medication.objects.filter(pk=self.med.pk).exists())

    def test_list_shows_edit_and_stop_links(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, self.url("medication_edit"))
        self.assertContains(response, self.url("medication_stop"))


class DoseTimeFormTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)

    def post(self, **changes):
        return self.client.post(reverse("medication_add"), {**VALID, **changes})

    def test_add_saves_one_time_per_dose(self):
        self.post()
        med = Medication.objects.get()
        self.assertEqual([t.time for t in med.dose_times.all()], [time(8, 0), time(20, 0)])

    def test_each_dose_needs_a_time(self):
        response = self.post(time_2="")
        self.assertContains(response, "Enter the time you take this dose.")
        self.assertFalse(Medication.objects.exists())

    def test_times_must_differ(self):
        response = self.post(time_2="08:00")
        self.assertContains(response, "Each dose needs a different time.")
        self.assertFalse(Medication.objects.exists())

    def test_extra_times_are_ignored(self):
        self.post(times_per_day="1", time_2="20:00", time_3="22:00")
        self.assertEqual([t.time for t in Medication.objects.get().dose_times.all()], [time(8, 0)])

    def test_edit_shows_and_replaces_times(self):
        self.post()
        med = Medication.objects.get()
        url = reverse("medication_edit", args=[med.pk])
        self.assertContains(self.client.get(url), 'value="20:00"')
        self.client.post(url, {**VALID, "times_per_day": "1", "time_1": "07:30"})
        self.assertEqual([t.time for t in med.dose_times.all()], [time(7, 30)])

    def test_invalid_edit_keeps_old_times(self):
        self.post()
        med = Medication.objects.get()
        self.client.post(reverse("medication_edit", args=[med.pk]), {**VALID, "time_1": "", "time_2": "09:00"})
        self.assertEqual([t.time for t in med.dose_times.all()], [time(8, 0), time(20, 0)])

    def test_list_shows_times(self):
        self.post()
        self.assertContains(self.client.get(reverse("home")), "Twice daily at 8:00 AM, 8:00 PM")


class TodayScheduleTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.today = timezone.localdate()

    def make_med(self, name, times, user=None, **extra):
        fields = {"dose_amount": Decimal("500"), "dose_unit": "mg", "times_per_day": len(times) or 1,
                  "start_date": self.today - timedelta(days=3), **extra}
        med = Medication.objects.create(user=user or self.user, name=name, **fields)
        med.set_dose_times(times)
        return med

    def get(self):
        return self.client.get(reverse("today"))

    def test_requires_login(self):
        self.client.logout()
        url = reverse("today")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_each_dose_is_a_separate_entry_in_time_order(self):
        self.make_med("metformin", [time(20, 0), time(8, 0)])
        self.make_med("lisinopril", [time(9, 0)])
        response = self.get()
        self.assertEqual([(d["time"], d["medication"].name) for d in response.context["doses"]],
                         [(time(8, 0), "metformin"), (time(9, 0), "lisinopril"), (time(20, 0), "metformin")])
        self.assertContains(response, "8:00 AM")
        self.assertContains(response, "500 mg")

    def test_only_medications_taken_today(self):
        self.make_med("current", [time(8, 0)])
        self.make_med("future", [time(8, 0)], start_date=self.today + timedelta(days=1))
        self.make_med("ended", [time(8, 0)], end_date=self.today - timedelta(days=1))
        self.make_med("stopped", [time(8, 0)], discontinued_on=self.today)
        self.make_med("ends-today", [time(8, 0)], end_date=self.today)
        self.make_med("starts-today", [time(8, 0)], start_date=self.today)
        self.make_med("bobs", [time(8, 0)], user=make_user("bob@example.com"))
        names = sorted(d["medication"].name for d in self.get().context["doses"])
        self.assertEqual(names, ["current", "ends-today", "starts-today"])

    def test_button_position_depends_on_screen_width_not_text_length(self):
        # A short row and a long row get the same layout: buttons below on phones, on the right from sm up.
        self.make_med("lisinopril", [time(9, 0)], dose_amount=Decimal("10"))
        self.make_med("metformin", [time(8, 0)], meal_timing="with")
        html = self.get().content.decode()
        rows = re.findall(r'<li class="(list-group-item[^"]*)"', html)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertIn("flex-column flex-sm-row", row)
            self.assertNotIn("flex-wrap", row)
        self.assertEqual(html.count('class="dose-actions d-flex gap-2 flex-shrink-0"'), 2)

    def test_empty_message(self):
        self.assertContains(self.get(), "No medications are scheduled for today.")

    def test_medication_without_times_asks_user_to_set_them(self):
        med = self.make_med("metformin", [])
        response = self.get()
        self.assertEqual(response.context["doses"], [])
        self.assertContains(response, "Set the times for these medications")
        self.assertContains(response, reverse("medication_edit", args=[med.pk]))
        self.assertNotContains(response, "No medications are scheduled for today.")


class SeedDoseTimesTests(TestCase):
    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_sets_demo_times_once_and_keeps_tester_changes(self):
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        for med in member.medications.all():
            self.assertEqual(med.dose_times.count(), med.times_per_day, med.name)
        lisinopril = member.medications.get(name="lisinopril")
        lisinopril.set_dose_times([time(21, 0)])  # a tester changed it
        call_command("seed", stdout=mock.MagicMock())
        self.assertEqual([t.time for t in lisinopril.dose_times.all()], [time(21, 0)])

    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_adds_times_to_demo_medications_created_before_times_existed(self):
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        DoseTime.objects.filter(medication__user=member).delete()
        call_command("seed", stdout=mock.MagicMock())
        self.assertEqual(DoseTime.objects.filter(medication__user=member).count(), 2 + 1 + 1 + 3)


class DoseRecordTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.today = timezone.localdate()
        self.med = self.make_med("metformin", [time(8, 0), time(20, 0)])

    def make_med(self, name, times, user=None, **extra):
        fields = {"dose_amount": Decimal("500"), "dose_unit": "mg", "times_per_day": len(times),
                  "start_date": self.today - timedelta(days=3), **extra}
        med = Medication.objects.create(user=user or self.user, name=name, **fields)
        med.set_dose_times(times)
        return med

    def mark(self, status, med=None, at="08:00", day=None, **kwargs):
        data = {"medication": (med or self.med).pk, "date": (day or self.today).isoformat(), "time": at,
                "status": status}
        return self.client.post(reverse("dose_record"), data, **kwargs)

    def test_page_from_an_earlier_day_saves_nothing(self):
        response = self.mark("taken", day=self.today - timedelta(days=1), follow=True)
        self.assertRedirects(response, reverse("today"))
        self.assertContains(response, "That page was from an earlier day, so nothing was saved.")
        self.assertFalse(DoseLog.objects.exists())

    def test_today_page_posts_its_date(self):
        self.assertContains(self.client.get(reverse("today")), f'name="date" value="{self.today:%Y-%m-%d}"')

    def test_today_shows_taken_and_missed_buttons_for_each_dose(self):
        response = self.client.get(reverse("today"))
        self.assertContains(response, 'value="taken"', count=2)
        self.assertContains(response, 'value="missed"', count=2)

    def test_mark_taken_records_status_and_time_and_stays_after_refresh(self):
        response = self.mark("taken", follow=True)
        self.assertRedirects(response, reverse("today"))
        self.assertContains(response, "Marked metformin (8:00 AM) as taken.")
        log = DoseLog.objects.get()
        self.assertEqual((log.medication, log.date, log.time, log.status), (self.med, self.today, time(8, 0), "taken"))
        self.assertEqual(log.dose, "500 mg")
        self.assertIsNotNone(log.recorded_at)
        dose = self.client.get(reverse("today")).context["doses"][0]
        self.assertEqual(dose["log"].status, "taken")

    def test_mark_missed(self):
        self.mark("missed")
        self.assertEqual(DoseLog.objects.get().status, "missed")

    def test_correcting_updates_the_same_record(self):
        self.mark("taken")
        first = DoseLog.objects.get().recorded_at
        self.mark("missed")
        log = DoseLog.objects.get()
        self.assertEqual(log.status, "missed")
        self.assertGreaterEqual(log.recorded_at, first)

    def test_one_dose_does_not_change_the_other(self):
        self.mark("taken", at="08:00")
        self.mark("missed", at="20:00")
        self.mark("missed", at="08:00")
        statuses = dict(DoseLog.objects.values_list("time", "status"))
        self.assertEqual(statuses, {time(8, 0): "missed", time(20, 0): "missed"})
        self.mark("taken", at="20:00")
        self.assertEqual(DoseLog.objects.get(time=time(8, 0)).status, "missed")

    def test_record_belongs_to_the_users_medication(self):
        self.mark("taken")
        self.assertEqual(DoseLog.objects.get().medication.user, self.user)

    def test_other_users_medication_is_404(self):
        bobs = self.make_med("warfarin", [time(8, 0)], user=make_user("bob@example.com"))
        self.assertEqual(self.mark("taken", med=bobs).status_code, 404)
        self.assertFalse(DoseLog.objects.exists())

    def test_medication_not_scheduled_today_is_404(self):
        for name, extra in [("stopped", {"discontinued_on": self.today}),
                            ("future", {"start_date": self.today + timedelta(days=1)}),
                            ("ended", {"end_date": self.today - timedelta(days=1)})]:
            with self.subTest(name):
                med = self.make_med(name, [time(8, 0)], **extra)
                self.assertEqual(self.mark("taken", med=med).status_code, 404)
        self.assertFalse(DoseLog.objects.exists())

    def test_time_that_is_not_a_dose_time_is_404(self):
        self.assertEqual(self.mark("taken", at="09:00").status_code, 404)
        self.assertFalse(DoseLog.objects.exists())

    def test_invalid_status_is_400(self):
        self.assertEqual(self.mark("skipped").status_code, 400)
        self.assertFalse(DoseLog.objects.exists())

    def test_requires_login_and_post(self):
        self.assertEqual(self.client.get(reverse("dose_record")).status_code, 405)
        self.client.logout()
        self.assertEqual(self.mark("taken").status_code, 302)
        self.assertFalse(DoseLog.objects.exists())

    def test_record_keeps_its_time_when_the_medication_times_change(self):
        self.mark("taken")
        self.med.set_dose_times([time(9, 0), time(21, 0)])
        self.assertEqual(DoseLog.objects.get().time, time(8, 0))
        self.assertIsNone(self.client.get(reverse("today")).context["doses"][0]["log"])


class HistoryTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.today = timezone.localdate()
        self.metformin = self.make_med("metformin")
        self.lisinopril = self.make_med("lisinopril", discontinued_on=self.today - timedelta(days=1))
        self.log(self.metformin, 3, "taken")
        self.log(self.metformin, 1, "missed")
        self.log(self.lisinopril, 2, "taken")

    def make_med(self, name, user=None, **extra):
        fields = {"dose_amount": Decimal("500"), "dose_unit": "mg", "times_per_day": 1,
                  "start_date": self.today - timedelta(days=30), **extra}
        return Medication.objects.create(user=user or self.user, name=name, **fields)

    def log(self, med, days_ago, status, at=time(8, 0)):
        return DoseLog.objects.create(medication=med, date=self.today - timedelta(days=days_ago), time=at,
                                      status=status, dose=med.dose)

    def rows(self, **params):
        response = self.client.get(reverse("history"), params)
        self.assertEqual(response.status_code, 200)
        return [(log.medication.name, (self.today - log.date).days, log.status) for log in response.context["page"]]

    def test_requires_login(self):
        self.client.logout()
        url = reverse("history")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_newest_first_and_includes_stopped_medications(self):
        self.assertEqual(self.rows(),
                         [("metformin", 1, "missed"), ("lisinopril", 2, "taken"), ("metformin", 3, "taken")])

    def test_later_time_on_the_same_day_comes_first(self):
        self.log(self.metformin, 1, "taken", at=time(20, 0))
        self.assertEqual(self.rows()[:2], [("metformin", 1, "taken"), ("metformin", 1, "missed")])

    def test_shows_date_dose_and_status(self):
        response = self.client.get(reverse("history"))
        self.assertContains(response, f"{self.today - timedelta(days=1):%b} {(self.today - timedelta(days=1)).day},")
        self.assertContains(response, "500 mg")
        self.assertContains(response, "Missed")
        self.assertContains(response, "stopped")

    def test_dose_is_the_one_when_recorded(self):
        self.metformin.dose_amount = Decimal("1000")
        self.metformin.save()
        response = self.client.get(reverse("history"), {"medication": self.metformin.pk})
        self.assertContains(response, '<td class="text-nowrap">500 mg</td>', html=False)
        self.assertNotContains(response, "1000 mg")  # the filter list shows names only

    def test_filter_by_medication(self):
        self.assertEqual(self.rows(medication=self.lisinopril.pk), [("lisinopril", 2, "taken")])

    def test_filter_by_date_range(self):
        start, end = self.today - timedelta(days=2), self.today - timedelta(days=1)
        self.assertEqual(self.rows(date_from=start.isoformat(), date_to=end.isoformat()),
                         [("metformin", 1, "missed"), ("lisinopril", 2, "taken")])
        self.assertEqual(self.rows(date_from=self.today.isoformat()), [])

    def test_end_before_start_shows_error_and_no_rows(self):
        response = self.client.get(reverse("history"), {"date_from": "2026-11-20", "date_to": "2026-11-10"})
        self.assertContains(response, "The end of the range can&#x27;t be before the start.")
        self.assertEqual(list(response.context["page"]), [])

    def test_filter_list_shows_names_and_marks_stopped(self):
        response = self.client.get(reverse("history"))
        self.assertContains(response, ">lisinopril (stopped)</option>")
        self.assertContains(response, ">metformin</option>")

    def test_only_own_records_and_other_users_medication_is_not_a_choice(self):
        bob = make_user("bob@example.com")
        warfarin = self.make_med("warfarin", user=bob)
        self.log(warfarin, 1, "taken")
        self.assertNotIn("warfarin", [name for name, _, _ in self.rows()])
        response = self.client.get(reverse("history"), {"medication": warfarin.pk})
        self.assertContains(response, "Select a valid choice")
        self.assertEqual(list(response.context["page"]), [])

    def test_empty_state(self):
        DoseLog.objects.all().delete()
        self.assertContains(self.client.get(reverse("history")), "No recorded doses")

    def test_pages_of_50(self):
        for days_ago in range(4, 60):
            self.log(self.metformin, days_ago, "taken")
        response = self.client.get(reverse("history"), {"medication": self.metformin.pk})
        self.assertEqual(len(response.context["page"]), 50)
        self.assertContains(response, f"medication={self.metformin.pk}&amp;page=2")
        page2 = self.client.get(reverse("history"), {"medication": self.metformin.pk, "page": 2})
        self.assertEqual(len(page2.context["page"]), 58 - 50)


class SeedHistoryTests(TestCase):
    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_adds_past_records_once_and_none_for_today(self):
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        logs = DoseLog.objects.filter(medication__user=member)
        count = logs.count()
        self.assertGreater(count, 0)
        self.assertFalse(logs.filter(date__gte=timezone.localdate()).exists())
        self.assertTrue(logs.filter(medication__name="amoxicillin").exists())  # stopped medication in history
        self.assertTrue(logs.filter(status="missed").exists())
        amoxicillin = member.medications.get(name="amoxicillin")
        self.assertFalse(logs.filter(medication=amoxicillin, date__gte=amoxicillin.discontinued_on).exists())
        call_command("seed", stdout=mock.MagicMock())
        self.assertEqual(logs.count(), count)

    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_does_not_add_records_to_a_medication_that_has_some(self):
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        metformin = member.medications.get(name="metformin")
        DoseLog.objects.filter(medication=metformin).exclude(date=timezone.localdate() - timedelta(days=1)).delete()
        kept = list(DoseLog.objects.filter(medication=metformin).values_list("pk", flat=True))
        call_command("seed", stdout=mock.MagicMock())
        self.assertEqual(list(DoseLog.objects.filter(medication=metformin).values_list("pk", flat=True)), kept)

    def test_delete_page_says_records_are_deleted_too(self):
        user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)
        med = Medication.objects.create(user=user, name="metformin", dose_amount=Decimal("500"), dose_unit="mg",
                                        times_per_day=1, start_date=date(2026, 11, 1))
        response = self.client.get(reverse("medication_delete", args=[med.pk]))
        self.assertContains(response, "and its taken / missed records")


class DuplicateWarningTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)
        self.client.post(reverse("medication_add"), VALID)
        self.existing = Medication.objects.get()

    def post(self, **changes):
        return self.client.post(reverse("medication_add"), {**VALID, **changes})

    def test_same_name_shows_warning_and_saves_nothing(self):
        response = self.post(name="  Metformin  ", dose_amount="850")
        self.assertContains(response, "You already take metformin. Is this a duplicate?")
        self.assertEqual(Medication.objects.count(), 1)

    def test_warning_shows_the_existing_entry_and_both_choices(self):
        response = self.post(dose_amount="850")
        self.assertContains(response, "500 mg")
        self.assertContains(response, reverse("medication_edit", args=[self.existing.pk]))
        self.assertContains(response, 'name="confirm_duplicate" value="metformin"')
        self.assertContains(response, f'href="{reverse("home")}">Cancel</a>')
        self.assertContains(response, 'value="850"')  # the form keeps what was typed

    def test_confirm_adds_a_second_entry_and_leaves_the_first_alone(self):
        response = self.post(dose_amount="850", confirm_duplicate="metformin")
        self.assertRedirects(response, reverse("home"))
        self.assertEqual(Medication.objects.count(), 2)
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.dose_amount, Decimal("500"))

    def test_confirming_after_changing_the_name_checks_the_new_name(self):
        self.post(name="lisinopril", times_per_day="1", time_2="")
        response = self.post(name="Lisinopril", times_per_day="1", time_2="", confirm_duplicate="metformin")
        self.assertContains(response, "You already take lisinopril. Is this a duplicate?")
        self.assertEqual(Medication.objects.filter(name__iexact="lisinopril").count(), 1)

    def test_no_warning_for_a_different_name(self):
        self.assertRedirects(self.post(name="lisinopril"), reverse("home"))

    def test_no_warning_when_the_existing_one_is_stopped_or_ended(self):
        self.existing.discontinue()
        self.assertRedirects(self.post(), reverse("home"))
        Medication.objects.filter(discontinued_on__isnull=True).update(end_date=date(2026, 11, 2))
        self.assertRedirects(self.post(), reverse("home"))

    def test_no_warning_for_another_users_medication(self):
        self.client.logout()
        make_user("bob@example.com")
        self.client.login(username="bob@example.com", password=PASSWORD)
        self.assertRedirects(self.post(), reverse("home"))

    def test_invalid_form_shows_field_errors_not_the_warning(self):
        response = self.post(dose_amount="0")
        self.assertContains(response, "Dose must be more than 0.")
        self.assertNotContains(response, "Is this a duplicate?")


DAY = date(2026, 12, 8)


def at(hour, minute=0, day=DAY):
    """An aware datetime in the app's time zone (America/New_York)."""
    return timezone.make_aware(datetime.combine(day, time(hour, minute)))


class ReminderTests(TestCase):
    def setUp(self):
        self.user = make_user("alice@example.com")
        self.client.login(username="alice@example.com", password=PASSWORD)

    def make_med(self, name, times, user=None, **extra):
        fields = {"dose_amount": Decimal("500"), "dose_unit": "mg", "times_per_day": len(times),
                  "start_date": DAY - timedelta(days=3), **extra}
        med = Medication.objects.create(user=user or self.user, name=name, **fields)
        med.set_dose_times(times)
        return med

    def turn_on(self, user=None):
        ReminderSettings.objects.update_or_create(user=user or self.user, defaults={"enabled": True})

    def due(self, now, user=None):
        return [(r["name"], r["time"]) for r in due_reminders(user or self.user, now)]

    # --- which doses remind, and when ---

    def test_off_by_default_and_off_means_no_reminders(self):
        self.make_med("metformin", [time(8, 0)])
        self.assertFalse(ReminderSettings.is_enabled(self.user))
        self.assertEqual(self.due(at(12)), [])
        ReminderSettings.objects.create(user=self.user, enabled=False)
        self.assertEqual(self.due(at(12)), [])

    def test_reminder_appears_at_the_reminder_time_not_before(self):
        self.turn_on()
        self.make_med("metformin", [time(8, 0)])
        self.assertEqual(self.due(at(7, 59)), [])
        self.assertEqual(self.due(at(8, 0)), [("metformin", "8:00 AM")])

    def test_reminder_time_before_the_dose(self):
        self.turn_on()
        med = self.make_med("metformin", [time(8, 0)])
        med.dose_times.update(remind_minutes_before=15)
        self.assertEqual(self.due(at(7, 44)), [])
        self.assertEqual(self.due(at(7, 45)), [("metformin", "8:00 AM")])

    def test_each_dose_time_has_its_own_reminder_time(self):
        self.turn_on()
        med = self.make_med("metformin", [time(8, 0), time(20, 0)])
        med.dose_times.filter(time=time(20, 0)).update(remind_minutes_before=60)
        self.assertEqual(self.due(at(18, 59)), [("metformin", "8:00 AM")])
        self.assertEqual(self.due(at(19, 0)), [("metformin", "8:00 AM"), ("metformin", "8:00 PM")])

    def test_reminder_names_the_medication_and_dose(self):
        self.turn_on()
        self.make_med("fluticasone", [time(8, 0)], dose_amount=Decimal("2"), dose_unit="puff")
        (reminder,) = due_reminders(self.user, at(9))
        self.assertEqual(reminder["name"], "fluticasone")
        self.assertEqual(reminder["dose"], "2 puff(s)")
        self.assertEqual(reminder["key"], f"2026-12-08|{Medication.objects.get().pk}|08:00")

    def test_recorded_doses_stop_reminding(self):
        self.turn_on()
        med = self.make_med("metformin", [time(8, 0), time(9, 0)])
        DoseLog.objects.create(medication=med, date=DAY, time=time(8, 0), dose="500 mg", status="taken")
        DoseLog.objects.create(medication=med, date=DAY - timedelta(days=1), time=time(9, 0), dose="500 mg",
                               status="missed")  # yesterday's record doesn't count for today
        self.assertEqual(self.due(at(10)), [("metformin", "9:00 AM")])

    def test_no_reminders_for_stopped_ended_or_not_started_medications(self):
        self.turn_on()
        self.make_med("current", [time(8, 0)])
        self.make_med("stopped", [time(8, 0)], discontinued_on=DAY)
        self.make_med("ended", [time(8, 0)], end_date=DAY - timedelta(days=1))
        self.make_med("future", [time(8, 0)], start_date=DAY + timedelta(days=1))
        self.assertEqual(self.due(at(9)), [("current", "8:00 AM")])

    def test_only_your_own_medications(self):
        bob = make_user("bob@example.com")
        self.turn_on()
        self.turn_on(bob)
        self.make_med("mine", [time(8, 0)])
        self.make_med("bobs", [time(8, 0)], user=bob)
        self.assertEqual(self.due(at(9)), [("mine", "8:00 AM")])

    def test_earliest_dose_first(self):
        self.turn_on()
        self.make_med("zinc", [time(7, 0)])
        self.make_med("aspirin", [time(9, 0)])
        self.make_med("metformin", [time(7, 0)])
        self.assertEqual(self.due(at(10)), [("metformin", "7:00 AM"), ("zinc", "7:00 AM"), ("aspirin", "9:00 AM")])

    def test_reminder_before_midnight_dose_stays_on_the_same_day(self):
        dose_time = DoseTime(time=time(0, 30), remind_minutes_before=60)
        self.assertEqual(dose_time.remind_at(DAY), datetime(2026, 12, 8, 0, 0))

    def test_editing_a_medication_keeps_each_doses_reminder(self):
        med = self.make_med("metformin", [time(8, 0), time(20, 0)])
        med.dose_times.filter(time=time(8, 0)).update(remind_minutes_before=15)
        med.dose_times.filter(time=time(20, 0)).update(remind_minutes_before=30)
        med.set_dose_times([time(8, 0), time(21, 0)])  # one time moved
        self.assertEqual([(t.time, t.remind_minutes_before) for t in med.dose_times.all()],
                         [(time(8, 0), 15), (time(21, 0), 30)])
        med.set_dose_times([time(8, 30), time(21, 0), time(13, 0)])  # one moved, one added
        self.assertEqual([(t.time, t.remind_minutes_before) for t in med.dose_times.all()],
                         [(time(8, 30), 15), (time(13, 0), 0), (time(21, 0), 30)])
        med.set_dose_times([time(21, 0)])  # fewer doses
        self.assertEqual([(t.time, t.remind_minutes_before) for t in med.dose_times.all()], [(time(21, 0), 30)])

    def test_editing_through_the_form_keeps_the_reminder(self):
        med = self.make_med("metformin", [time(8, 0), time(20, 0)])
        med.dose_times.update(remind_minutes_before=10)
        data = {**VALID, "start_date": f"{DAY - timedelta(days=3):%Y-%m-%d}", "time_1": "08:30", "time_2": "20:00"}
        self.assertRedirects(self.client.post(reverse("medication_edit", args=[med.pk]), data), reverse("home"))
        self.assertEqual([(t.time, t.remind_minutes_before) for t in med.dose_times.all()],
                         [(time(8, 30), 10), (time(20, 0), 10)])

    # --- the JSON the pop-ups read ---

    def test_due_endpoint(self):
        self.turn_on()
        self.make_med("metformin", [time(8, 0)])
        with mock.patch("django.utils.timezone.now", return_value=at(9)):
            data = self.client.get(reverse("reminders_due")).json()
        self.assertTrue(data["enabled"])
        self.assertEqual([(r["name"], r["dose"], r["time"]) for r in data["reminders"]],
                         [("metformin", "500 mg", "8:00 AM")])

    def test_due_endpoint_when_off(self):
        self.make_med("metformin", [time(8, 0)])
        with mock.patch("django.utils.timezone.now", return_value=at(9)):
            self.assertEqual(self.client.get(reverse("reminders_due")).json(), {"enabled": False, "reminders": []})

    def test_due_endpoint_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("reminders_due")).status_code, 302)

    # --- settings page ---

    def test_settings_page_requires_login(self):
        self.client.logout()
        url = reverse("reminder_settings")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_settings_page_lists_each_dose_time_of_current_medications(self):
        self.make_med("metformin", [time(8, 0), time(20, 0)])
        self.make_med("stopped", [time(9, 0)], discontinued_on=DAY)
        self.make_med("bobs", [time(10, 0)], user=make_user("bob@example.com"))
        response = self.client.get(reverse("reminder_settings"))
        self.assertContains(response, "metformin · 500 mg at 8:00 AM")
        self.assertContains(response, "metformin · 500 mg at 8:00 PM")
        self.assertNotContains(response, "stopped")
        self.assertNotContains(response, "bobs")

    def test_turn_on_and_choose_reminder_times(self):
        med = self.make_med("metformin", [time(8, 0), time(20, 0)])
        morning, evening = med.dose_times.all()
        response = self.client.post(
            reverse("reminder_settings"),
            {"enabled": "on", f"dose_{morning.pk}": "15", f"dose_{evening.pk}": "60"},
            follow=True,
        )
        self.assertContains(response, "Saved. Reminders are on.")
        self.assertTrue(ReminderSettings.is_enabled(self.user))
        self.assertEqual([t.remind_minutes_before for t in med.dose_times.all()], [15, 60])

    def test_turn_off(self):
        self.turn_on()
        self.make_med("metformin", [time(8, 0)])
        dose_time = DoseTime.objects.get()
        self.client.post(reverse("reminder_settings"), {f"dose_{dose_time.pk}": "0"})  # unchecked box: not sent
        self.assertFalse(ReminderSettings.is_enabled(self.user))
        self.assertEqual(self.due(at(9)), [])

    def test_only_allowed_reminder_times(self):
        self.make_med("metformin", [time(8, 0)])
        dose_time = DoseTime.objects.get()
        response = self.client.post(reverse("reminder_settings"), {"enabled": "on", f"dose_{dose_time.pk}": "7"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "is-invalid")
        self.assertFalse(ReminderSettings.objects.exists())
        dose_time.refresh_from_db()
        self.assertEqual(dose_time.remind_minutes_before, 0)

    def test_cannot_change_someone_elses_dose_time(self):
        bob = make_user("bob@example.com")
        bobs = self.make_med("bobs", [time(8, 0)], user=bob)
        bobs_time = bobs.dose_times.get()
        self.client.post(reverse("reminder_settings"), {"enabled": "on", f"dose_{bobs_time.pk}": "60"})
        bobs_time.refresh_from_db()
        self.assertEqual(bobs_time.remind_minutes_before, 0)
        self.assertFalse(ReminderSettings.is_enabled(bob))

    def test_setting_is_kept_after_logging_out_and_in(self):
        self.client.post(reverse("reminder_settings"), {"enabled": "on"})
        self.client.logout()
        self.client.login(username="alice@example.com", password=PASSWORD)
        response = self.client.get(reverse("reminder_settings"))
        self.assertContains(response, 'checked')
        self.assertContains(self.client.get(reverse("today")), "Reminders: on")

    # --- pages ---

    def test_pages_load_the_reminder_poller_only_when_logged_in(self):
        self.assertContains(self.client.get(reverse("home")), reverse("reminders_due"))
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("login")), reverse("reminders_due"))
        self.assertNotContains(self.client.get(f"/{settings.ABTEST_HASH}/"), reverse("reminders_due"))

    @mock.patch.dict("os.environ", {"SEED_ADMIN_PASSWORD": "a-pw-123456", "SEED_MEMBER_PASSWORD": "m-pw-123456"})
    def test_seed_turns_reminders_on_for_the_demo_account_once(self):
        call_command("seed", stdout=mock.MagicMock())
        member = get_user_model().objects.get(username="member@example.com")
        self.assertTrue(ReminderSettings.is_enabled(member))
        ReminderSettings.objects.filter(user=member).update(enabled=False)  # a tester turned them off
        call_command("seed", stdout=mock.MagicMock())
        self.assertFalse(ReminderSettings.is_enabled(member))
