from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.grades.models import Grade, GradeChangeRequest

LETTER_GRADE_POINTS = {
    'AA': Decimal('4.0'),
    'BA': Decimal('3.5'),
    'BB': Decimal('3.0'),
    'CB': Decimal('2.5'),
    'CC': Decimal('2.0'),
    'DC': Decimal('1.5'),
    'DD': Decimal('1.0'),
    'FF': Decimal('0.0'),
}

MIN_SEMESTER_ECTS = 30
STANDARD_MAX_ECTS = 35
HIGH_GPA_MAX_ECTS = 45
HIGH_GPA_THRESHOLD = Decimal('3.00')
ABSENCE_FAIL_PERCENT = 30


def fails_attendance(absent, total):
    return total > 0 and absent * 100 >= ABSENCE_FAIL_PERCENT * total


def attendance_failures(enrollments):
    """Look up absences for a transcript in one query, including sessions without records."""
    from django.db.models import Count, Q
    from apps.attendance.models import AttendanceRecord, AttendanceSession

    students = {e.student_id for e in enrollments}
    offerings = {e.offering_id for e in enrollments}
    if not students:
        return set()
    counts = AttendanceSession.objects.filter(
        offering_id__in=offerings,
    ).order_by().values('offering_id').annotate(
        total=Count('pk', distinct=True),
        **{
            f'absent_{sid}': Count('pk', filter=Q(
                records__student_id=sid, records__status=AttendanceRecord.Status.ABSENT,
            )) for sid in students
        },
    )
    return {
        (sid, row['offering_id']) for row in counts for sid in students
        if fails_attendance(row[f'absent_{sid}'], row['total'])
    }


def get_academic_standing(gpa: Decimal | None) -> tuple[str, str]:
    """Return (label, bootstrap_badge_class) for a student's cumulative GPA."""
    if gpa is None:
        return 'Henüz Belirlenmedi', 'bg-secondary'
    if gpa >= Decimal('3.50'):
        return 'Yüksek Onur Öğrencisi', 'bg-success'
    if gpa >= Decimal('3.00'):
        return 'Onur Öğrencisi', 'badge-ums'
    if gpa >= Decimal('2.00'):
        return 'Başarılı', 'bg-primary'
    return 'Akademik Uyarı (Sınamalı)', 'bg-warning text-dark'


def max_ects_for_gpa(gpa: Decimal | None) -> int:
    """Students with GPA >= 3.00 can take up to 45 ECTS; others up to 35 ECTS."""
    if gpa is not None and gpa >= HIGH_GPA_THRESHOLD:
        return HIGH_GPA_MAX_ECTS
    return STANDARD_MAX_ECTS


def calculate_transcript(enrollments):
    """Return cumulative AKTS-weighted GPA, per-term DNO, standing, and grouped rows."""
    enrollments = list(enrollments)
    failures = attendance_failures(enrollments)
    term_groups = []
    groups_by_term_id = {}
    total_ects = 0
    weighted_total = Decimal('0')
    graded_course_count = 0

    for enrollment in enrollments:
        term = enrollment.offering.term
        ects = enrollment.offering.course.ects
        credits = enrollment.offering.course.credits
        grade = getattr(enrollment, 'grade', None)
        group = groups_by_term_id.get(term.id)
        if group is None:
            group = {
                'term': term,
                'rows': [],
                'total_ects': 0,
                'total_credits': 0,
                '_graded_ects': 0,
                '_weighted_total': Decimal('0'),
                'term_gpa': None,
            }
            groups_by_term_id[term.id] = group
            term_groups.append(group)

        if grade is not None and not grade.is_finalized:
            grade = None
        failed = (enrollment.student_id, enrollment.offering_id) in failures
        letter = ('DZ' if failed else grade.letter) if grade else ''
        group['rows'].append({'enrollment': enrollment, 'grade': grade, 'letter': letter})
        if ects > 0:
            group['total_ects'] += ects
        if credits > 0:
            group['total_credits'] += credits

        if grade is None or not grade.letter or ects <= 0:
            continue
        grade_points = Decimal('0') if failed else LETTER_GRADE_POINTS.get(letter)
        if grade_points is None:
            continue

        weighted_total += grade_points * ects
        total_ects += ects
        graded_course_count += 1
        group['_weighted_total'] += grade_points * ects
        group['_graded_ects'] += ects

    for group in term_groups:
        if group['_graded_ects'] > 0:
            group['term_gpa'] = (
                group['_weighted_total'] / group['_graded_ects']
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    gpa = None
    if total_ects:
        gpa = (weighted_total / total_ects).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )

    standing_label, standing_badge = get_academic_standing(gpa)
    return {
        'term_groups': term_groups,
        'gpa': gpa,
        'graded_course_count': graded_course_count,
        'academic_standing': standing_label,
        'academic_standing_badge': standing_badge,
        'max_ects_limit': max_ects_for_gpa(gpa),
    }


