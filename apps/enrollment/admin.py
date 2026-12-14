from django.contrib import admin

from .models import Enrollment


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ('student', 'offering', 'status', 'created_at')
    list_filter = ('status', 'offering__term', 'offering__course')
    search_fields = ('student__student_number', 'student__user__username', 'offering__course__code')
