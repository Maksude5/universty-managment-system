from django.contrib import admin

from .models import Grade


@admin.register(Grade)
class GradeAdmin(admin.ModelAdmin):
    list_display = ('enrollment', 'score', 'letter', 'is_passed')
    list_filter = ('letter', 'is_passed', 'enrollment__offering__term')
    search_fields = ('enrollment__student__student_number', 'enrollment__offering__course__code')
