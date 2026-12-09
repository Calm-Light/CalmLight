from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class DoseUnit(models.TextChoices):
    MG = "mg", "mg"
    MCG = "mcg", "mcg"
    G = "g", "g"
    ML = "mL", "mL"
    UNITS = "units", "units"
    TABLET = "tablet", "tablet(s)"
    CAPSULE = "capsule", "capsule(s)"
    PUFF = "puff", "puff(s)"
    DROP = "drop", "drop(s)"


class Route(models.TextChoices):
    ORAL = "oral", "Oral"
    SUBCUTANEOUS = "subcutaneous", "Subcutaneous injection"
    TOPICAL = "topical", "Topical"
    TRANSDERMAL = "transdermal", "Transdermal patch"
    NASAL = "nasal", "Nasal spray"
    OTHER = "other", "Other"


class Frequency(models.IntegerChoices):
    ONCE = 1, "Once daily"
    TWICE = 2, "Twice daily"
    THREE = 3, "Three times daily"


class MealTiming(models.TextChoices):
    NONE = "none", "No meal instructions"
    BEFORE = "before", "Before meals"
    WITH = "with", "With meals"
    AFTER = "after", "After meals"


class MedicationQuerySet(models.QuerySet):
    def active(self, today=None):
        """Medications the user still takes: not stopped, and the end date (if any) not yet passed."""
        today = today or timezone.localdate()
        return self.filter(discontinued_on__isnull=True).filter(Q(end_date__isnull=True) | Q(end_date__gte=today))

    def scheduled_on(self, day):
        """Medications the user takes on `day`: started by then, not stopped, and not past the end date."""
        return self.active(day).filter(start_date__lte=day)

    def past(self, today=None):
        """Stopped medications and ones whose end date has passed (the user's medication history)."""
        today = today or timezone.localdate()
        return self.filter(Q(discontinued_on__isnull=False) | Q(end_date__lt=today))


class Medication(models.Model):
    """One medication a user takes. Entered by the user; the app never prescribes."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="medications")
    name = models.CharField("Generic name", max_length=120)
    dose_amount = models.DecimalField(
        "Dose", max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    dose_unit = models.CharField("Unit", max_length=10, choices=DoseUnit.choices)
    route = models.CharField(max_length=20, choices=Route.choices, default=Route.ORAL)
    times_per_day = models.PositiveSmallIntegerField("How often", choices=Frequency.choices)
    meal_timing = models.CharField(
        "Meal instructions", max_length=10, choices=MealTiming.choices, default=MealTiming.NONE
    )
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True, help_text="Leave empty if there is no end date.")
    discontinued_on = models.DateField(null=True, blank=True, help_text="Set when the user stops taking it.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MedicationQuerySet.as_manager()

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="medication_end_not_before_start",
            ),
            models.CheckConstraint(condition=Q(dose_amount__gt=0), name="medication_dose_positive"),
        ]

    def __str__(self):
        return f"{self.name} {self.dose}"

    @property
    def dose(self):
        """e.g. "500 mg" or "1.5 tablet(s)"."""
        if self.dose_amount is None:
            return ""
        return f"{self.dose_amount.normalize():f} {self.get_dose_unit_display()}"

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be earlier than the start date."})

    def discontinue(self, today=None):
        """Stop taking it today. It moves to the user's past medications; the planned end date is kept."""
        self.discontinued_on = today or timezone.localdate()
        self.save(update_fields=["discontinued_on", "updated_at"])

    def resume(self):
        """Undo a stop. The end date was never changed, so nothing else needs restoring."""
        self.discontinued_on = None
        self.save(update_fields=["discontinued_on", "updated_at"])

    @property
    def has_ended(self):
        return self.end_date is not None and self.end_date < timezone.localdate()

    def set_dose_times(self, times):
        """Make this medication's times of day exactly `times` (a list of datetime.time).

        Rows are kept and moved rather than deleted, so a dose's reminder setting survives an edit: times that
        stay keep their row, and changed times take over the old rows in order (8:00 -> 8:30 keeps 8:00's
        reminder). Only extra rows are deleted, and only extra times get a new row.
        """
        times = set(times)
        old_rows = list(self.dose_times.exclude(time__in=times).order_by("time"))
        new_times = sorted(times - set(self.dose_times.values_list("time", flat=True)))
        for row, new_time in zip(old_rows, new_times, strict=False):
            row.time = new_time
            row.save(update_fields=["time"])
        DoseTime.objects.filter(pk__in=[row.pk for row in old_rows[len(new_times):]]).delete()
        DoseTime.objects.bulk_create(DoseTime(medication=self, time=t) for t in new_times[len(old_rows):])


