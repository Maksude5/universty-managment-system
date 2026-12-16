from django.db.models import Count, Q
from django.shortcuts import redirect, render

from apps.academics.models import AcademicTerm, CourseOffering
from apps.accounts.decorators import get_dashboard_url_for_user, role_required
from apps.enrollment.models import Enrollment
from apps.grades.services import calculate_transcript


def home_redirect_view(request):
    return redirect(get_dashboard_url_for_user(request.user))


@role_required('ADMIN')
def admin_dashboard_view(request):
    active_term = AcademicTerm.objects.filter(is_active=True).first()
    active_offerings = CourseOffering.objects.none()
    approved_count = 0
    remaining_seats = 0
    full_offerings = 0

    if active_term:
        active_offerings = CourseOffering.objects.filter(term=active_term).annotate(
            approved_students=Count(
                'enrollments',
                filter=Q(enrollments__status=Enrollment.Status.APPROVED),
            )
        )
        approved_count = Enrollment.objects.filter(
            offering__term=active_term,
            status=Enrollment.Status.APPROVED,
        ).count()
        offering_capacity = active_offerings.values_list('quota', 'approved_students')
        for quota, students in offering_capacity:
            remaining_seats += max(0, quota - students)
            full_offerings += students >= quota

    context = {
        'active_term': active_term,
        'pending_count': Enrollment.objects.filter(
            status=Enrollment.Status.PENDING,
            offering__term=active_term,
        ).count() if active_term else 0,
        'approved_count': approved_count,
        'offering_count': active_offerings.count(),
        'remaining_seats': remaining_seats,
        'full_offering_count': full_offerings,
    }
    return render(request, 'dashboard/admin_dashboard.html', context)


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

    context = {
        'student_profile': student_profile,
        'active_term': active_term,
        'enrollments': enrollments[:5],
        'transcript_terms': transcript['term_groups'],
        'transcript_gpa': transcript['gpa'],
        'transcript_has_grades': transcript['gpa'] is not None,
        'transcript_course_count': transcript['graded_course_count'],
        'grading_pending_count': Enrollment.objects.filter(
            student=student_profile,
            status=Enrollment.Status.APPROVED,
            grade__isnull=True,
        ).count(),
        'approved_count': enrollments.filter(status=Enrollment.Status.APPROVED).count(),
        'pending_count': enrollments.filter(status=Enrollment.Status.PENDING).count(),
        'rejected_count': enrollments.filter(status=Enrollment.Status.REJECTED).count(),
    }
    return render(request, 'dashboard/student_dashboard.html', context)
