from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseRedirect
from django.utils.decorators import method_decorator
from django.utils.html import escape
from django.views.decorators.debug import sensitive_post_parameters
from django.contrib.admin.utils import unquote

from .models import AcademicStaffProfile, StudentProfile, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    change_user_password_template = 'admin/auth/user/change_password.html'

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

    @method_decorator(sensitive_post_parameters())
    def user_change_password(self, request, id, form_url=''):
        target_user = self.get_object(request, unquote(id))
        if not self.has_change_permission(request, target_user):
            raise PermissionDenied
        if target_user is None:
            raise Http404(
                f'{self.opts.verbose_name} kaydı {escape(id)} anahtarıyla bulunamadı.'
            )

        if request.method == 'POST':
            current_password = request.POST.get('current_password', '')
            if not request.user.check_password(current_password):
                messages.error(request, 'Devam etmek için kendi mevcut şifrenizi doğru girin.')
                return HttpResponseRedirect(request.path)

        return super().user_change_password(request, id, form_url)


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