class ReminderOffset(models.IntegerChoices):
    """When to show the reminder for a dose, in minutes before the dose time."""

    AT_TIME = 0, "At the dose time"
    MIN_5 = 5, "5 minutes before"
    MIN_10 = 10, "10 minutes before"
    MIN_15 = 15, "15 minutes before"
    MIN_30 = 30, "30 minutes before"
    MIN_60 = 60, "1 hour before"


class DoseTime(models.Model):
    """A time of day the user takes a medication, entered by the user. The app never picks the times."""

    medication = models.ForeignKey(Medication, on_delete=models.CASCADE, related_name="dose_times")
    time = models.TimeField()
    remind_minutes_before = models.PositiveSmallIntegerField(
        "Remind me", choices=ReminderOffset.choices, default=ReminderOffset.AT_TIME
    )

    class Meta:
        ordering = ["time"]
        constraints = [models.UniqueConstraint(fields=["medication", "time"], name="dose_time_unique_per_medication")]

    def __str__(self):
        return f"{self.medication.name} at {self.time:%H:%M}"

    def remind_at(self, day):
        """When the reminder for this dose on `day` is due (local time, no time zone).

        A dose just after midnight with a reminder "1 hour before" is reminded at midnight, not on the day before.
        """
        dose_at = datetime.combine(day, self.time)
        return max(dose_at - timedelta(minutes=self.remind_minutes_before), datetime.combine(day, datetime.min.time()))


class ReminderSettings(models.Model):
    """Whether the user wants in-app reminders. Off until the user turns it on."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reminder_settings")
    enabled = models.BooleanField("Show reminders while MedTrack is open", default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "reminder settings"

    def __str__(self):
        return f"Reminders for {self.user}: {'on' if self.enabled else 'off'}"

    @classmethod
    def is_enabled(cls, user):
        return cls.objects.filter(user=user, enabled=True).exists()


class AIRequest(models.Model):
    """One call to the LLM, used for the per-user daily limit."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_requests")
    feature = models.CharField(max_length=30)
    succeeded = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.feature} by {self.user} at {self.created_at:%Y-%m-%d %H:%M}"

    @classmethod
    def used_today(cls, user):
        from django.utils import timezone

        start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        return cls.objects.filter(user=user, created_at__gte=start).count()


class DoseStatus(models.TextChoices):
    TAKEN = "taken", "Taken"
    MISSED = "missed", "Missed"


class DoseLog(models.Model):
    """What the user recorded for one scheduled dose: taken or missed. No row means not recorded yet."""

    medication = models.ForeignKey(Medication, on_delete=models.CASCADE, related_name="dose_logs")
    date = models.DateField()
    # A copy of the scheduled time, so the record stays the same if the user later changes the medication's times.
    time = models.TimeField()
    dose = models.CharField(max_length=40, help_text='The dose when it was recorded, e.g. "500 mg".')
    status = models.CharField(max_length=10, choices=DoseStatus.choices)
    recorded_at = models.DateTimeField(auto_now=True, help_text="When the user last set the status.")

    class Meta:
        ordering = ["-date", "-time"]
        constraints = [
            models.UniqueConstraint(fields=["medication", "date", "time"], name="dose_log_one_per_scheduled_dose"),
        ]

    def __str__(self):
        return f"{self.medication.name} {self.date} {self.time:%H:%M}: {self.status}"
