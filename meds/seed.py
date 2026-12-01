"""Demo medications for the member grader account. Called by `python manage.py seed`."""

from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone

from meds.models import Medication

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
