from django.contrib import admin

from .models import AttendanceRecord, AttendanceSession


@admin.register(AttendanceSession)
class AttendanceSessionAdmin(admin.ModelAdmin):
    list_display = ('offering', 'sequence', 'session_date')
    list_filter = ('offering__term', 'offering__course')
    search_fields = ('offering__course__code',)


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    list_display = ('session', 'student', 'status')
    list_filter = ('status', 'session__offering__course')
    search_fields = ('student__student_number', 'session__offering__course__code')
