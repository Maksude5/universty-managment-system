from django.db.models import Count, Q
from django.shortcuts import redirect, render

from apps.academics.models import AcademicTerm, CourseOffering
from apps.accounts.decorators import get_dashboard_url_for_user, role_required
from apps.enrollment.models import Enrollment
from apps.grades.models import GradeChangeRequest
from apps.grades.services import calculate_transcript, get_student_ects_policy


def home_redirect_view(request):
    return redirect(get_dashboard_url_for_user(request.user))


@role_required('ADMIN')
def admin_dashboard_view(request):
    return redirect('admin_enrollment_approvals')


@role_required('ACADEMIC')
def staff_dashboard_view(request):
    active_term = AcademicTerm.objects.filter(is_active=True).first()
    offerings = CourseOffering.objects.none()
    approved_count = 0
    session_count = 0

    if active_term:
        offerings = (
            CourseOffering.objects.filter(
                instructor=request.user.staff_profile,
                term=active_term,
            )
            .select_related('course', 'term')
            .annotate(
                approved_students=Count(
                    'enrollments',
                    filter=Q(enrollments__status=Enrollment.Status.APPROVED),
                    distinct=True,
                ),
                session_total=Count('sessions', distinct=True),
            )
            .order_by('course__code')
        )
        approved_count = Enrollment.objects.filter(
            offering__instructor=request.user.staff_profile,
            offering__term=active_term,
            status=Enrollment.Status.APPROVED,
        ).count()
        session_count = sum(offerings.values_list('session_total', flat=True))

    context = {
        'active_term': active_term,
        'offerings': offerings,
        'offering_count': offerings.count(),
        'approved_count': approved_count,
        'session_count': session_count,
        'pending_change_requests_count': GradeChangeRequest.objects.filter(
            requested_by=request.user.staff_profile,
            status=GradeChangeRequest.Status.PENDING,
        ).count(),
    }
    return render(request, 'dashboard/staff_dashboard.html', context)


@role_required('STUDENT')
def student_dashboard_view(request):
    student_profile = request.user.student_profile
    active_term = AcademicTerm.objects.filter(is_active=True).first()
    enrollments = Enrollment.objects.none()

    if active_term:
        enrollments = (
            Enrollment.objects.filter(
                student=student_profile,
                offering__term=active_term,
            )
            .select_related('offering__course', 'offering__term')
            .order_by('-created_at')
        )

    transcript_enrollments = (
        Enrollment.objects.filter(
            student=student_profile,
            status=Enrollment.Status.APPROVED,
        )
        .select_related('offering__course', 'offering__term', 'grade')
        .order_by('offering__term__start_date', 'offering__term__name', 'offering__course__code')
    )
    transcript = calculate_transcript(transcript_enrollments)
    ects_policy = get_student_ects_policy(student_profile, active_term)

    context = {
        'student_profile': student_profile,
        'active_term': active_term,
        'enrollments': enrollments[:5],
        'ects_policy': ects_policy,
        'transcript_terms': transcript['term_groups'],
        'transcript_gpa': transcript['gpa'],
        'transcript_has_grades': transcript['gpa'] is not None,
        'transcript_course_count': transcript['graded_course_count'],
        'academic_standing': transcript['academic_standing'],
        'academic_standing_badge': transcript['academic_standing_badge'],
        'grading_pending_count': Enrollment.objects.filter(
            student=student_profile,
            status=Enrollment.Status.APPROVED,
        )
        .filter(Q(grade__isnull=True) | Q(grade__letter=''))
        .count(),
        'approved_count': enrollments.filter(status=Enrollment.Status.APPROVED).count(),
        'pending_count': enrollments.filter(status=Enrollment.Status.PENDING).count(),
        'rejected_count': enrollments.filter(status=Enrollment.Status.REJECTED).count(),
    }
    return render(request, 'dashboard/student_dashboard.html', context)
