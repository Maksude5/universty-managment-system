from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render

from apps.academics.models import AcademicTerm, CourseOffering
from apps.accounts.decorators import role_required
from apps.enrollment.models import Enrollment
from apps.enrollment.services import EnrollmentService


@role_required(['STUDENT'])
def student_course_select_view(request):
    student_profile = get_object_or_404(
        request.user.student_profile.__class__,
        user=request.user,
    )

    if request.method == 'POST':
        offering_id = request.POST.get('offering_id')
        try:
            offering_id_int = int(offering_id)
        except (TypeError, ValueError):
            messages.error(request, 'Geçersiz ders seçimi.')
            return redirect('student_course_select')

        try:
            enrollment = EnrollmentService.submit_enrollment_request(
                student_profile, offering_id_int
            )
            messages.success(
                request,
                f"{enrollment.offering.course.code} dersi için kayıt başvurunuz alındı (Beklemede).",
            )
        except ValidationError as exc:
            error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
            messages.error(request, error_msg)

        return redirect('student_course_select')

    active_terms = AcademicTerm.objects.filter(is_active=True)
    offerings = (
        CourseOffering.objects.filter(term__is_active=True)
        .select_related('course', 'course__department', 'term', 'instructor__user')
        .prefetch_related('course__prerequisite_rules__prerequisite_course')
        .order_by('course__code')
    )
    student_enrollments = {
        enr.offering_id: enr
        for enr in Enrollment.objects.filter(student=student_profile)
    }
    passed_course_ids = set(
        Enrollment.objects.filter(
            student=student_profile,
            grade__is_passed=True,
        ).values_list('offering__course_id', flat=True)
    )

    offering_rows = []
    for off in offerings:
        prerequisites = [
            rule.prerequisite_course
            for rule in off.course.prerequisite_rules.all()
        ]

        missing_prerequisites = [
            course for course in prerequisites
            if course.id not in passed_course_ids
        ]

        offering_rows.append(
            {
                'offering': off,
                'prerequisites': prerequisites,
                'missing_prerequisites': missing_prerequisites,
                'enrollment': student_enrollments.get(off.id),
            }
        )
    return render(
        request,
        'student/course_select.html',
        {
            'student_profile': student_profile,
            'active_terms': active_terms,
            'offering_rows': offering_rows,
        },
    )


@role_required(['STUDENT'])
def student_my_courses_view(request):
    student_profile = request.user.student_profile
    enrollments = (
        Enrollment.objects.filter(student=student_profile)
        .select_related(
            'offering__course',
            'offering__term',
            'offering__instructor__user',
        )
        .order_by('-created_at')
    )
    return render(
        request,
        'student/my_courses.html',
        {
            'student_profile': student_profile,
            'enrollments': enrollments,
        },
    )


@role_required(['ADMIN'])
def admin_enrollment_approvals_view(request):
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'set_active_term':
            term_id = request.POST.get('term_id')
            try:
                term = AcademicTerm.objects.get(id=int(term_id))
            except (TypeError, ValueError, AcademicTerm.DoesNotExist):
                messages.error(request, 'Geçersiz akademik dönem seçimi.')
            else:
                term.is_active = True
                term.save()
                messages.success(
                    request,
                    f'"{term.name}" aktif dönem olarak ayarlandı; diğer dönemler pasif yapıldı.',
                )
            return redirect('admin_enrollment_approvals')

        enrollment_id = request.POST.get('enrollment_id')
        try:
            enrollment_id_int = int(enrollment_id)
        except (TypeError, ValueError):
            messages.error(request, 'Geçersiz kayıt numarası.')
            return redirect('admin_enrollment_approvals')

        try:
            if action == 'approve':
                enrollment = EnrollmentService.approve_enrollment_request(enrollment_id_int)
                messages.success(
                    request,
                    f"{enrollment.student.student_number} - {enrollment.offering.course.code} başvurusu onaylandı.",
                )
            elif action == 'reject':
                enrollment = EnrollmentService.reject_enrollment_request(enrollment_id_int)
                messages.warning(
                    request,
                    f"{enrollment.student.student_number} - {enrollment.offering.course.code} başvurusu reddedildi.",
                )
            else:
                messages.error(request, 'Geçersiz işlem.')
        except ValidationError as exc:
            error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
            messages.error(request, error_msg)

        return redirect('admin_enrollment_approvals')

    pending_enrollments = (
        Enrollment.objects.filter(status=Enrollment.Status.PENDING)
        .select_related(
            'student__user',
            'student__department',
            'offering__course',
            'offering__term',
            'offering__instructor__user',
        )
        .order_by('created_at')
    )
    recent_enrollments = (
        Enrollment.objects.exclude(status=Enrollment.Status.PENDING)
        .select_related('student__user', 'offering__course', 'offering__term')
        .order_by('-created_at')[:20]
    )

    terms = AcademicTerm.objects.all()
    active_term = AcademicTerm.objects.filter(is_active=True).first()

    return render(
        request,
        'admin_panel/enrollment_approvals.html',
        {
            'terms': terms,
            'active_term': active_term,
            'pending_enrollments': pending_enrollments,
            'recent_enrollments': recent_enrollments,
        },
    )