def get_student_gpa(student_profile) -> Decimal | None:
    """Compute cumulative AKTS-weighted GPA from approved finalized enrollments."""
    from apps.enrollment.models import Enrollment

    enrollments = (
        Enrollment.objects.filter(
            student=student_profile,
            status=Enrollment.Status.APPROVED,
            grade__isnull=False,
        )
        .exclude(grade__letter='')
        .select_related('offering__course', 'offering__term', 'grade')
    )
    return calculate_transcript(enrollments)['gpa']


def get_student_ects_policy(student_profile, term) -> dict:
    """Compute active-term ECTS load, GPA-based ceiling (35/45), and 30 ECTS requirement."""
    from apps.enrollment.models import Enrollment, TermRegistration

    gpa = get_student_gpa(student_profile)
    max_ects = max_ects_for_gpa(gpa)
    min_ects = MIN_SEMESTER_ECTS

    approved_ects = 0
    pending_ects = 0
    total_credits = 0

    if term is not None:
        term_enrollments = Enrollment.objects.filter(
            student=student_profile,
            offering__term=term,
            status__in=[Enrollment.Status.PENDING, Enrollment.Status.APPROVED],
        ).select_related('offering__course')

        for enr in term_enrollments:
            ects = enr.offering.course.ects
            total_credits += enr.offering.course.credits
            if enr.status == Enrollment.Status.APPROVED:
                approved_ects += ects
            else:
                pending_ects += ects

    selected_ects = approved_ects + pending_ects
    missing_for_min = max(0, min_ects - selected_ects)
    remaining_ects = max(0, max_ects - selected_ects)
    progress_percent = min(100, int((selected_ects / max_ects) * 100)) if max_ects else 0

    registration = None
    if term is not None:
        registration = TermRegistration.objects.filter(
            student=student_profile, term=term
        ).first()

    is_reopened = bool(registration and registration.is_reopened_for_student)
    has_completed_approved_load = bool(
        not is_reopened
        and approved_ects >= min_ects
        and pending_ects == 0
    )
    is_approved = bool(
        (registration and registration.status == TermRegistration.Status.APPROVED)
        or has_completed_approved_load
    )
    is_finalized = bool(
        is_approved
        or (
            registration
            and registration.status == TermRegistration.Status.SUBMITTED
        )
    )
    # Once finalized (frozen) or approved, student CANNOT modify courses unless admin explicitly recalls them.
    can_modify = bool(
        term is not None
        and term.is_active
        and not is_finalized
        and (term.is_registration_open or is_reopened)
    )

    return {
        'gpa': gpa,
        'is_high_gpa': gpa is not None and gpa >= HIGH_GPA_THRESHOLD,
        'min_ects': min_ects,
        'max_ects': max_ects,
        'approved_ects': approved_ects,
        'pending_ects': pending_ects,
        'selected_ects': selected_ects,
        'total_credits': total_credits,
        'missing_for_min': missing_for_min,
        'remaining_ects': remaining_ects,
        'meets_min_ects': selected_ects >= min_ects,
        'exceeds_max_ects': selected_ects > max_ects,
        'progress_percent': progress_percent,
        'registration': registration,
        'is_finalized': is_finalized,
        'is_approved': is_approved,
        'is_reopened': is_reopened,
        'can_modify': can_modify,
    }


