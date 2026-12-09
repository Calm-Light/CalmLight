"""In-app reminders: which of today's doses the user should be reminded about right now."""

from django.utils import timezone

from meds.models import DoseLog, ReminderSettings


def _clock(t):
    return t.strftime("%I:%M %p").lstrip("0")  # "8:00 AM"


def due_reminders(user, now=None):
    """Reminders to show now, earliest dose first.

    A dose is reminded once its reminder time has passed, until the user records it as taken or missed.
    Nothing when reminders are off. Only medications the user takes today (not stopped, not ended, already
    started), so stopped medications never remind.
    """
    if not ReminderSettings.is_enabled(user):
        return []
    now = timezone.localtime(now)
    day = now.date()
    local_now = now.replace(tzinfo=None)
    medications = user.medications.scheduled_on(day).prefetch_related("dose_times")
    recorded = set(DoseLog.objects.filter(medication__in=medications, date=day).values_list("medication_id", "time"))
    due = []
    for med in medications:
        for dose_time in med.dose_times.all():
            if (med.pk, dose_time.time) in recorded or dose_time.remind_at(day) > local_now:
                continue
            due.append((
                (dose_time.time, med.name),
                {
                    # Stable per dose and day, so the browser can remember which reminders were dismissed.
                    "key": f"{day:%Y-%m-%d}|{med.pk}|{dose_time.time:%H:%M}",
                    "name": med.name,
                    "dose": med.dose,
                    "time": _clock(dose_time.time),
                },
            ))
    return [reminder for _, reminder in sorted(due, key=lambda item: item[0])]
