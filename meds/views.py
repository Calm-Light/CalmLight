from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from meds import ai
from meds.forms import TIME_FIELDS, LabelTextForm, MedicationForm
from meds.models import AIRequest, Medication


@login_required
def home(request):
    """The user's own medication list."""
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
    doses, without_times = [], []
    for med in medications:
        times = list(med.dose_times.all())
        if not times:
            without_times.append(med)  # added before times existed; we don't guess them
        doses.extend({"time": t.time, "medication": med} for t in times)
    doses.sort(key=lambda d: (d["time"], d["medication"].name))
    return render(request, "meds/today.html", {"day": day, "doses": doses, "without_times": without_times})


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
        medication = form.save(commit=False)
        medication.user = request.user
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
