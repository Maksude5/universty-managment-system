from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import AcademicStaffProfile, StudentProfile, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = (
        'username',
        'email',
        'first_name',
        'last_name',
        'role',
        'department',
        'is_staff',
        'is_active',
    )
    list_filter = ('role', 'department', 'is_staff', 'is_superuser', 'is_active')
    fieldsets = BaseUserAdmin.fieldsets + (
        ('UMS Rol & Bölüm Bilgisi', {'fields': ('role', 'department')}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        ('UMS Rol & Bölüm Bilgisi', {'fields': ('role', 'department')}),
    )


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = ('student_number', 'user', 'department')
    list_filter = ('department',)
    search_fields = ('student_number', 'user__username', 'user__first_name', 'user__last_name')


@admin.register(AcademicStaffProfile)
class AcademicStaffProfileAdmin(admin.ModelAdmin):
    list_display = ('title', 'user', 'department')
    list_filter = ('department',)
    search_fields = ('title', 'user__username', 'user__first_name', 'user__last_name')
