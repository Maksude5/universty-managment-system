from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.academics.models import CourseOffering
from apps.accounts.decorators import role_required
from apps.attendance.models import AttendanceRecord, AttendanceSession
from apps.enrollment.models import Enrollment
from apps.grades.models import FINAL_PASS_THRESHOLD, Grade, GradeChangeRequest
from apps.grades.services import ABSENCE_FAIL_PERCENT, GradeService


def _parse_optional_score(raw_value: str, student_no: str, label: str, errors: list[str]):
    """Parse an optional 0..100 integer score; return (has_value, int_value_or_None)."""
    val = (raw_value or '').strip()
    if val == '':
        return False, None
    try:
        num = int(val)
    except ValueError:
        errors.append(f"{student_no} için geçersiz {label} değeri: '{val}'")
        return False, None
    if num < 0 or num > 100:
        errors.append(f"{student_no} için {label} 0-100 arasında olmalıdır (girilen: {num}).")
        return False, None
    return True, num


@role_required(['ACADEMIC'])
def staff_course_list_view(request):
    staff_profile = request.user.staff_profile
    offerings = (
        CourseOffering.objects.filter(instructor=staff_profile)
        .select_related('course', 'term', 'course__department')
        .prefetch_related('meetings')
        .annotate(
            approved_students=Count('enrollments', filter=Q(enrollments__status=Enrollment.Status.APPROVED), distinct=True),
            pending_students=Count('enrollments', filter=Q(enrollments__status=Enrollment.Status.PENDING), distinct=True),
            session_total=Count('sessions', distinct=True),
        )
        .order_by('-term__is_active', 'course__code')
    )
    summary = offerings.aggregate(
        active_count=Count('id', filter=Q(term__is_active=True), distinct=True),
        approved_total=Count(
            'enrollments',
            filter=Q(term__is_active=True, enrollments__status=Enrollment.Status.APPROVED),
            distinct=True,
        ),
        session_total=Count('sessions', filter=Q(term__is_active=True), distinct=True),
    )
    return render(
        request,
        'staff/course_list.html',
        {
            'staff_profile': staff_profile,
            'offerings': offerings,
            **summary,
        },
    )


