"""Demo medications for the member grader account. Called by `python manage.py seed`."""

from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone

from meds.models import DoseLog, Medication, ReminderSettings

DEMO_USER = "member@example.com"

# Fake demo data only.
DEMO_MEDICATIONS = [
    {"name": "metformin", "dose_amount": Decimal("500"), "dose_unit": "mg", "route": "oral",
     "times_per_day": 2, "meal_timing": "with"},
    {"name": "lisinopril", "dose_amount": Decimal("10"), "dose_unit": "mg", "route": "oral",
     "times_per_day": 1, "meal_timing": "none"},
    {"name": "fluticasone", "dose_amount": Decimal("2"), "dose_unit": "puff", "route": "nasal",
     "times_per_day": 1, "meal_timing": "none"},
]

# Times of day for the demo medications (one per dose).
DEMO_TIMES = {
    "metformin": [time(8, 0), time(19, 0)],
    "lisinopril": [time(9, 0)],
    "fluticasone": [time(8, 0)],
    "amoxicillin": [time(8, 0), time(14, 0), time(20, 0)],
}

# Shown under "Past medications": stopped a week ago.
STOPPED_DEMO = {"name": "amoxicillin", "dose_amount": Decimal("500"), "dose_unit": "mg", "route": "oral",
                "times_per_day": 3, "meal_timing": "none"}


def seed(stdout):
    user = get_user_model().objects.get(username=DEMO_USER)
    start = timezone.localdate() - timedelta(days=14)
    # exists() + create, not get_or_create: a tester may have added a second medication with the same name,
    # and get_or_create would then raise MultipleObjectsReturned and fail the deploy.
    for data in DEMO_MEDICATIONS:
        if not user.medications.filter(name=data["name"]).exists():
            Medication.objects.create(user=user, **data, start_date=start)
            stdout.write(f"created demo medication {data['name']}")
    today = timezone.localdate()
    # Look for a *stopped* amoxicillin, so one a tester added by hand doesn't stop the demo from being created.
    if not user.medications.filter(name=STOPPED_DEMO["name"], discontinued_on__isnull=False).exists():
        Medication.objects.create(
            user=user, **STOPPED_DEMO, start_date=today - timedelta(days=21), discontinued_on=today - timedelta(days=7)
        )
        stdout.write(f"created stopped demo medication {STOPPED_DEMO['name']}")
    # Demo medications created before dose times existed get their times here. Times a tester set are kept.
    for med in user.medications.filter(name__in=DEMO_TIMES, dose_times__isnull=True):
        times = DEMO_TIMES[med.name]
        if len(times) == med.times_per_day:
            med.set_dose_times(times)
            stdout.write(f"set dose times for demo medication {med.name}")

    # Reminders on for the demo account so graders see them. Only when the account has no setting yet,
    # so a tester who turned them off keeps that choice after the next deploy.
    _, created = ReminderSettings.objects.get_or_create(user=user, defaults={"enabled": True})
    if created:
        stdout.write("turned on reminders for the demo account")

    _seed_history(user, today)


def _seed_history(user, today):
    """A week of taken / missed records for the History page, including the stopped amoxicillin.

    Only for days before today (so Today's buttons start fresh) and only where the medication was taken that day.
    Only for demo medications with no records at all, so it runs once per medication and never adds made-up
    records next to ones a tester recorded.
    """
    medications = user.medications.filter(name__in=DEMO_TIMES, dose_logs__isnull=True).prefetch_related("dose_times")
    for med in medications:
        for days_ago in range(1, 22):
            day = today - timedelta(days=days_ago)
            ended = med.end_date and day > med.end_date
            if day < med.start_date or ended or (med.discontinued_on and day >= med.discontinued_on):
                continue
            if med.discontinued_on is None and days_ago > 7:
                continue  # current medications: last 7 days only
            for i, dose_time in enumerate(med.dose_times.all()):
                status = "missed" if (days_ago + i) % 5 == 0 else "taken"
                DoseLog.objects.get_or_create(
                    medication=med, date=day, time=dose_time.time, defaults={"status": status, "dose": med.dose}
                )
