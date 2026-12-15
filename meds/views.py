from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from meds import ai
from meds.forms import TIME_FIELDS, DoseStatusForm, HistoryFilterForm, LabelTextForm, MedicationForm, ReminderForm
from meds.models import AIRequest, DoseLog, DoseStatus, DoseTime, Medication, ReminderSettings
from meds.reminders import due_reminders


def home(request):
    """Logged in: the user's own medication list. Logged out: the page that explains what MedTrack is."""
    if not request.user.is_authenticated:
        return render(request, "meds/landing.html")
    medications = request.user.medications
    context = {
        "medications": medications.active().prefetch_related("dose_times"),
        "past_medications": medications.past().prefetch_related("dose_times"),
    }
    return render(request, "meds/home.html", context)


@login_required
def today(request):
    """Today's schedule: one entry per dose time of each medication the user takes today, earliest first."""
    day = timezone.localdate()
    medications = request.user.medications.scheduled_on(day).prefetch_related("dose_times")
    logs = {(log.medication_id, log.time): log for log in DoseLog.objects.filter(medication__in=medications, date=day)}
    doses, without_times = [], []
    for med in medications:
        times = list(med.dose_times.all())
        if not times:
            without_times.append(med)  # added before times existed; we don't guess them
        doses.extend({"time": t.time, "medication": med, "log": logs.get((med.pk, t.time))} for t in times)
    doses.sort(key=lambda d: (d["time"], d["medication"].name))
    taken = sum(1 for d in doses if d["log"] and d["log"].status == DoseStatus.TAKEN)
    missed = sum(1 for d in doses if d["log"] and d["log"].status == DoseStatus.MISSED)
    context = {
        "day": day,
        "doses": doses,
        "progress": {
            "taken": taken,
            "missed": missed,
            "recorded": taken + missed,
            "left": len(doses) - taken - missed,
            "percent": round(100 * (taken + missed) / len(doses)) if doses else 0,
        },
        "without_times": without_times,
        "reminders_on": ReminderSettings.is_enabled(request.user),
    }
    return render(request, "meds/today.html", context)


@login_required
@require_POST
def dose_record(request):
    """Mark one of today's doses as taken or missed. Posting again with the other status corrects it."""
    form = DoseStatusForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Invalid dose.")
    day = timezone.localdate()
    if form.cleaned_data["date"] != day:
        # The page was opened on an earlier day (e.g. left open past midnight). Don't record it on the wrong day.
        messages.warning(request, "That page was from an earlier day, so nothing was saved. Here is today's schedule.")
        return redirect("today")
    medication = get_object_or_404(
        request.user.medications.scheduled_on(day), pk=form.cleaned_data["medication"]
    )  # only the user's own medications that are scheduled today
    dose_time = form.cleaned_data["time"]
    if not medication.dose_times.filter(time=dose_time).exists():
        raise Http404("No such dose today.")
    log, _ = DoseLog.objects.update_or_create(
        medication=medication,
        date=day,
        time=dose_time,
        defaults={"status": form.cleaned_data["status"], "dose": medication.dose},
    )
    shown_time = dose_time.strftime("%I:%M %p").lstrip("0")  # "8:00 AM"
    messages.success(request, f"Marked {medication.name} ({shown_time}) as {log.get_status_display().lower()}.")
    return redirect("today")


@login_required
def history(request):
    """Recorded doses (taken / missed), newest first, with optional medication and date filters."""
    form = HistoryFilterForm(request.GET or None, user=request.user)
    logs = DoseLog.objects.filter(medication__user=request.user).select_related("medication")
    if form.is_valid():
        if form.cleaned_data["medication"]:
            logs = logs.filter(medication=form.cleaned_data["medication"])
        if form.cleaned_data["date_from"]:
            logs = logs.filter(date__gte=form.cleaned_data["date_from"])
        if form.cleaned_data["date_to"]:
            logs = logs.filter(date__lte=form.cleaned_data["date_to"])
    elif form.is_bound:
        logs = logs.none()  # show the error instead of an unfiltered list
    page = Paginator(logs.order_by("-date", "-time", "medication__name"), 50).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "meds/history.html", {"form": form, "page": page, "query": query.urlencode()})


def _own_medication(request, pk):
    """Only the owner can see or change a medication; anyone else gets a 404."""
    return get_object_or_404(Medication, pk=pk, user=request.user)


def _render_add(request, form, label_form=None, **extra):
    context = {
        "form": form,
        "time_fields": TIME_FIELDS,
        "label_form": label_form or LabelTextForm(),
        "ai_left": max(settings.AI_DAILY_LIMIT - AIRequest.used_today(request.user), 0),
        **extra,
    }
    return render(request, "meds/medication_form.html", context)


