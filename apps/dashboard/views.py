from django.db.models import Count, Q
from django.shortcuts import redirect, render

from apps.academics.models import AcademicTerm, CourseOffering
from apps.accounts.decorators import get_dashboard_url_for_user, role_required
from apps.accounts.models import User
from apps.dashboard.models import Announcement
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
    student_department = student_profile.resolved_department
    active_term = AcademicTerm.objects.filter(is_active=True).first()
    active_course_ids = []

    if active_term:
        active_course_ids = list(
            Enrollment.objects.filter(
                student=student_profile,
                offering__term=active_term,
                status__in=[Enrollment.Status.PENDING, Enrollment.Status.APPROVED],
            ).values_list('offering__course_id', flat=True)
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

    general_announcements = list(
        Announcement.objects.filter(
            is_active=True,
            category=Announcement.Category.GENERAL,
        )
        .filter(Q(department__isnull=True) | Q(department=student_department))
        .filter(course__isnull=True, target_student__isnull=True)
        .order_by('-created_at')[:10]
    )
    course_announcements = list(
        Announcement.objects.filter(
            is_active=True,
            category=Announcement.Category.COURSE,
            course_id__in=active_course_ids,
        )
        .filter(target_student__isnull=True)
        .filter(Q(department__isnull=True) | Q(department=student_department))
        .select_related('course')
        .order_by('-created_at')[:10]
    ) if active_course_ids else []
    personal_announcements = list(
        Announcement.objects.filter(
            is_active=True,
            category=Announcement.Category.PERSONAL,
            target_student=student_profile,
            course__isnull=True,
            department__isnull=True,
        ).order_by('-created_at')[:10]
    )

    recall_notice = ects_policy['registration'] if ects_policy['is_reopened'] else None
    personal_count = len(personal_announcements) + (1 if recall_notice else 0)
    general_count = len(general_announcements)
    course_count = len(course_announcements)

    first = (student_profile.user.first_name or '').strip()
    last = (student_profile.user.last_name or '').strip()
    initials = (
        f"{first[:1]}{last[:1]}".upper()
        if (first or last)
        else student_profile.user.username[:2].upper()
    )

    department_admin = (
        User.objects.filter(role=User.Role.ADMIN, department=student_department, is_active=True)
        .order_by('id')
        .first()
        if student_department
        else None
    )

    context = {
        'student_profile': student_profile,
        'student_department': student_department,
        'department_admin': department_admin,
        'student_initials': initials,
        'active_term': active_term,
        'ects_policy': ects_policy,
        'transcript_terms': transcript['term_groups'],
        'transcript_gpa': transcript['gpa'],
        'transcript_has_grades': transcript['gpa'] is not None,
        'transcript_course_count': transcript['graded_course_count'],
        'academic_standing': transcript['academic_standing'],
        'academic_standing_badge': transcript['academic_standing_badge'],
        'recall_notice': recall_notice,
        'personal_announcements': personal_announcements,
        'general_announcements': general_announcements,
        'course_announcements': course_announcements,
        'personal_announcements_count': personal_count,
        'general_announcements_count': general_count,
        'course_announcements_count': course_count,
        'total_announcements_count': personal_count + general_count + course_count,
    }
    return render(request, 'dashboard/student_dashboard.html', context)
