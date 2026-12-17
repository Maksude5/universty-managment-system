from datetime import datetime, timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.academics.models import AcademicTerm, Course, CourseOffering, Department
from apps.academics.time_service import get_current_time, get_global_time_info
from apps.accounts.decorators import role_required
from apps.accounts.models import StudentProfile
from apps.attendance.models import AttendanceRecord, AttendanceSession
from apps.enrollment.models import Enrollment
from apps.enrollment.schedule import find_conflict, selected_meetings
from apps.enrollment.services import EnrollmentService, NO_RETAKE_LETTERS
from apps.grades.models import FINAL_PASS_THRESHOLD, Grade, GradeChangeRequest
from apps.grades.services import (
    ABSENCE_FAIL_PERCENT,
    calculate_transcript,
    get_student_ects_policy,
)


@role_required(['STUDENT'])
def student_course_select_view(request):
    student_profile = get_object_or_404(
        request.user.student_profile.__class__,
        user=request.user,
    )
    active_term = AcademicTerm.objects.filter(is_active=True).first()

    if request.method == 'POST':
        action = request.POST.get('action', 'enroll')

        if action == 'finalize':
            try:
                EnrollmentService.finalize_term_registration(student_profile, active_term)
                messages.success(
                    request,
                    f"{active_term.name} dönemi ders kaydınız kesinleştirildi (en az 30 AKTS şartı sağlandı).",
                )
            except ValidationError as exc:
                error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
                messages.error(request, error_msg)
            return redirect('student_course_select')

        if action == 'drop':
            enrollment_id = request.POST.get('enrollment_id')
            try:
                course_code = EnrollmentService.drop_enrollment(
                    student_profile, int(enrollment_id)
                )
                messages.info(request, f"{course_code} dersi seçiminizden çıkarıldı.")
            except (TypeError, ValueError):
                messages.error(request, 'Geçersiz kayıt bilgisi.')
            except ValidationError as exc:
                error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
                messages.error(request, error_msg)
            return redirect('student_course_select')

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
    student_department = student_profile.resolved_department
    course_scope = request.GET.get('scope', 'department')

    base_offerings = (
        CourseOffering.objects.filter(term__is_active=True)
        .select_related('course', 'course__department', 'term', 'instructor__user')
        .prefetch_related('course__prerequisite_rules__prerequisite_course', 'meetings')
        .order_by('course__code')
    )
    other_electives_qs = base_offerings.filter(
        course__course_type=Course.CourseType.ELECTIVE
    ).exclude(course__department=student_department)
    other_electives_count = other_electives_qs.count()

    if course_scope == 'electives' and other_electives_count > 0:
        offerings = list(other_electives_qs)
    else:
        course_scope = 'department'
        offerings = list(base_offerings.filter(course__department=student_department))

    student_enrollments = {
        enr.offering_id: enr
        for enr in Enrollment.objects.filter(
            student=student_profile,
            offering__term=active_term,
        )
        .select_related('offering__course', 'offering__term', 'offering__instructor__user', 'grade')
        .prefetch_related('offering__course__prerequisite_rules__prerequisite_course')
    } if active_term else {}

    # Always include already-selected active offerings (even cross-department electives) in selected_rows
    offering_ids_in_scope = {off.id for off in offerings}
    extra_selected_offerings = [
        enr.offering
        for enr in student_enrollments.values()
        if enr.status in (Enrollment.Status.PENDING, Enrollment.Status.APPROVED)
        and enr.offering_id not in offering_ids_in_scope
    ]

    past_grades_by_course = {}
    for g in (
        Grade.objects.filter(enrollment__student=student_profile)
        .exclude(letter='')
        .select_related('enrollment__offering__course')
    ):
        past_grades_by_course[g.enrollment.offering.course_id] = g

    ects_policy = get_student_ects_policy(student_profile, active_term)

    selected_slots = selected_meetings(student_profile, active_term) if active_term else []
    selected_rows = []
    available_rows = []
    for off in offerings + extra_selected_offerings:
        enr = student_enrollments.get(off.id)
        past_grade = past_grades_by_course.get(off.course_id)
        already_passed_high = bool(
            past_grade and past_grade.is_passed and past_grade.letter in NO_RETAKE_LETTERS
        )
        is_retake_failed = bool(past_grade and not past_grade.is_passed)
        is_retake_improve = bool(
            past_grade and past_grade.is_passed and past_grade.letter not in NO_RETAKE_LETTERS
        )
        is_active_selection = bool(
            enr and enr.status in (Enrollment.Status.PENDING, Enrollment.Status.APPROVED)
        )
        would_exceed_ects = (
            not is_active_selection
            and ects_policy['selected_ects'] + off.course.ects > ects_policy['max_ects']
        )

        prereq_rules = list(off.course.prerequisite_rules.all())
        missing_prerequisites = [
            rule.prerequisite_course
            for rule in prereq_rules
            if not EnrollmentService._has_satisfied_prerequisite(student_profile, rule)
        ]

        row = {
            'offering': off,
            'prerequisites': prereq_rules,
            'missing_prerequisites': missing_prerequisites,
            'conflict': find_conflict(off.meetings.all(), selected_slots),
            'enrollment': enr,
            'can_drop': bool(
                enr
                and enr.status == Enrollment.Status.PENDING
                and ects_policy['can_modify']
            ),
            'already_passed_high': already_passed_high,
            'is_retake_failed': is_retake_failed,
            'is_retake_improve': is_retake_improve,
            'past_grade': past_grade,
            'would_exceed_ects': would_exceed_ects,
        }
        if is_active_selection:
            selected_rows.append(row)
        else:
            available_rows.append(row)
    return render(
        request,
        'student/course_select.html',
        {
            'student_profile': student_profile,
            'student_department': student_department,
            'course_scope': course_scope,
            'other_electives_count': other_electives_count,
            'active_term': active_term,
            'active_terms': active_terms,
            'selected_rows': selected_rows,
            'available_rows': available_rows,
            'offering_rows': selected_rows + available_rows,
            'ects_policy': ects_policy,
            'global_time_info': get_global_time_info(),
        },
    )


