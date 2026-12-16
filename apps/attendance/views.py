from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render

from apps.academics.models import CourseOffering
from apps.accounts.decorators import role_required
from apps.attendance.models import AttendanceRecord, AttendanceSession
from apps.enrollment.models import Enrollment


@role_required(['ACADEMIC'])
def staff_attendance_entry_view(request, offering_id: int):
    staff_profile = request.user.staff_profile
    offering = get_object_or_404(
        CourseOffering.objects.select_related('course', 'term', 'instructor'),
        id=offering_id,
    )
    if offering.instructor_id != staff_profile.id:
        raise PermissionDenied('Yalnızca kendi verdiğiniz derslerin yoklamasını alabilirsiniz.')
    if not offering.term.is_active:
        raise PermissionDenied('Bu ders pasif bir döneme ait olduğu için yoklama girişi yapılamaz.')

    approved_enrollments = (
        Enrollment.objects.filter(offering=offering, status=Enrollment.Status.APPROVED)
        .select_related('student__user')
        .order_by('student__student_number')
    )
    existing_sessions = AttendanceSession.objects.filter(offering=offering).order_by('sequence')

    if request.method == 'POST':
        session_date_str = request.POST.get('session_date', '').strip()
        sequence_str = request.POST.get('sequence', '').strip()

        try:
            session_date = date.fromisoformat(session_date_str)
            sequence = int(sequence_str)
            if sequence < 1:
                raise ValueError('Hafta sırası en az 1 olmalıdır.')
        except ValueError:
            messages.error(request, 'Lütfen geçerli bir tarih ve pozitif hafta sırası girin.')
            return redirect('staff_attendance_entry', offering_id=offering.id)

        session_obj, _ = AttendanceSession.objects.update_or_create(
            offering=offering,
            sequence=sequence,
            defaults={'session_date': session_date},
        )

        valid_statuses = {choice[0] for choice in AttendanceRecord.Status.choices}
        saved_count = 0
        for enrollment in approved_enrollments:
            status_val = request.POST.get(
                f'status_{enrollment.student_id}',
                AttendanceRecord.Status.PRESENT,
            )
            if status_val not in valid_statuses:
                status_val = AttendanceRecord.Status.PRESENT
            AttendanceRecord.objects.update_or_create(
                session=session_obj,
                student=enrollment.student,
                defaults={'status': status_val},
            )
            saved_count += 1

        messages.success(
            request,
            f"Hafta {sequence} ({session_date}) yoklaması {saved_count} öğrenci için kaydedildi.",
        )
        return redirect(f"{request.path}?sequence={sequence}")

    selected_sequence = request.GET.get('sequence')
    selected_session = None
    existing_records_map = {}
    if selected_sequence:
        try:
            selected_session = existing_sessions.filter(sequence=int(selected_sequence)).first()
            if selected_session:
                existing_records_map = {
                    rec.student_id: rec.status
                    for rec in AttendanceRecord.objects.filter(session=selected_session)
                }
        except ValueError:
            selected_session = None

    next_sequence = (existing_sessions.last().sequence + 1) if existing_sessions.exists() else 1
    default_sequence = selected_session.sequence if selected_session else next_sequence
    default_date = (
        selected_session.session_date.isoformat()
        if selected_session
        else date.today().isoformat()
    )

    student_rows = [
        {
            'enrollment': enr,
            'current_status': existing_records_map.get(
                enr.student_id, AttendanceRecord.Status.PRESENT
            ),
        }
        for enr in approved_enrollments
    ]

    return render(
        request,
        'staff/attendance_entry.html',
        {
            'offering': offering,
            'student_rows': student_rows,
            'existing_sessions': existing_sessions,
            'default_sequence': default_sequence,
            'default_date': default_date,
            'status_choices': AttendanceRecord.Status.choices,
        },
    )
