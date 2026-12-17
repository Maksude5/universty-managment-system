from functools import wraps

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse


def get_dashboard_url_for_user(user) -> str:
    """Return the landing route matching the user's role."""
    if not user.is_authenticated:
        return settings.LOGIN_URL
    if user.is_admin_role:
        return reverse('admin_enrollment_approvals')
    if user.is_academic:
        return reverse('staff_dashboard')
    if user.is_student:
        return reverse('student_dashboard')
    return settings.LOGIN_URL


def role_required(allowed_roles):
    """
    Restrict view access to users matching one of allowed_roles.
    Unauthenticated users are redirected to /login/; wrong-role users receive 403 Forbidden.
    """
    if isinstance(allowed_roles, str):
        allowed_roles = [allowed_roles]
    allowed_set = set(allowed_roles)

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                return redirect(f"{settings.LOGIN_URL}?next={request.path}")

            has_role = user.role in allowed_set or (
                'ADMIN' in allowed_set and user.is_admin_role
            )
            if not has_role:
                raise PermissionDenied('Bu sayfaya erişim yetkiniz bulunmamaktadır.')

            if user.role == 'STUDENT' and 'STUDENT' in allowed_set and not hasattr(user, 'student_profile'):
                raise PermissionDenied('Öğrenci profili eksik. Sistem yöneticisine başvurun.')
            if user.role == 'ACADEMIC' and 'ACADEMIC' in allowed_set and not hasattr(user, 'staff_profile'):
                raise PermissionDenied('Akademisyen profili eksik. Sistem yöneticisine başvurun.')
            return view_func(request, *args, **kwargs)

        return _wrapped_view

    return decorator