class GradeService:
    """Business logic for midterm/final grading, absent marking, locking, and admin unlock requests."""

    @staticmethod
    def get_midterm_gate_status(offering) -> dict:
        """
        Return course-level midterm completion & lock state.
        Final entry is strictly allowed ONLY when every approved student has a midterm
        score or 'Girmedi (G)' marked AND all midterms are approved/locked.
        """
        from apps.enrollment.models import Enrollment

        approved_enrollments = list(
            Enrollment.objects.filter(
                offering=offering,
                status=Enrollment.Status.APPROVED,
            )
            .select_related('student', 'grade')
            .order_by('student__student_number')
        )

        total = len(approved_enrollments)
        entered = 0
        locked = 0
        finals_entered = 0
        finals_locked = 0
        missing_midterms = []
        missing_finals = []

        for enr in approved_enrollments:
            grade = getattr(enr, 'grade', None)
            if grade and grade.has_midterm_entry:
                entered += 1
                if grade.is_midterm_locked:
                    locked += 1
            else:
                missing_midterms.append(enr.student.student_number)

            if grade and grade.has_final_entry:
                finals_entered += 1
                if grade.is_final_locked:
                    finals_locked += 1
            else:
                missing_finals.append(enr.student.student_number)

        all_midterms_entered = total > 0 and entered == total
        all_midterms_locked = all_midterms_entered and locked == total
        all_finals_entered = total > 0 and finals_entered == total
        all_finals_locked = all_finals_entered and finals_locked == total

        if total == 0:
            finals_block_reason = 'Bu derste onaylı öğrenci bulunmamaktadır.'
        elif not all_midterms_entered:
            finals_block_reason = (
                "Final notu girebilmek için önce tüm öğrencilerin vize notunu girmeli veya "
                f"'Girmedi (G)' olarak işaretlemelisiniz. Eksik: {', '.join(missing_midterms)}"
            )
        elif not all_midterms_locked:
            finals_block_reason = (
                'Tüm vize notları girildi; ancak final notu girebilmek için önce '
                '"Vizeleri Onayla & Kilitle" işlemini yapmalısınız.'
            )
        else:
            finals_block_reason = ''

        return {
            'total_students': total,
            'midterms_entered_count': entered,
            'midterms_locked_count': locked,
            'finals_entered_count': finals_entered,
            'finals_locked_count': finals_locked,
            'missing_midterms': missing_midterms,
            'missing_finals': missing_finals,
            'all_midterms_entered': all_midterms_entered,
            'all_midterms_locked': all_midterms_locked,
            'all_finals_entered': all_finals_entered,
            'all_finals_locked': all_finals_locked,
            'can_enter_finals': all_midterms_locked,
            'finals_block_reason': finals_block_reason,
        }

    @staticmethod
    @transaction.atomic
    def approve_midterms(offering, staff_profile) -> tuple[int, int]:
        """
        Lock all midterms for approved students in an active offering.
        Strictly requires EVERY approved student to have a midterm score or 'Girmedi (G)'.
        Returns (approved_count, 0).
        """
        if offering.instructor_id != staff_profile.id:
            raise PermissionDenied('Yalnızca kendi dersinizin vizelerini onaylayabilirsiniz.')
        if not offering.term.is_active:
            raise ValidationError('Pasif dönem derslerinde vize onayı yapılamaz.')

        gate = GradeService.get_midterm_gate_status(offering)
        if gate['total_students'] == 0:
            raise ValidationError('Onaylanacak kayıtlı öğrenci bulunmamaktadır.')
        if not gate['all_midterms_entered']:
            raise ValidationError(
                "Tüm öğrencilerin vize notu girilmeden veya 'Girmedi (G)' olarak işaretlenmeden "
                f"vizeler onaylanıp kilitlenemez! Eksik öğrenciler: {', '.join(gate['missing_midterms'])}"
            )

        from apps.enrollment.models import Enrollment

        approved_enrollments = Enrollment.objects.filter(
            offering=offering,
            status=Enrollment.Status.APPROVED,
        ).select_related('grade')

        now = timezone.now()
        approved_count = 0

        for enrollment in approved_enrollments:
            grade = enrollment.grade
            if not grade.midterm_approved or grade.midterm_edit_unlocked:
                grade.midterm_approved = True
                grade.midterm_edit_unlocked = False
                grade.midterm_approved_at = now
                grade.save()
                approved_count += 1

        return approved_count, 0

    @staticmethod
    @transaction.atomic
    def approve_finals(offering, staff_profile) -> tuple[int, int]:
        """
        Lock all finals after verifying midterms are all locked and every student has a
        final score or 'Girmedi (G)'.
        Returns (approved_count, 0).
        """
        if offering.instructor_id != staff_profile.id:
            raise PermissionDenied('Yalnızca kendi dersinizin finallerini onaylayabilirsiniz.')
        if not offering.term.is_active:
            raise ValidationError('Pasif dönem derslerinde final onayı yapılamaz.')

        gate = GradeService.get_midterm_gate_status(offering)
        if not gate['can_enter_finals']:
            raise ValidationError(gate['finals_block_reason'])
        if not gate['all_finals_entered']:
            raise ValidationError(
                "Tüm öğrencilerin final notu girilmeden veya 'Girmedi (G)' olarak işaretlenmeden "
                f"finaller onaylanıp kilitlenemez! Eksik öğrenciler: {', '.join(gate['missing_finals'])}"
            )

        from apps.enrollment.models import Enrollment

        approved_enrollments = Enrollment.objects.filter(
            offering=offering,
            status=Enrollment.Status.APPROVED,
        ).select_related('grade')

        now = timezone.now()
        approved_count = 0

        for enrollment in approved_enrollments:
            grade = enrollment.grade
            if not grade.final_approved or grade.final_edit_unlocked:
                grade.final_approved = True
                grade.final_edit_unlocked = False
                grade.final_approved_at = now
                grade.save()
                approved_count += 1

        return approved_count, 0

    @staticmethod
    @transaction.atomic
    def request_grade_change(
        grade: Grade,
        staff_profile,
        exam_type: str,
        requested_score: int,
        reason: str,
    ) -> GradeChangeRequest:
        """Create an admin approval request to modify a locked midterm or final score."""
        offering = grade.enrollment.offering
        if offering.instructor_id != staff_profile.id:
            raise PermissionDenied('Yalnızca kendi dersiniz için değişiklik izni isteyebilirsiniz.')
        if not offering.term.is_active:
            raise ValidationError('Pasif döneme ait notlar için değişiklik talebi oluşturulamaz.')

        if exam_type not in (
            GradeChangeRequest.ExamType.MIDTERM,
            GradeChangeRequest.ExamType.FINAL,
        ):
            raise ValidationError('Geçersiz sınav türü.')

        if exam_type == GradeChangeRequest.ExamType.MIDTERM:
            if not grade.is_midterm_locked:
                raise ValidationError('Vize notu kilitli değil; doğrudan düzenleyebilirsiniz.')
            current_score = grade.midterm_score
        else:
            if not grade.is_final_locked:
                raise ValidationError('Final notu kilitli değil; doğrudan düzenleyebilirsiniz.')
            current_score = grade.final_score

        if requested_score < 0 or requested_score > 100:
            raise ValidationError('Talep edilen not 0 ile 100 arasında olmalıdır.')

        clean_reason = (reason or '').strip()
        if not clean_reason:
            raise ValidationError('Değişiklik gerekçesi boş bırakılamaz.')

        if GradeChangeRequest.objects.filter(
            grade=grade,
            exam_type=exam_type,
            status=GradeChangeRequest.Status.PENDING,
        ).exists():
            raise ValidationError('Bu sınav notu için zaten beklemede olan bir değişiklik talebiniz var.')

        return GradeChangeRequest.objects.create(
            grade=grade,
            exam_type=exam_type,
            requested_by=staff_profile,
            current_score=current_score,
            requested_score=requested_score,
            reason=clean_reason,
            status=GradeChangeRequest.Status.PENDING,
        )

    @staticmethod
    @transaction.atomic
    def approve_grade_change_request(
        request_id: int,
        admin_user,
        apply_score: bool = False,
        admin_note: str = '',
    ) -> GradeChangeRequest:
        """
        Approve a pending grade change request.
        - apply_score=False: unlocks the exam field so the instructor can edit & re-lock it.
        - apply_score=True: directly applies the requested score and keeps the exam locked.
        """
        try:
            change_req = GradeChangeRequest.objects.select_for_update().select_related(
                'grade__enrollment__offering',
                'grade__enrollment__student__user',
            ).get(id=request_id)
        except GradeChangeRequest.DoesNotExist as exc:
            raise ValidationError('Not değişiklik talebi bulunamadı.') from exc

        if change_req.status != GradeChangeRequest.Status.PENDING:
            raise ValidationError('Yalnızca beklemedeki talepler onaylanabilir.')

        grade = change_req.grade
        now = timezone.now()

        if change_req.exam_type == GradeChangeRequest.ExamType.MIDTERM:
            if apply_score:
                grade.midterm_absent = False
                grade.midterm_score = change_req.requested_score
                grade.midterm_approved = True
                grade.midterm_edit_unlocked = False
                grade.midterm_approved_at = now
            else:
                grade.midterm_edit_unlocked = True
        else:
            if apply_score:
                grade.final_absent = False
                grade.final_score = change_req.requested_score
                grade.final_approved = True
                grade.final_edit_unlocked = False
                grade.final_approved_at = now
            else:
                grade.final_edit_unlocked = True

        grade.save()

        change_req.status = GradeChangeRequest.Status.APPROVED
        change_req.reviewed_by = admin_user
        change_req.admin_note = (admin_note or '').strip()[:255]
        change_req.reviewed_at = now
        change_req.save(
            update_fields=['status', 'reviewed_by', 'admin_note', 'reviewed_at']
        )
        return change_req

    @staticmethod
    @transaction.atomic
    def reject_grade_change_request(
        request_id: int,
        admin_user,
        admin_note: str = '',
    ) -> GradeChangeRequest:
        """Reject a pending grade change request."""
        try:
            change_req = GradeChangeRequest.objects.select_for_update().get(id=request_id)
        except GradeChangeRequest.DoesNotExist as exc:
            raise ValidationError('Not değişiklik talebi bulunamadı.') from exc

        if change_req.status != GradeChangeRequest.Status.PENDING:
            raise ValidationError('Yalnızca beklemedeki talepler reddedilebilir.')

        change_req.status = GradeChangeRequest.Status.REJECTED
        change_req.reviewed_by = admin_user
        change_req.admin_note = (admin_note or '').strip()[:255]
        change_req.reviewed_at = timezone.now()
        change_req.save(
            update_fields=['status', 'reviewed_by', 'admin_note', 'reviewed_at']
        )
        return change_req
