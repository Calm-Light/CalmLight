from django import forms
from django.utils import timezone

from accounts.forms import BootstrapMixin
from meds.models import DoseStatus, Medication, ReminderOffset


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


TIME_FIELDS = ["time_1", "time_2", "time_3"]  # one per dose; times_per_day is at most 3


class MedicationForm(BootstrapMixin, forms.ModelForm):
    # The user enters the times (from their prescription or routine); the app never guesses them.
    time_1 = forms.TimeField(label="Time of dose 1", required=False, widget=forms.TimeInput(attrs={"type": "time"}))
    time_2 = forms.TimeField(label="Time of dose 2", required=False, widget=forms.TimeInput(attrs={"type": "time"}))
    time_3 = forms.TimeField(label="Time of dose 3", required=False, widget=forms.TimeInput(attrs={"type": "time"}))

    class Meta:
        model = Medication
        fields = [
            "name",
            "dose_amount",
            "dose_unit",
            "route",
            "times_per_day",
            "meal_timing",
            "start_date",
            "end_date",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. metformin", "autocomplete": "off"}),
            "dose_amount": forms.NumberInput(attrs={"step": "any", "min": "0", "inputmode": "decimal"}),
            "start_date": DateInput(),
            "end_date": DateInput(),
        }
        error_messages = {"dose_amount": {"min_value": "Dose must be more than 0."}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound and not self.instance.pk:
            self.initial.setdefault("start_date", timezone.localdate())
        if not self.is_bound and self.instance.pk:
            for name, dose_time in zip(TIME_FIELDS, self.instance.dose_times.all(), strict=False):
                self.initial.setdefault(name, dose_time.time.strftime("%H:%M"))
        # Required selects start blank so the user must choose; give the blank option a clear label.
        for name, prompt in (("dose_unit", "Choose a unit"), ("times_per_day", "Choose how often")):
            choices = [c for c in self.fields[name].choices if c[0] != ""]
            self.fields[name].choices = [("", prompt), *choices]

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean(self):
        cleaned = super().clean()
        times_per_day = cleaned.get("times_per_day")
        if not times_per_day:
            return cleaned
        for name in TIME_FIELDS[times_per_day:]:
            cleaned[name] = None  # ignore times left over from a higher "how often"
        for name in TIME_FIELDS[:times_per_day]:
            if cleaned.get(name) is None and name not in self.errors:
                self.add_error(name, "Enter the time you take this dose.")
        times = self.dose_times()
        if len(times) == times_per_day and len(set(times)) < len(times):
            self.add_error(None, "Each dose needs a different time.")
        return cleaned

    def dose_times(self):
        return [self.cleaned_data[n] for n in TIME_FIELDS if self.cleaned_data.get(n) is not None]

    def save_dose_times(self, medication):
        """Call after the medication itself is saved."""
        medication.set_dose_times(self.dose_times())


class LabelTextForm(BootstrapMixin, forms.Form):
    """Smart add: the user pastes the text from a prescription label."""

    label_text = forms.CharField(
        label="Paste the label text",
        max_length=1000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "e.g. Metformin 500 mg tablet. Take 1 tablet by mouth twice daily with meals.",
            }
        ),
        help_text="Don't include your name or other personal details.",
    )


class DoseStatusForm(forms.Form):
    """Taken / Missed buttons on the Today page."""

    medication = forms.IntegerField()
    date = forms.DateField()  # the day the page was showing
    time = forms.TimeField()
    status = forms.ChoiceField(choices=DoseStatus.choices)


class HistoryFilterForm(BootstrapMixin, forms.Form):
    """Filters on the History page. All optional."""

    medication = forms.ModelChoiceField(
        queryset=Medication.objects.none(), required=False, empty_label="All medications"
    )
    date_from = forms.DateField(label="From", required=False, widget=DateInput())
    date_to = forms.DateField(label="To", required=False, widget=DateInput())

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        # Only the user's own medications, including stopped ones.
        self.fields["medication"].queryset = user.medications.all()
        self.fields["medication"].label_from_instance = lambda m: f"{m.name} (stopped)" if m.discontinued_on else m.name

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("date_from"), cleaned.get("date_to")
        if start and end and end < start:
            self.add_error("date_to", "The end of the range can't be before the start.")
        return cleaned


class ReminderForm(BootstrapMixin, forms.Form):
    """Turn reminders on or off, and choose when to be reminded for each dose time."""

    enabled = forms.BooleanField(label="Show reminders while MedTrack is open", required=False)

    def __init__(self, *args, dose_times, **kwargs):
        super().__init__(*args, **kwargs)
        self.dose_times = list(dose_times)
        for dose_time in self.dose_times:
            med = dose_time.medication
            clock = dose_time.time.strftime("%I:%M %p").lstrip("0")  # "8:00 AM"
            field = forms.TypedChoiceField(
                label=f"{med.name} · {med.dose} at {clock}",
                choices=ReminderOffset.choices,
                coerce=int,
                initial=dose_time.remind_minutes_before,
            )
            field.widget.attrs["class"] = "form-select"
            self.fields[self.field_name(dose_time)] = field
        self.fields["enabled"].widget.attrs["class"] = "form-check-input"
        self.fields["enabled"].widget.attrs["role"] = "switch"

    @staticmethod
    def field_name(dose_time):
        return f"dose_{dose_time.pk}"

    def dose_fields(self):
        return [self[self.field_name(dose_time)] for dose_time in self.dose_times]
