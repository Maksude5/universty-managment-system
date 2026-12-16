from django.contrib import admin

from .models import Enrollment, TermRegistration


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ('student', 'offering', 'status', 'created_at')
    list_filter = ('status', 'offering__term', 'offering__course')
    search_fields = ('student__student_number', 'student__user__username', 'offering__course__code')


@admin.register(TermRegistration)
class TermRegistrationAdmin(admin.ModelAdmin):
    list_display = ('student', 'term', 'status', 'submitted_at', 'approved_at', 'reopen_until')
    list_filter = ('status', 'term')
    search_fields = ('student__student_number', 'student__user__username', 'admin_note')
