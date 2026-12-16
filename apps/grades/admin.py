from django.contrib import admin

from .models import Grade, GradeChangeRequest


@admin.register(Grade)
class GradeAdmin(admin.ModelAdmin):
    list_display = (
        'enrollment',
        'midterm_score',
        'midterm_absent',
        'midterm_approved',
        'midterm_edit_unlocked',
        'final_score',
        'final_absent',
        'final_approved',
        'score',
        'letter',
        'is_passed',
    )
    list_filter = (
        'midterm_absent',
        'midterm_approved',
        'midterm_edit_unlocked',
        'final_absent',
        'final_approved',
        'letter',
        'is_passed',
        'enrollment__offering__term',
    )
    search_fields = (
        'enrollment__student__student_number',
        'enrollment__offering__course__code',
    )


@admin.register(GradeChangeRequest)
class GradeChangeRequestAdmin(admin.ModelAdmin):
    list_display = (
        'grade',
        'exam_type',
        'requested_by',
        'current_score',
        'requested_score',
        'status',
        'created_at',
    )
    list_filter = ('status', 'exam_type', 'created_at')
    search_fields = (
        'grade__enrollment__student__student_number',
        'grade__enrollment__offering__course__code',
        'requested_by__user__username',
        'reason',
    )
