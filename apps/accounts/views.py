from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from apps.academics.models import Department
from apps.accounts.decorators import get_dashboard_url_for_user
from apps.accounts.models import StudentProfile, User


def _resolve_login_username(identifier: str) -> str:
    """
    Resolve a login identifier (username, university email, or student number)
    to the matching Django User.username.
    """
    if not identifier:
        return ''

    by_username = User.objects.filter(username__iexact=identifier).first()
    if by_username is not None:
        return by_username.username

    if '@' in identifier:
        by_email = User.objects.filter(email__iexact=identifier).first()
        if by_email is not None:
            return by_email.username
        # Also allow <student_number>@<domain> when the user's email matches their student number
        local_part = identifier.split('@', 1)[0].strip()
        if local_part.isdigit():
            profile = (
                StudentProfile.objects.select_related('user')
                .filter(student_number=local_part)
                .first()
            )
            if profile is not None and profile.user.email.lower() == identifier.lower():
                return profile.user.username

    profile = (
        StudentProfile.objects.select_related('user')
        .filter(student_number=identifier)
        .first()
    )
    if profile is not None:
        return profile.user.username

    return identifier


def _verify_student_department(user: User, identifier: str) -> str | None:
    """
    Verify that a student exists with a valid profile and that their student number's
    department code (e.g. 555 in 2023555064) matches a registered university Department.
    Returns an error message string if invalid, or None if valid.
    """
    if not user.is_student:
        return None

    try:
        profile = user.student_profile
    except StudentProfile.DoesNotExist:
        return 'Öğrenci profiliniz sistemde kayıtlı değil. Lütfen Öğrenci İşleri ile iletişime geçin.'

    # If logged in with an email whose local-part is a numeric student ID, verify it matches profile
    if '@' in identifier:
        local_part = identifier.split('@', 1)[0].strip()
        if local_part.isdigit() and len(local_part) >= 7 and local_part != profile.student_number:
            return 'E-posta adresindeki öğrenci numarası kayıtlı öğrenci numaranızla eşleşmiyor.'

    dept_code = Department.extract_numeric_code(profile.student_number)
    if dept_code and Department.objects.exclude(numeric_code='').exists():
        matched_dept = Department.objects.filter(numeric_code=dept_code).first()
        if matched_dept is None:
            return (
                f"Öğrenci numaranızdaki bölüm kodu ({dept_code}) sistemde kayıtlı "
                f"herhangi bir bölümle eşleşmiyor. Lütfen Öğrenci İşleri ile iletişime geçin."
            )
        # Keep stored department synchronized with the authoritative department code in student_number
        if profile.department_id != matched_dept.id:
            profile.department = matched_dept
            profile.save(update_fields=['department'])

    return None


def login_view(request):
    if request.user.is_authenticated:
        return redirect(get_dashboard_url_for_user(request.user))

    if request.method == 'POST':
        identifier = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        resolved_username = _resolve_login_username(identifier)
        user = authenticate(request, username=resolved_username, password=password)
        if user is not None:
            dept_error = _verify_student_department(user, identifier)
            if dept_error:
                messages.error(request, dept_error)
            else:
                login(request, user)
                next_url = request.POST.get('next') or request.GET.get('next')
                if next_url and url_has_allowed_host_and_scheme(
                    next_url, allowed_hosts={request.get_host()}
                ):
                    return redirect(next_url)
                return redirect(get_dashboard_url_for_user(user))
        else:
            messages.error(request, 'Öğrenci no / e-posta / kullanıcı adı veya şifre hatalı.')

    return render(
        request,
        'accounts/login.html',
        {'next': request.GET.get('next', '')},
    )


def logout_view(request):
    logout(request)
    return redirect('/login/')