@role_required(['ACADEMIC'])
@transaction.atomic
def staff_grade_entry_view(request, offering_id: int):
    staff_profile = request.user.staff_profile
    staff_offerings = CourseOffering.objects.filter(instructor=staff_profile, term__is_active=True).select_related('course', 'term').order_by('course__code')
    offering = get_object_or_404(
        CourseOffering.objects.select_related('course', 'term', 'instructor'),
        id=offering_id,
    )
    if offering.instructor_id != staff_profile.id:
        raise PermissionDenied('Yalnızca kendi verdiğiniz derslerin notlarını girebilirsiniz.')
    if not offering.term.is_active:
        raise PermissionDenied('Bu ders pasif bir döneme ait olduğu için not girişi yapılamaz.')

    if request.method == 'POST':
        CourseOffering.objects.select_for_update().get(pk=offering.pk)
    approved_enrollments = list(
        Enrollment.objects.filter(offering=offering, status=Enrollment.Status.APPROVED)
        .select_related('student__user', 'grade')
        .order_by('student__student_number')
    )

    if request.method == 'POST':
        action = request.POST.get('action', 'save_grades')

        if action == 'approve_midterms':
            try:
                approved_cnt, _ = GradeService.approve_midterms(offering, staff_profile)
                if approved_cnt:
                    messages.success(
                        request,
                        f"Tüm öğrencilerin ({approved_cnt}) vize notları onaylanıp kilitlendi. "
                        f"Artık final notu girişi açıldı; kilitli vizelerde değişiklik için yöneticiden izin talep edilmelidir.",
                    )
                else:
                    messages.info(request, 'Tüm vize notları zaten onaylı ve kilitli durumda.')
            except ValidationError as exc:
                messages.error(request, '; '.join(exc.messages))
            return redirect('staff_grade_entry', offering_id=offering.id)

        if action == 'approve_finals':
            try:
                approved_cnt, _ = GradeService.approve_finals(offering, staff_profile)
                if approved_cnt:
                    messages.success(
                        request,
                        f"Tüm öğrencilerin ({approved_cnt}) final notları onaylanıp kilitlendi.",
                    )
                else:
                    messages.info(request, 'Tüm final notları zaten onaylı ve kilitli durumda.')
            except ValidationError as exc:
                messages.error(request, '; '.join(exc.messages))
            return redirect('staff_grade_entry', offering_id=offering.id)

        if action == 'request_change':
            grade_id = request.POST.get('grade_id')
            exam_type = request.POST.get('exam_type', GradeChangeRequest.ExamType.MIDTERM)
            raw_new_score = request.POST.get('requested_score', '').strip()
            reason = request.POST.get('reason', '').strip()
            try:
                grade_obj = Grade.objects.select_related('enrollment__offering').get(
                    id=int(grade_id),
                    enrollment__offering=offering,
                )
                req_score = int(raw_new_score)
            except (TypeError, ValueError, Grade.DoesNotExist):
                messages.error(request, 'Geçersiz değişiklik talebi bilgisi.')
                return redirect('staff_grade_entry', offering_id=offering.id)

            try:
                GradeService.request_grade_change(
                    grade=grade_obj,
                    staff_profile=staff_profile,
                    exam_type=exam_type,
                    requested_score=req_score,
                    reason=reason,
                )
                messages.success(
                    request,
                    f"{grade_obj.enrollment.student.student_number} için değişiklik izni talebiniz yöneticiye iletildi.",
                )
            except ValidationError as exc:
                messages.error(request, '; '.join(exc.messages))
            return redirect('staff_grade_entry', offering_id=offering.id)

        # Default action: save midterm and (if unlocked) final scores + absent flags
        gate = GradeService.get_midterm_gate_status(offering)
        changes = []
        relocked_count = 0
        errors = []
        blocked_final_attempt = False
        now = timezone.now()

        for enrollment in approved_enrollments:
            stu_no = enrollment.student.student_number
            grade_obj = getattr(enrollment, 'grade', None)

            midterm_absent_checked = request.POST.get(f'midterm_absent_{enrollment.id}') == '1'
            final_absent_checked = request.POST.get(f'final_absent_{enrollment.id}') == '1'

            has_midterm_val, midterm_val = _parse_optional_score(
                request.POST.get(f'midterm_{enrollment.id}', ''), stu_no, 'Vize', errors
            )
            has_final_val, final_val = _parse_optional_score(
                request.POST.get(f'final_{enrollment.id}', ''), stu_no, 'Final', errors
            )

            # Check whether instructor attempted to enter/change final before all midterms are locked
            attempted_final = has_final_val or final_absent_checked
            if attempted_final and not gate['can_enter_finals']:
                blocked_final_attempt = True
                has_final_val = False
                final_absent_checked = False

            has_midterm_input = has_midterm_val or midterm_absent_checked
            has_final_input = has_final_val or final_absent_checked

            if not (has_midterm_input or has_final_input):
                continue

            if grade_obj is None:
                grade_obj = Grade(enrollment=enrollment)

            changed = False

            if has_midterm_input:
                if grade_obj.pk and grade_obj.is_midterm_locked:
                    if (
                        midterm_absent_checked != grade_obj.midterm_absent
                        or (not midterm_absent_checked and grade_obj.midterm_score != midterm_val)
                    ):
                        errors.append(
                            f"{stu_no}: Vize notu onaylanıp kilitlendiği için değiştirilemez. "
                            f"Yöneticiden değişiklik izni isteyin."
                        )
                else:
                    if midterm_absent_checked:
                        if not grade_obj.midterm_absent or grade_obj.midterm_score is not None or grade_obj.midterm_edit_unlocked:
                            grade_obj.midterm_absent = True
                            grade_obj.midterm_score = None
                            changed = True
                            if grade_obj.midterm_edit_unlocked:
                                grade_obj.midterm_approved = True
                                grade_obj.midterm_edit_unlocked = False
                                grade_obj.midterm_approved_at = now
                                relocked_count += 1
                    else:
                        if grade_obj.midterm_absent or grade_obj.midterm_score != midterm_val or grade_obj.midterm_edit_unlocked:
                            grade_obj.midterm_absent = False
                            grade_obj.midterm_score = midterm_val
                            changed = True
                            if grade_obj.midterm_edit_unlocked:
                                grade_obj.midterm_approved = True
                                grade_obj.midterm_edit_unlocked = False
                                grade_obj.midterm_approved_at = now
                                relocked_count += 1

            if has_final_input:
                if grade_obj.pk and grade_obj.is_final_locked:
                    if (
                        final_absent_checked != grade_obj.final_absent
                        or (not final_absent_checked and grade_obj.final_score != final_val)
                    ):
                        errors.append(
                            f"{stu_no}: Final notu onaylanıp kilitlendiği için değiştirilemez. "
                            f"Yöneticiden değişiklik izni isteyin."
                        )
                else:
                    if final_absent_checked:
                        if not grade_obj.final_absent or grade_obj.final_score is not None or grade_obj.final_edit_unlocked:
                            grade_obj.final_absent = True
                            grade_obj.final_score = None
                            changed = True
                            if grade_obj.final_edit_unlocked:
                                grade_obj.final_approved = True
                                grade_obj.final_edit_unlocked = False
                                grade_obj.final_approved_at = now
                                relocked_count += 1
                    else:
                        if grade_obj.final_absent or grade_obj.final_score != final_val or grade_obj.final_edit_unlocked:
                            grade_obj.final_absent = False
                            grade_obj.final_score = final_val
                            changed = True
                            if grade_obj.final_edit_unlocked:
                                grade_obj.final_approved = True
                                grade_obj.final_edit_unlocked = False
                                grade_obj.final_approved_at = now
                                relocked_count += 1

            if changed:
                changes.append(grade_obj)

        if blocked_final_attempt:
            errors.append(gate['finals_block_reason'])
        if errors:
            for err in errors:
                messages.error(request, err)
            messages.warning(request, 'Hiçbir not kaydedilmedi. Hataları düzeltip yeniden deneyin.')
            return redirect('staff_grade_entry', offering_id=offering.id)

        for grade_obj in changes:
            grade_obj.save()
        updated_count = len(changes)
        if updated_count:
            msg = f"{updated_count} öğrencinin notu kaydedildi."
            if relocked_count:
                msg += f" (Yönetici izniyle güncellenen {relocked_count} sınav notu tekrar kilitlendi.)"
            messages.success(request, msg)

        return redirect('staff_grade_entry', offering_id=offering.id)

    # Attendance summary per student (for 30% absence warning)
    total_sessions = AttendanceSession.objects.filter(offering=offering).count()
    absent_counts = {}
    if total_sessions > 0:
        for rec in AttendanceRecord.objects.filter(
            session__offering=offering,
            status=AttendanceRecord.Status.ABSENT,
        ):
            absent_counts[rec.student_id] = absent_counts.get(rec.student_id, 0) + 1

    # Pending change requests for this offering
    pending_requests = GradeChangeRequest.objects.filter(
        grade__enrollment__offering=offering,
        status=GradeChangeRequest.Status.PENDING,
    ).select_related('grade')
    pending_by_grade_exam = {
        (req.grade_id, req.exam_type): req for req in pending_requests
    }

    offering_requests = (
        GradeChangeRequest.objects.filter(grade__enrollment__offering=offering)
        .select_related('grade__enrollment__student__user', 'reviewed_by')
        .order_by('-created_at')[:15]
    )

    gate = GradeService.get_midterm_gate_status(offering)
    student_rows = []

    for enr in approved_enrollments:
        grade = getattr(enr, 'grade', None)
        absent_cnt = absent_counts.get(enr.student_id, 0)
        absence_rate = round((absent_cnt / total_sessions) * 100, 2) if total_sessions else 0

        student_rows.append(
            {
                'enrollment': enr,
                'grade': grade,
                'pending_midterm_req': (
                    pending_by_grade_exam.get((grade.id, GradeChangeRequest.ExamType.MIDTERM))
                    if grade
                    else None
                ),
                'pending_final_req': (
                    pending_by_grade_exam.get((grade.id, GradeChangeRequest.ExamType.FINAL))
                    if grade
                    else None
                ),
                'absent_count': absent_cnt,
                'total_sessions': total_sessions,
                'absence_rate': absence_rate,
                'is_failed_by_absence': total_sessions > 0 and absent_cnt * 100 >= ABSENCE_FAIL_PERCENT * total_sessions,
            }
        )

    return render(
        request,
        'staff/grade_entry.html',
        {
            'offering': offering,
            'staff_offerings': staff_offerings,
            'student_rows': student_rows,
            'gate': gate,
            'offering_requests': offering_requests,
            'final_pass_threshold': FINAL_PASS_THRESHOLD,
            'absence_fail_percent': ABSENCE_FAIL_PERCENT,
        },
    )


