from django.contrib import admin, messages

from .models import AcademicTerm, Course, CourseMeeting, CourseOffering, CoursePrerequisite, Department


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('code', 'numeric_code', 'name', 'faculty_name')
    search_fields = ('code', 'numeric_code', 'name', 'faculty_name')


@admin.register(AcademicTerm)
class AcademicTermAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'registration_start',
        'registration_end',
        'approval_start',
        'approval_end',
        'is_active',
    )
    list_filter = ('is_active',)
    actions = ['make_active_term']

    @admin.action(description='Seçili dönemi aktif dönem yap (diğerlerini pasif yap)')
    def make_active_term(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(
                request,
                'Aynı anda yalnızca bir dönem aktif yapılabilir. Lütfen tek bir dönem seçin.',
                level=messages.ERROR,
            )
            return
        term = queryset.first()
        term.is_active = True
        term.save()
        self.message_user(
            request,
            f'"{term.name}" aktif dönem olarak ayarlandı; diğer tüm dönemler pasif yapıldı.',
            level=messages.SUCCESS,
        )

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.is_active:
            self.message_user(
                request,
                f'"{obj.name}" aktif dönem seçildiği için diğer dönemler pasif yapıldı.',
                level=messages.INFO,
            )


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('code', 'title', 'department', 'course_type', 'credits', 'ects')
    list_filter = ('department', 'course_type')
    search_fields = ('code', 'title')


@admin.register(CoursePrerequisite)
class CoursePrerequisiteAdmin(admin.ModelAdmin):
    list_display = ('course', 'prerequisite_course', 'min_grade')
    search_fields = ('course__code', 'prerequisite_course__code')


class CourseMeetingInline(admin.TabularInline):
    model = CourseMeeting
    extra = 1


@admin.register(CourseOffering)
class CourseOfferingAdmin(admin.ModelAdmin):
    inlines = [CourseMeetingInline]
    list_display = (
        'course',
        'term',
        'instructor',
        'midterm_weight',
        'final_weight',
        'quota',
        'occupied_count',
        'approved_count',
        'remaining_quota',
    )
    list_filter = ('term', 'course__department')
    search_fields = ('course__code', 'course__title', 'instructor__user__username')
