from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render

from apps.academics.models import CourseOffering
from apps.accounts.decorators import role_required
from apps.attendance.models import AttendanceRecord, AttendanceSession
from apps.enrollment.models import Enrollment
from apps.grades.models import Grade


@role_required(['ACADEMIC'])
def staff_course_list_view(request):
    staff_profile = request.user.staff_profile
    offerings = (
        CourseOffering.objects.filter(instructor=staff_profile)
        .select_related('course', 'term', 'course__department')
        .order_by('-term__is_active', 'course__code')
    )
    return render(
        request,
        'staff/course_list.html',
        {
            'staff_profile': staff_profile,
            'offerings': offerings,
        },
    )


@role_required(['ACADEMIC'])
def staff_grade_entry_view(request, offering_id: int):
    staff_profile = request.user.staff_profile
    offering = get_object_or_404(
        CourseOffering.objects.select_related('course', 'term', 'instructor'),
        id=offering_id,
    )
    if offering.instructor_id != staff_profile.id:
        raise PermissionDenied('Yalnızca kendi verdiğiniz derslerin notlarını girebilirsiniz.')
    if not offering.term.is_active:
        raise PermissionDenied('Bu ders pasif bir döneme ait olduğu için not girişi yapılamaz.')

    approved_enrollments = (
        Enrollment.objects.filter(offering=offering, status=Enrollment.Status.APPROVED)
        .select_related('student__user', 'grade')
        .order_by('student__student_number')
    )

    if request.method == 'POST':
        updated_count = 0
        errors = []
        for enrollment in approved_enrollments:
            raw_score = request.POST.get(f'score_{enrollment.id}', '').strip()
            if raw_score == '':
                continue
            try:
                score = int(raw_score)
            except ValueError:
                errors.append(
                    f"{enrollment.student.student_number} için geçersiz sayısal değer: '{raw_score}'"
                )
                continue

            if score < 0 or score > 100:
                errors.append(
                    f"{enrollment.student.student_number} için not 0-100 arasında olmalıdır (girilen: {score})."
                )
                continue

            grade_obj, _ = Grade.objects.get_or_create(
                enrollment=enrollment,
                defaults={'score': score},
            )
            grade_obj.score = score
            grade_obj.save()
            updated_count += 1

        if errors:
            for err in errors:
                messages.error(request, err)
        if updated_count:
            messages.success(request, f"{updated_count} öğrencinin notu kaydedildi.")

        return redirect('staff_grade_entry', offering_id=offering.id)

    return render(
        request,
        'staff/grade_entry.html',
        {
            'offering': offering,
            'approved_enrollments': approved_enrollments,
        },
    )


@role_required(['STUDENT'])
def student_grades_attendance_view(request):
    student_profile = request.user.student_profile
    approved_enrollments = (
        Enrollment.objects.filter(student=student_profile, status=Enrollment.Status.APPROVED)
        .select_related('offering__course', 'offering__term', 'offering__instructor__user', 'grade')
        .order_by('offering__course__code')
    )

    rows = []
    for enrollment in approved_enrollments:
        sessions = AttendanceSession.objects.filter(offering=enrollment.offering).order_by('sequence')
        total_sessions = sessions.count()
        records_qs = AttendanceRecord.objects.filter(
            session__offering=enrollment.offering,
            student=student_profile,
        ).select_related('session')
        records_by_session = {rec.session_id: rec for rec in records_qs}

        present_count = sum(
            1 for rec in records_qs if rec.status == AttendanceRecord.Status.PRESENT
        )
        absent_count = sum(
            1 for rec in records_qs if rec.status == AttendanceRecord.Status.ABSENT
        )
        excused_count = sum(
            1 for rec in records_qs if rec.status == AttendanceRecord.Status.EXCUSED
        )

        session_details = [
            {
                'session': sess,
                'record': records_by_session.get(sess.id),
            }
            for sess in sessions
        ]

        rows.append(
            {
                'enrollment': enrollment,
                'grade': getattr(enrollment, 'grade', None),
                'total_sessions': total_sessions,
                'present_count': present_count,
                'absent_count': absent_count,
                'excused_count': excused_count,
                'session_details': session_details,
            }
        )

    return render(
        request,
        'student/grades_attendance.html',
        {
            'student_profile': student_profile,
            'rows': rows,
        },
    )
