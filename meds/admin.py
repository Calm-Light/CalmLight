from django.contrib import admin

from meds.models import AIRequest, DoseLog, DoseTime, Medication, ReminderSettings


class DoseTimeInline(admin.TabularInline):
    model = DoseTime
    extra = 0


@admin.register(Medication)
class MedicationAdmin(admin.ModelAdmin):
    inlines = [DoseTimeInline]
    list_display = ("name", "dose", "times_per_day", "user", "start_date", "end_date", "discontinued_on")
    list_filter = ("route", "times_per_day")
    search_fields = ("name", "user__username")


@admin.register(AIRequest)
class AIRequestAdmin(admin.ModelAdmin):
    list_display = ("feature", "user", "succeeded", "created_at")
    list_filter = ("feature", "succeeded")
    readonly_fields = ("user", "feature", "succeeded", "created_at")


@admin.register(DoseLog)
class DoseLogAdmin(admin.ModelAdmin):
    list_display = ("medication", "date", "time", "status", "recorded_at")
    list_filter = ("status", "date")
    search_fields = ("medication__name", "medication__user__username")


@admin.register(ReminderSettings)
class ReminderSettingsAdmin(admin.ModelAdmin):
    list_display = ("user", "enabled", "updated_at")
    list_filter = ("enabled",)