@login_required
def medication_add(request):
    form = MedicationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # Warn about a possible duplicate (same name, ignoring case and extra spaces, still being taken).
        # The user decides: add it anyway or cancel. Nothing is merged or deleted.
        duplicates = request.user.medications.active().filter(name__iexact=form.cleaned_data["name"])
        # The confirm button carries the name it was shown for, so changing the name re-checks it.
        confirmed = request.POST.get("confirm_duplicate", "").casefold() == form.cleaned_data["name"].casefold()
        if duplicates and not confirmed:
            return _render_add(request, form, duplicates=duplicates.prefetch_related("dose_times"))
        medication = form.save(commit=False)
        medication.user = request.user
        with transaction.atomic():
            medication.save()
            form.save_dose_times(medication)
        messages.success(request, f"Added {medication.name}.")
        return redirect("home")
    return _render_add(request, form)


@login_required
@require_POST
def medication_fill(request):
    """Smart add: the AI reads pasted label text and pre-fills the form. Nothing is saved here."""
    label_form = LabelTextForm(request.POST)
    if not label_form.is_valid():
        return _render_add(request, MedicationForm(), label_form)

    if AIRequest.used_today(request.user) >= settings.AI_DAILY_LIMIT:
        messages.error(request, "You've reached today's limit for AI fill. Please fill in the form yourself.")
        return _render_add(request, MedicationForm(), label_form)

    usage = AIRequest.objects.create(user=request.user, feature="smart_add")
    try:
        fields, missing = ai.parse_label(label_form.cleaned_data["label_text"])
    except ai.AIUnavailable:
        messages.error(request, "AI fill isn't available right now. Please fill in the form yourself.")
        return _render_add(request, MedicationForm(), label_form)
    usage.succeeded = True
    usage.save(update_fields=["succeeded"])

    if not fields:
        messages.warning(
            request, "The AI couldn't find medication details in that text. Please fill in the form yourself."
        )
        return _render_add(request, MedicationForm(), label_form)

    messages.info(request, "The AI filled in the form. Check every field before you save. It can make mistakes.")
    # Labels say how often ("twice daily"), not the clock times, so the user always fills those in.
    to_fill = [m for m in missing if m not in ai.FIELDS_WITH_DEFAULT] + ["dose times"]
    to_check = [m for m in missing if m in ai.FIELDS_WITH_DEFAULT]
    return _render_add(
        request, MedicationForm(initial=fields), label_form, ai_missing=to_fill, ai_check=to_check, ai_filled=True
    )


@login_required
def medication_edit(request, pk):
    medication = _own_medication(request, pk)
    original_name = medication.name  # form validation writes the posted values onto the instance
    form = MedicationForm(request.POST or None, instance=medication)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            form.save_dose_times(medication)
        messages.success(request, f"Saved changes to {medication.name}.")
        return redirect("home")
    context = {"form": form, "time_fields": TIME_FIELDS, "medication": medication, "editing_name": original_name}
    return render(request, "meds/medication_form.html", context)


@login_required
def medication_stop(request, pk):
    medication = _own_medication(request, pk)
    if request.method == "POST":
        medication.discontinue()
        messages.success(request, f"Stopped {medication.name}. You can find it under Past medications.")
        return redirect("home")
    return render(request, "meds/medication_confirm.html", {"medication": medication, "action": "stop"})


@login_required
@require_POST
def medication_resume(request, pk):
    medication = _own_medication(request, pk)
    medication.resume()
    if medication.has_ended:
        messages.warning(
            request,
            f"Restarted {medication.name}, but its end date ({medication.end_date:%b} {medication.end_date.day}) "
            "has passed, so it stays under Past medications. Edit it to change the end date.",
        )
    else:
        messages.success(request, f"Restarted {medication.name}.")
    return redirect("home")


@login_required
def medication_delete(request, pk):
    medication = _own_medication(request, pk)
    if request.method == "POST":
        name = medication.name
        medication.delete()
        messages.success(request, f"Deleted {name}.")
        return redirect("home")
    return render(request, "meds/medication_confirm.html", {"medication": medication, "action": "delete"})


@login_required
def reminder_settings(request):
    """Turn in-app reminders on or off and choose, per dose time, how early to be reminded."""
    enabled = ReminderSettings.is_enabled(request.user)
    # Only the user's own medications that are still being taken; stopped ones never remind.
    dose_times = (
        DoseTime.objects.filter(medication__in=request.user.medications.active())
        .select_related("medication")
        .order_by("time", "medication__name")
    )
    form = ReminderForm(request.POST or None, dose_times=dose_times, initial={"enabled": enabled})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():  # all or nothing
            enabled = form.cleaned_data["enabled"]
            ReminderSettings.objects.update_or_create(user=request.user, defaults={"enabled": enabled})
            for dose_time in form.dose_times:
                dose_time.remind_minutes_before = form.cleaned_data[form.field_name(dose_time)]
            DoseTime.objects.bulk_update(form.dose_times, ["remind_minutes_before"])
        state = "on" if enabled else "off"
        messages.success(request, f"Saved. Reminders are {state}.")
        return redirect("reminder_settings")
    return render(request, "meds/reminders.html", {"form": form, "reminders_on": enabled})


@login_required
def reminders_due(request):
    """JSON for the reminder pop-ups: the doses to remind about now. Polled by every page while it is open."""
    return JsonResponse(
        {"enabled": ReminderSettings.is_enabled(request.user), "reminders": due_reminders(request.user)}
    )