@role_required(['ADMIN'])
def admin_grade_change_requests_view(request):
    scoped_dept = request.user.department

    if request.method == 'POST':
        req_id = request.POST.get('request_id')
        action = request.POST.get('action')
        admin_note = request.POST.get('admin_note', '').strip()

        try:
            req_id_int = int(req_id)
        except (TypeError, ValueError):
            messages.error(request, 'Geçersiz talep numarası.')
            return redirect('admin_grade_change_requests')

        if scoped_dept is not None:
            target = get_object_or_404(
                GradeChangeRequest.objects.select_related('grade__enrollment__offering__course'),
                id=req_id_int,
            )
            if target.grade.enrollment.offering.course.department_id != scoped_dept.id:
                raise PermissionDenied('Yalnızca sorumlu olduğunuz bölümün not taleplerini yönetebilirsiniz.')

        try:
            if action == 'unlock':
                req = GradeService.approve_grade_change_request(
                    req_id_int, request.user, apply_score=False, admin_note=admin_note
                )
                messages.success(
                    request,
                    f"{req.grade.enrollment.student.student_number} - "
                    f"{req.grade.enrollment.offering.course.code} ({req.get_exam_type_display()}) "
                    f"için akademisyene değişiklik izni verildi (kilit açıldı).",
                )
            elif action == 'apply':
                req = GradeService.approve_grade_change_request(
                    req_id_int, request.user, apply_score=True, admin_note=admin_note
                )
                messages.success(
                    request,
                    f"{req.grade.enrollment.student.student_number} - "
                    f"{req.grade.enrollment.offering.course.code} ({req.get_exam_type_display()}) "
                    f"notu doğrudan {req.requested_score} olarak güncellendi ve kilitli tutuldu.",
                )
            elif action == 'reject':
                req = GradeService.reject_grade_change_request(
                    req_id_int, request.user, admin_note=admin_note
                )
                messages.warning(
                    request,
                    f"{req.grade.enrollment.student.student_number} için değişiklik talebi reddedildi.",
                )
            else:
                messages.error(request, 'Geçersiz işlem.')
        except ValidationError as exc:
            messages.error(request, '; '.join(exc.messages))

        return redirect('admin_grade_change_requests')

    pending_qs = GradeChangeRequest.objects.filter(
        status=GradeChangeRequest.Status.PENDING
    ).select_related(
        'grade__enrollment__student__user',
        'grade__enrollment__offering__course',
        'grade__enrollment__offering__term',
        'requested_by__user',
    )
    recent_qs = GradeChangeRequest.objects.exclude(
        status=GradeChangeRequest.Status.PENDING
    ).select_related(
        'grade__enrollment__student__user',
        'grade__enrollment__offering__course',
        'grade__enrollment__offering__term',
        'requested_by__user',
        'reviewed_by',
    )
    if scoped_dept is not None:
        pending_qs = pending_qs.filter(
            grade__enrollment__offering__course__department=scoped_dept
        )
        recent_qs = recent_qs.filter(
            grade__enrollment__offering__course__department=scoped_dept
        )

    pending_requests = pending_qs.order_by('created_at')
    recent_requests = recent_qs.order_by('-reviewed_at')[:25]

    return render(
        request,
        'admin_panel/grade_change_requests.html',
        {
            'pending_requests': pending_requests,
            'recent_requests': recent_requests,
            'scoped_department': scoped_dept,
        },
    )


@role_required(['STUDENT'])
def student_grades_attendance_view(request):
    """Redirect legacy grades/attendance URL to unified My Courses cards screen."""
    return redirect('student_my_courses')