def _build_course_card(enrollment, student_profile):
    """Build rich rectangular card context for a student's course (grades + full attendance)."""
    offering = enrollment.offering
    grade = getattr(enrollment, 'grade', None)
    sessions = list(
        AttendanceSession.objects.filter(offering=offering).order_by('sequence')
    )
    total_sessions = len(sessions)
    records_qs = AttendanceRecord.objects.filter(
        session__offering=offering,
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
    absence_rate = round((absent_count / total_sessions) * 100) if total_sessions else 0
    session_details = [
        {'session': sess, 'record': records_by_session.get(sess.id)}
        for sess in sessions
    ]

    return {
        'enrollment': enrollment,
        'offering': offering,
        'course': offering.course,
        'grade': grade,
        'total_sessions': total_sessions,
        'present_count': present_count,
        'absent_count': absent_count,
        'excused_count': excused_count,
        'absence_rate': absence_rate,
        'session_details': session_details,
        'is_failed_by_absence': total_sessions > 0 and absence_rate >= ABSENCE_FAIL_PERCENT,
        'can_drop': bool(
            offering.term.is_active
            and enrollment.status == Enrollment.Status.PENDING
        ),
    }


@role_required(['STUDENT'])
def student_my_courses_view(request):
    student_profile = request.user.student_profile
    active_term = AcademicTerm.objects.filter(is_active=True).first()

    if request.method == 'POST' and request.POST.get('action') == 'drop':
        enrollment_id = request.POST.get('enrollment_id')
        try:
            course_code = EnrollmentService.drop_enrollment(
                student_profile, int(enrollment_id)
            )
            messages.info(request, f"{course_code} dersi başvurunuzdan çıkarıldı.")
        except (TypeError, ValueError):
            messages.error(request, 'Geçersiz kayıt bilgisi.')
        except ValidationError as exc:
            error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
            messages.error(request, error_msg)
        return redirect('student_my_courses')

    # List active term first, then terms ordered newest-first
    available_terms = list(
        AcademicTerm.objects.all().order_by('-is_active', '-start_date')
    )

    selected_term = active_term or (available_terms[0] if available_terms else None)
    raw_term_id = request.GET.get('term')
    if raw_term_id:
        try:
            term_id_int = int(raw_term_id)
            matched = next((t for t in available_terms if t.id == term_id_int), None)
            if matched is not None:
                selected_term = matched
        except ValueError:
            pass

    term_enrollments = (
        list(
            Enrollment.objects.filter(
                student=student_profile,
                offering__term=selected_term,
            )
            .select_related(
                'offering__course',
                'offering__term',
                'offering__instructor__user',
                'grade',
            )
            .order_by('offering__course__code')
        )
        if selected_term
        else []
    )

    approved_enrollments = [
        e for e in term_enrollments if e.status == Enrollment.Status.APPROVED
    ]
    approved_cards = [
        _build_course_card(enr, student_profile) for enr in approved_enrollments
    ]
    pending_enrollments = [
        e for e in term_enrollments if e.status == Enrollment.Status.PENDING
    ]
    rejected_enrollments = [
        e for e in term_enrollments if e.status == Enrollment.Status.REJECTED
    ]

    term_transcript = calculate_transcript(approved_enrollments)
    selected_term_gpa = (
        term_transcript['term_groups'][0]['term_gpa']
        if term_transcript['term_groups']
        else None
    )
    ects_policy = get_student_ects_policy(student_profile, selected_term)

    return render(
        request,
        'student/my_courses.html',
        {
            'student_profile': student_profile,
            'active_term': active_term,
            'available_terms': available_terms,
            'selected_term': selected_term,
            'approved_cards': approved_cards,
            'pending_enrollments': pending_enrollments,
            'rejected_enrollments': rejected_enrollments,
            'selected_term_gpa': selected_term_gpa,
            'ects_policy': ects_policy,
            'final_pass_threshold': FINAL_PASS_THRESHOLD,
            'absence_fail_percent': ABSENCE_FAIL_PERCENT,
        },
    )


def _parse_local_datetime(raw_value: str):
    """Parse an HTML datetime-local string into a timezone-aware datetime."""
    val = (raw_value or '').strip()
    if not val:
        return None
    dt = datetime.fromisoformat(val)
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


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

        if action in ('update_schedule', 'quick_open_registration', 'quick_open_approval'):
            active_term = AcademicTerm.objects.filter(is_active=True).first()
            if not active_term:
                messages.error(request, 'Önce aktif bir akademik dönem seçmelisiniz.')
                return redirect('admin_enrollment_approvals')

            phase = active_term.registration_phase
            if (action == 'quick_open_registration' and phase == 'REGISTRATION') or (
                action == 'quick_open_approval' and phase == 'APPROVAL'
            ):
                return redirect('admin_enrollment_approvals')

            now = get_current_time()
            try:
                if action == 'quick_open_registration':
                    active_term.registration_start = now - timedelta(hours=1)
                    active_term.registration_end = now + timedelta(days=5)
                    active_term.approval_start = now + timedelta(days=5)
                    active_term.approval_end = now + timedelta(days=10)
                    active_term.save()
                    messages.success(
                        request,
                        f'"{active_term.name}" için Ders Seçim Dönemi açıldı (5 gün). Onay dönemi seçim bitiminde açılacak.',
                    )
                elif action == 'quick_open_approval':
                    if not active_term.registration_start or active_term.registration_start >= now:
                        active_term.registration_start = now - timedelta(days=5)
                    active_term.registration_end = now - timedelta(minutes=1)
                    active_term.approval_start = now - timedelta(minutes=1)
                    active_term.approval_end = now + timedelta(days=5)
                    active_term.save()
                    messages.success(
                        request,
                        f'"{active_term.name}" için Ders Seçimi kapatıldı ve Yönetici Onay Dönemi açıldı.',
                    )
                else:
                    active_term.registration_start = _parse_local_datetime(
                        request.POST.get('registration_start')
                    )
                    active_term.registration_end = _parse_local_datetime(
                        request.POST.get('registration_end')
                    )
                    active_term.approval_start = _parse_local_datetime(
                        request.POST.get('approval_start')
                    )
                    active_term.approval_end = _parse_local_datetime(
                        request.POST.get('approval_end')
                    )
                    active_term.save()
                    messages.success(request, 'Dönem ders seçim ve onay takvimi güncellendi.')
            except (ValueError, ValidationError) as exc:
                error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
                messages.error(request, error_msg)
            return redirect('admin_enrollment_approvals')

        # Keep direct single-enrollment approve/reject support for backward compatibility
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

    terms = AcademicTerm.objects.all()
    active_term = AcademicTerm.objects.filter(is_active=True).first()
    view_filter = request.GET.get('filter', 'all')

    # Department scoping: a department-assigned admin sees ONLY their own department;
    # a central admin (department=None) can view all departments or filter by ?dept=<id>.
    scoped_department = request.user.department
    departments = list(Department.objects.all())
    selected_department = scoped_department
    if scoped_department is None:
        raw_dept = request.GET.get('dept', '').strip()
        if raw_dept:
            try:
                dept_id = int(raw_dept)
                selected_department = next((d for d in departments if d.id == dept_id), None)
            except ValueError:
                pass

    students_qs = (
        StudentProfile.objects.select_related('user', 'department')
        .order_by('user__first_name', 'user__last_name', 'student_number')
    )
    if selected_department is not None:
        students = [
            s for s in students_qs if s.resolved_department.id == selected_department.id
        ]
    else:
        students = list(students_qs)

    student_summaries = []
    total_pending_students = 0
    total_pending_enrollments = 0

    for stu in students:
        term_qs = (
            Enrollment.objects.filter(student=stu, offering__term=active_term)
            if active_term
            else Enrollment.objects.none()
        )
        pending_cnt = term_qs.filter(status=Enrollment.Status.PENDING).count()
        approved_cnt = term_qs.filter(status=Enrollment.Status.APPROVED).count()
        rejected_cnt = term_qs.filter(status=Enrollment.Status.REJECTED).count()

        if pending_cnt > 0:
            total_pending_students += 1
            total_pending_enrollments += pending_cnt

        policy = get_student_ects_policy(stu, active_term)
        item = {
            'student': stu,
            'pending_count': pending_cnt,
            'approved_count': approved_cnt,
            'rejected_count': rejected_cnt,
            'total_count': pending_cnt + approved_cnt + rejected_cnt,
            'ects_policy': policy,
        }
        if view_filter == 'pending' and pending_cnt == 0:
            continue
        student_summaries.append(item)

    # Sort: students with pending requests first, then by highest pending count, then name
    student_summaries.sort(
        key=lambda x: (
            0 if x['pending_count'] > 0 else 1,
            -x['pending_count'],
            x['student'].user.get_full_name() or x['student'].user.username,
        )
    )

    offering_count = 0
    remaining_seats = 0
    full_offering_count = 0
    approved_enrollments_count = 0
    if active_term:
        offerings_qs = CourseOffering.objects.filter(term=active_term)
        approved_qs = Enrollment.objects.filter(
            offering__term=active_term,
            status=Enrollment.Status.APPROVED,
        )
        if selected_department is not None:
            offerings_qs = offerings_qs.filter(course__department=selected_department)
            approved_qs = approved_qs.filter(student__department=selected_department)

        active_offerings = offerings_qs.annotate(
            occupied_students=Count(
                'enrollments',
                filter=Q(
                    enrollments__status__in=[
                        Enrollment.Status.PENDING,
                        Enrollment.Status.APPROVED,
                    ]
                ),
            )
        )
        offering_count = active_offerings.count()
        for quota, occupied in active_offerings.values_list('quota', 'occupied_students'):
            remaining_seats += max(0, quota - occupied)
            full_offering_count += int(occupied >= quota)
        approved_enrollments_count = approved_qs.count()

    grade_req_qs = GradeChangeRequest.objects.filter(
        status=GradeChangeRequest.Status.PENDING,
    )
    if selected_department is not None:
        grade_req_qs = grade_req_qs.filter(
            grade__enrollment__offering__course__department=selected_department
        )
    pending_grade_requests_count = grade_req_qs.count()

    return render(
        request,
        'admin_panel/enrollment_approvals.html',
        {
            'terms': terms,
            'active_term': active_term,
            'scoped_department': scoped_department,
            'selected_department': selected_department,
            'departments': departments,
            'view_filter': view_filter,
            'student_summaries': student_summaries,
            'total_pending_students': total_pending_students,
            'total_pending_enrollments': total_pending_enrollments,
            'approved_enrollments_count': approved_enrollments_count,
            'offering_count': offering_count,
            'remaining_seats': remaining_seats,
            'full_offering_count': full_offering_count,
            'pending_grade_requests_count': pending_grade_requests_count,
            'global_time_info': get_global_time_info(),
        },
    )


@role_required(['ADMIN'])
def admin_student_enrollments_view(request, student_id: int):
    student = get_object_or_404(
        StudentProfile.objects.select_related('user', 'department'),
        id=student_id,
    )
    if (
        request.user.department_id
        and student.resolved_department.id != request.user.department_id
    ):
        raise PermissionDenied('Yalnızca sorumlu olduğunuz bölümün öğrencilerini yönetebilirsiniz.')
    active_term = AcademicTerm.objects.filter(is_active=True).first()

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'approve_all' and active_term:
            try:
                approved_list = EnrollmentService.approve_student_registration(
                    student, active_term
                )
                codes = ', '.join(enr.offering.course.code for enr in approved_list)
                messages.success(
                    request,
                    f"Öğrencinin tüm dersleri tek seferde onaylandı: {codes}.",
                )
            except ValidationError as exc:
                error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
                messages.error(request, error_msg)
            return redirect('admin_student_enrollments', student_id=student.id)

        if action == 'reopen' and active_term:
            reason = request.POST.get('reason', '').strip()
            revert_approved = request.POST.get('revert_approved') == '1'
            try:
                hours = int(request.POST.get('hours', 24))
            except (TypeError, ValueError):
                hours = 24
            try:
                reg = EnrollmentService.reopen_student_registration(
                    student,
                    active_term,
                    reason=reason,
                    hours=hours,
                    revert_approved=revert_approved,
                )
                until_str = timezone.localtime(reg.reopen_until).strftime('%d.%m.%Y %H:%M')
                messages.warning(
                    request,
                    f"Öğrenci tekrar ders kaydına çağrıldı. {until_str} tarihine kadar "
                    f"ders ekleyip çıkarabilir ve kaydını yeniden kesinleştirebilir.",
                )
            except ValidationError as exc:
                error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
                messages.error(request, error_msg)
            return redirect('admin_student_enrollments', student_id=student.id)

        enrollment_id = request.POST.get('enrollment_id')
        try:
            enrollment_id_int = int(enrollment_id)
        except (TypeError, ValueError):
            messages.error(request, 'Geçersiz kayıt numarası.')
            return redirect('admin_student_enrollments', student_id=student.id)

        if not Enrollment.objects.filter(id=enrollment_id_int, student=student).exists():
            messages.error(request, 'Bu başvuru seçili öğrenciye ait değil.')
            return redirect('admin_student_enrollments', student_id=student.id)

        try:
            if action == 'reject':
                enrollment = EnrollmentService.reject_enrollment_request(enrollment_id_int)
                messages.warning(
                    request,
                    f"{enrollment.offering.course.code} başvurusu reddedildi ve kontenjan serbest bırakıldı.",
                )
            else:
                messages.error(
                    request,
                    'Dersler tek tek değil, "Tüm Dersleri Onayla" ile toplu olarak onaylanmalıdır.',
                )
        except ValidationError as exc:
            error_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
            messages.error(request, error_msg)

        return redirect('admin_student_enrollments', student_id=student.id)

    term_enrollments = (
        Enrollment.objects.filter(student=student, offering__term=active_term)
        .select_related('offering__course', 'offering__term', 'offering__instructor__user', 'grade')
        .order_by('offering__course__code')
        if active_term
        else Enrollment.objects.none()
    )

    pending_enrollments = [e for e in term_enrollments if e.status == Enrollment.Status.PENDING]
    approved_enrollments = [e for e in term_enrollments if e.status == Enrollment.Status.APPROVED]
    rejected_enrollments = [e for e in term_enrollments if e.status == Enrollment.Status.REJECTED]

    ects_policy = get_student_ects_policy(student, active_term)

    return render(
        request,
        'admin_panel/student_enrollments.html',
        {
            'student': student,
            'active_term': active_term,
            'ects_policy': ects_policy,
            'can_approve_now': bool(active_term and active_term.is_approval_open),
            'pending_enrollments': pending_enrollments,
            'approved_enrollments': approved_enrollments,
            'rejected_enrollments': rejected_enrollments,
        },
    )
