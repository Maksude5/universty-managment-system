from datetime import timedelta
import threading
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from apps.academics.models import Course, CourseOffering, CoursePrerequisite
from apps.academics.time_service import get_current_time
from apps.accounts.models import StudentProfile
from apps.enrollment.models import Enrollment, TermRegistration
from apps.enrollment.schedule import check_schedule
from apps.grades.models import Grade
from apps.grades.services import (
    LETTER_GRADE_POINTS,
    MIN_SEMESTER_ECTS,
    get_student_ects_policy,
    get_student_gpa,
    max_ects_for_gpa,
)

# SQLite does not enforce row-level SELECT ... FOR UPDATE locks across threads
# and raises OperationalError on concurrent write upgrades. When running in SQLite
# fallback mode, serialize critical enrollment transactions in-process; on
# PostgreSQL, native row-level select_for_update() handles concurrency directly.
_SQLITE_TX_LOCK = threading.RLock()

NO_RETAKE_LETTERS = {'AA', 'BA', 'BB', 'CB', 'CC'}


@contextmanager
def _sqlite_fallback_lock():
    if connection.vendor == 'sqlite':
        with _SQLITE_TX_LOCK:
            yield
    else:
        yield


class EnrollmentService:
    """Concurrency-safe course enrollment, immediate seat reservation, window checks, and batch approval."""

    @staticmethod
    def _has_satisfied_prerequisite(student_profile, prereq: CoursePrerequisite) -> bool:
        min_points = LETTER_GRADE_POINTS.get(prereq.min_grade)
        if not min_points:
            return False
        passed_grades = Grade.objects.select_related('enrollment').filter(
            enrollment__student=student_profile,
            enrollment__offering__course=prereq.prerequisite_course,
            enrollment__status=Enrollment.Status.APPROVED,
            is_passed=True,
        ).exclude(letter='')
        for grade in passed_grades:
            points = LETTER_GRADE_POINTS.get(grade.course_letter)
            if grade.is_finalized and points is not None and points >= min_points:
                return True
        return False

    @staticmethod
    def _check_prerequisites(student_profile, offering) -> None:
        # Prevent re-enrolling in a course already passed with CC or higher.
        prior_passes = Grade.objects.select_related('enrollment').filter(
            enrollment__student=student_profile,
            enrollment__offering__course=offering.course,
            enrollment__status=Enrollment.Status.APPROVED,
            is_passed=True,
            letter__in=NO_RETAKE_LETTERS,
        )
        if any(grade.is_finalized and grade.course_letter != 'DZ' for grade in prior_passes):
            raise ValidationError(
                f"{offering.course.code} dersini zaten CC veya üzeri bir notla geçtiğiniz için tekrar alamazsınız."
            )

        prerequisites = CoursePrerequisite.objects.filter(
            course=offering.course
        ).select_related('prerequisite_course')

        for prereq in prerequisites:
            if not EnrollmentService._has_satisfied_prerequisite(student_profile, prereq):
                raise ValidationError(
                    f"Ön koşul sağlanmadı: {prereq.prerequisite_course.code} dersini en az {prereq.min_grade} notu ile geçmeniz gerekiyor."
                )

    @staticmethod
    def ensure_student_can_modify(student_profile, term) -> None:
        """
        Verify student is allowed to add/drop/finalize courses right now:
        - Strictly blocked if registration is already APPROVED or SUBMITTED (frozen).
        - Allowed if admin explicitly recalled this student (REVISION_REQUESTED) OR
          if term's general registration window is open.
        """
        if term is None or not term.is_active:
            raise ValidationError('Bu dersin bağlı olduğu akademik dönem aktif değildir.')

        registration = TermRegistration.objects.filter(
            student=student_profile,
            term=term,
        ).first()
        if registration:
            if registration.status == TermRegistration.Status.APPROVED:
                raise ValidationError(
                    'Dönem ders kaydınız yönetici tarafından onaylandığı için yeni ders ekleyemez veya değişiklik yapamazsınız.'
                )
            if registration.status == TermRegistration.Status.SUBMITTED:
                raise ValidationError(
                    'Ders seçiminiz kesinleştirilip dondurulmuştur. Yönetici onayını bekliyorsunuz; değişiklik yapamazsınız.'
                )
            if registration.is_reopened_for_student:
                return

        # Also block if the student already completed and got approved for a full term load (>=30 ECTS)
        # with no pending courses (e.g. approved individually or via admin without updating TermRegistration).
        approved_ects = sum(
            Enrollment.objects.filter(
                student=student_profile,
                offering__term=term,
                status=Enrollment.Status.APPROVED,
            ).values_list('offering__course__ects', flat=True)
        )
        has_pending = Enrollment.objects.filter(
            student=student_profile,
            offering__term=term,
            status=Enrollment.Status.PENDING,
        ).exists()
        if approved_ects >= MIN_SEMESTER_ECTS and not has_pending:
            raise ValidationError(
                'Bu dönem için ders seçiminiz tamamlanıp onaylanmıştır. Dönem değişmeden tekrar ders seçimi yapamazsınız.'
            )

        if term.is_registration_open:
            return

        now = get_current_time()
        if term.registration_start and now < term.registration_start:
            start_str = timezone.localtime(term.registration_start).strftime('%d.%m.%Y %H:%M')
            raise ValidationError(
                f"Ders seçim dönemi henüz başlamadı (Başlangıç: {start_str})."
            )
        if term.registration_end and now > term.registration_end:
            end_str = timezone.localtime(term.registration_end).strftime('%d.%m.%Y %H:%M')
            raise ValidationError(
                f"Ders seçim süresi sona erdi (Bitiş: {end_str}). "
                f"Yeni ders eklemek veya çıkarmak için yönetici tarafından tekrar kayda açılmanız gerekir."
            )
        raise ValidationError('Ders seçim dönemi şu anda kapalıdır.')

    @staticmethod
    def ensure_approval_window_open(term) -> None:
        """Verify admin approval window is currently open (after registration ends)."""
        if term is None or not term.is_active:
            raise ValidationError('Aktif olmayan döneme ait kayıt onaylanamaz.')
        if term.is_approval_open:
            return

        now = get_current_time()
        if term.is_registration_open:
            if term.registration_end:
                end_str = timezone.localtime(term.registration_end).strftime('%d.%m.%Y %H:%M')
                raise ValidationError(
                    f"Ders seçim dönemi devam ediyor (Bitiş: {end_str}). "
                    f"Yönetici onayları ders seçim süresi bittikten sonra açılır."
                )
            raise ValidationError('Ders seçim dönemi bitmeden onaylama yapılamaz.')

        if term.approval_start and now < term.approval_start:
            start_str = timezone.localtime(term.approval_start).strftime('%d.%m.%Y %H:%M')
            raise ValidationError(
                f"Yönetici onay dönemi henüz başlamadı (Başlangıç: {start_str})."
            )
        if term.approval_end and now > term.approval_end:
            end_str = timezone.localtime(term.approval_end).strftime('%d.%m.%Y %H:%M')
            raise ValidationError(
                f"Yönetici onay dönemi sona erdi (Bitiş: {end_str})."
            )
        raise ValidationError('Yönetici onay dönemi şu anda kapalıdır.')

    @staticmethod
    def submit_enrollment_request(student_profile, offering_id: int) -> Enrollment:
        """
        Submit a PENDING enrollment request after locking CourseOffering,
        checking registration window (or admin recall), duplicates, already-passed status,
        prerequisites, GPA-based ECTS ceiling (35/45), and immediately reserving quota.
        """
        with _sqlite_fallback_lock():
            return EnrollmentService._submit_enrollment_tx(student_profile, offering_id)

    @staticmethod
    @transaction.atomic
    def _submit_enrollment_tx(student_profile, offering_id: int) -> Enrollment:
        # Serialize submissions for different courses by the same student.
        StudentProfile.objects.select_for_update().get(pk=student_profile.pk)
        try:
            offering = (
                CourseOffering.objects.select_for_update()
                .select_related('course', 'term')
                .get(id=offering_id)
            )
        except CourseOffering.DoesNotExist as exc:
            raise ValidationError('Açılan ders bulunamadı.') from exc

        EnrollmentService.ensure_student_can_modify(student_profile, offering.term)

        student_dept = student_profile.resolved_department
        if (
            student_dept is not None
            and offering.course.department_id != student_dept.id
            and offering.course.course_type != Course.CourseType.ELECTIVE
        ):
            raise ValidationError(
                f"{offering.course.code} dersi {offering.course.department.name} bölümüne ait "
                f"zorunlu bir derstir; yalnızca kendi bölümünüzün derslerini veya seçmeli dersleri alabilirsiniz."
            )

        existing = Enrollment.objects.filter(
            student=student_profile,
            offering=offering,
        ).first()
        if existing and existing.status in (
            Enrollment.Status.PENDING,
            Enrollment.Status.APPROVED,
        ):
            raise ValidationError('Bu derse zaten aktif veya bekleyen bir başvurunuz var.')

        same_course_active = Enrollment.objects.filter(
            student=student_profile,
            offering__term=offering.term,
            offering__course=offering.course,
            status__in=[Enrollment.Status.PENDING, Enrollment.Status.APPROVED],
        ).exists()
        if same_course_active:
            raise ValidationError('Bu dersi aynı dönem içinde zaten seçtiniz.')

        EnrollmentService._check_prerequisites(student_profile, offering)
        check_schedule(student_profile, offering.term, offering)

        # Enforce GPA-based maximum semester ECTS limit (35 ECTS; 45 ECTS if GPA >= 3.00).
        gpa = get_student_gpa(student_profile)
        max_ects = max_ects_for_gpa(gpa)
        current_term_ects = sum(
            Enrollment.objects.filter(
                student=student_profile,
                offering__term=offering.term,
                status__in=[Enrollment.Status.PENDING, Enrollment.Status.APPROVED],
            ).values_list('offering__course__ects', flat=True)
        )
        projected_ects = current_term_ects + offering.course.ects
        if projected_ects > max_ects:
            gpa_text = f"{gpa:.2f}" if gpa is not None else "henüz hesaplanmadı"
            raise ValidationError(
                f"Dönemlik AKTS üst sınırı aşıldı ({projected_ects} / {max_ects} AKTS). "
                f"GANO: {gpa_text} olduğu için en fazla {max_ects} AKTS ders seçebilirsiniz "
                f"(3.00 ve üzeri GANO ile 45 AKTS, 3.00 altı için 35 AKTS)."
            )

        # Immediate seat reservation: both PENDING and APPROVED occupy quota.
        occupied_count = Enrollment.objects.filter(
            offering=offering,
            status__in=[Enrollment.Status.PENDING, Enrollment.Status.APPROVED],
        ).count()
        if occupied_count >= offering.quota:
            raise ValidationError('Kontenjan dolu.')

        if existing and existing.status == Enrollment.Status.REJECTED:
            existing.status = Enrollment.Status.PENDING
            existing.created_at = get_current_time()
            existing.save(update_fields=['status', 'created_at'])
            return existing

        return Enrollment.objects.create(
            student=student_profile,
            offering=offering,
            status=Enrollment.Status.PENDING,
        )

    @staticmethod
    def drop_enrollment(student_profile, enrollment_id: int) -> str:
        """
        Allow student to drop a PENDING course during registration period (or admin recall),
        immediately releasing the reserved quota seat.
        """
        with _sqlite_fallback_lock():
            return EnrollmentService._drop_enrollment_tx(student_profile, enrollment_id)

    @staticmethod
    @transaction.atomic
    def _drop_enrollment_tx(student_profile, enrollment_id: int) -> str:
        StudentProfile.objects.select_for_update().get(pk=student_profile.pk)
        try:
            enrollment = (
                Enrollment.objects.select_related('offering__course', 'offering__term')
                .get(id=enrollment_id, student=student_profile)
            )
        except Enrollment.DoesNotExist as exc:
            raise ValidationError('Ders kaydı bulunamadı.') from exc

        # Lock CourseOffering row so seat release is serialized with concurrent enrollments.
        CourseOffering.objects.select_for_update().get(id=enrollment.offering_id)
        enrollment.refresh_from_db()

        EnrollmentService.ensure_student_can_modify(student_profile, enrollment.offering.term)

        if enrollment.status == Enrollment.Status.APPROVED:
            raise ValidationError('Onaylanmış bir ders bırakılamaz.')

        if enrollment.status != Enrollment.Status.PENDING:
            raise ValidationError('Yalnızca onay bekleyen (PENDING) ders başvuruları çıkarılabilir.')

        course_code = enrollment.offering.course.code
        term = enrollment.offering.term
        enrollment.delete()

        # If dropping caused total term ECTS to fall below 30, revert finalized registration to draft.
        policy = get_student_ects_policy(student_profile, term)
        if not policy['meets_min_ects']:
            TermRegistration.objects.filter(
                student=student_profile,
                term=term,
                status=TermRegistration.Status.SUBMITTED,
            ).update(status=TermRegistration.Status.DRAFT, submitted_at=None)

        return course_code

    @staticmethod
    def finalize_term_registration(student_profile, term) -> TermRegistration:
        """Finalize semester registration after verifying window, mandatory 30 ECTS, and max cap."""
        with _sqlite_fallback_lock():
            return EnrollmentService._finalize_term_registration_tx(student_profile, term)

    @staticmethod
    @transaction.atomic
    def _finalize_term_registration_tx(student_profile, term) -> TermRegistration:
        StudentProfile.objects.select_for_update().get(pk=student_profile.pk)
        EnrollmentService.ensure_student_can_modify(student_profile, term)

        policy = get_student_ects_policy(student_profile, term)
        if policy['selected_ects'] < MIN_SEMESTER_ECTS:
            raise ValidationError(
                f"Dönemlik en az {MIN_SEMESTER_ECTS} AKTS ders seçimi zorunludur. "
                f"Mevcut seçiminiz: {policy['selected_ects']} AKTS "
                f"(en az {policy['missing_for_min']} AKTS daha ders eklemelisiniz)."
            )
        if policy['selected_ects'] > policy['max_ects']:
            raise ValidationError(
                f"Seçilen toplam AKTS ({policy['selected_ects']}) izin verilen üst sınırı "
                f"({policy['max_ects']} AKTS) aşıyor."
            )

        check_schedule(student_profile, term)
        registration, _ = TermRegistration.objects.get_or_create(
            student=student_profile,
            term=term,
        )
        registration.status = TermRegistration.Status.SUBMITTED
        registration.submitted_at = get_current_time()
        registration.reopen_until = None
        registration.save(update_fields=['status', 'submitted_at', 'reopen_until'])
        return registration

    @staticmethod
    def approve_student_registration(student_profile, term) -> list[Enrollment]:
        """
        Atomically approve ALL pending courses of a student at once during the approval window.
        Verifies mandatory 30 ECTS minimum, GPA-based ECTS ceiling, and course quotas.
        """
        with _sqlite_fallback_lock():
            return EnrollmentService._approve_student_registration_tx(student_profile, term)

    @staticmethod
    @transaction.atomic
    def _approve_student_registration_tx(student_profile, term) -> list[Enrollment]:
        StudentProfile.objects.select_for_update().get(pk=student_profile.pk)
        EnrollmentService.ensure_approval_window_open(term)

        pending_enrollments = list(
            Enrollment.objects.filter(
                student=student_profile,
                offering__term=term,
                status=Enrollment.Status.PENDING,
            )
            .select_related('offering__course')
            .order_by('offering_id')
        )
        if not pending_enrollments:
            raise ValidationError('Bu öğrencinin onay bekleyen dersi bulunmamaktadır.')

        policy = get_student_ects_policy(student_profile, term)
        if TermRegistration.objects.filter(
            student=student_profile, term=term, status=TermRegistration.Status.REVISION_REQUESTED,
        ).exists():
            raise ValidationError(
                'Öğrenci şu anda tekrar ders kaydı düzenleme aşamasındadır. '
                'Öğrenci kaydını yeniden kesinleştirip dondurduktan sonra onaylayabilirsiniz.'
            )
        if term.is_registration_open and not policy['is_finalized']:
            raise ValidationError(
                'Onay yapabilmek için öğrencinin önce ders seçimini kesinleştirip dondurması gerekir.'
            )
        if policy['selected_ects'] < MIN_SEMESTER_ECTS:
            raise ValidationError(
                f"Öğrencinin toplam seçimi zorunlu {MIN_SEMESTER_ECTS} AKTS sınırının altında "
                f"({policy['selected_ects']} AKTS). Onaylamak yerine öğrenciyi tekrar ders kaydına çağırın."
            )
        if policy['selected_ects'] > policy['max_ects']:
            raise ValidationError(
                f"Öğrencinin toplam seçimi ({policy['selected_ects']} AKTS) izin verilen üst sınırı "
                f"({policy['max_ects']} AKTS) aşıyor. Öğrenciyi tekrar ders kaydına çağırın."
            )

        # Lock all involved CourseOffering rows in deterministic order to avoid deadlocks.
        offering_ids = sorted({enr.offering_id for enr in pending_enrollments})
        locked_offerings = {
            off.id: off
            for off in CourseOffering.objects.select_for_update()
            .filter(id__in=offering_ids)
            .order_by('id')
        }

        check_schedule(student_profile, term)
        for enr in pending_enrollments:
            offering = locked_offerings[enr.offering_id]
            EnrollmentService._check_prerequisites(student_profile, offering)
            approved_count = Enrollment.objects.filter(
                offering=offering,
                status=Enrollment.Status.APPROVED,
            ).count()
            if approved_count >= offering.quota:
                raise ValidationError(
                    f"{offering.course.code} dersinin kontenjanı dolduğu için toplu onay yapılamadı."
                )

        for enr in pending_enrollments:
            enr.status = Enrollment.Status.APPROVED
            enr.save(update_fields=['status'])

        now = get_current_time()
        registration, _ = TermRegistration.objects.get_or_create(
            student=student_profile,
            term=term,
        )
        registration.status = TermRegistration.Status.APPROVED
        registration.approved_at = now
        registration.reopen_until = None
        registration.admin_note = ''
        registration.save(
            update_fields=['status', 'approved_at', 'reopen_until', 'admin_note']
        )
        return pending_enrollments

    @staticmethod
    def reopen_student_registration(
        student_profile,
        term,
        reason: str,
        hours: int = 24,
        revert_approved: bool = False,
    ) -> TermRegistration:
        """
        Recall a student so they can re-enter course selection even after the general
        registration window has closed. Optionally reverts ungraded APPROVED courses back to PENDING.
        """
        with _sqlite_fallback_lock():
            return EnrollmentService._reopen_student_registration_tx(
                student_profile, term, reason, hours, revert_approved
            )

    @staticmethod
    @transaction.atomic
    def _reopen_student_registration_tx(
        student_profile,
        term,
        reason: str,
        hours: int = 24,
        revert_approved: bool = False,
    ) -> TermRegistration:
        if term is None or not term.is_active:
            raise ValidationError('Yalnızca aktif dönem için özel kayıt izni açılabilir.')

        clean_reason = (reason or '').strip()
        if not clean_reason:
            raise ValidationError('Öğrenciyi tekrar ders kaydına çağırmak için gerekçe belirtmelisiniz.')

        if hours < 1 or hours > 168:
            raise ValidationError('Özel kayıt süresi 1 ile 168 saat arasında olmalıdır.')

        StudentProfile.objects.select_for_update().get(pk=student_profile.pk)
        if revert_approved:
            approved_enrs = Enrollment.objects.filter(
                student=student_profile,
                offering__term=term,
                status=Enrollment.Status.APPROVED,
            ).select_related('grade')
            for enr in approved_enrs:
                if getattr(enr, 'grade', None) is not None:
                    raise ValidationError(
                        f"{enr.offering.course.code} dersinde not girişi yapıldığı için onay geri alınamaz."
                    )
            approved_enrs.update(status=Enrollment.Status.PENDING)

        now = get_current_time()
        registration, _ = TermRegistration.objects.get_or_create(
            student=student_profile,
            term=term,
        )
        registration.status = TermRegistration.Status.REVISION_REQUESTED
        registration.reopen_until = now + timedelta(hours=hours)
        registration.admin_note = clean_reason[:255]
        registration.approved_at = None
        registration.save(
            update_fields=['status', 'reopen_until', 'admin_note', 'approved_at']
        )
        return registration

    @staticmethod
    def approve_enrollment_request(enrollment_id: int) -> Enrollment:
        """
        Approve a single PENDING enrollment under a pessimistic row lock on CourseOffering
        so concurrent approvals cannot exceed the course quota or student's ECTS cap.
        """
        with _sqlite_fallback_lock():
            return EnrollmentService._approve_enrollment_tx(enrollment_id)

    @staticmethod
    @transaction.atomic
    def _approve_enrollment_tx(enrollment_id: int) -> Enrollment:
        try:
            enrollment = Enrollment.objects.select_related(
                'offering', 'student'
            ).get(id=enrollment_id)
        except Enrollment.DoesNotExist as exc:
            raise ValidationError('Kayıt başvurusu bulunamadı.') from exc

        StudentProfile.objects.select_for_update().get(pk=enrollment.student_id)
        offering = (
            CourseOffering.objects.select_for_update()
            .select_related('term', 'course')
            .get(id=enrollment.offering_id)
        )

        # Re-read enrollment inside the offering lock to prevent stale state.
        try:
            enrollment.refresh_from_db()
        except Enrollment.DoesNotExist as exc:
            raise ValidationError('Kayıt başvurusu artık mevcut değil.') from exc

        EnrollmentService.ensure_approval_window_open(offering.term)

        if enrollment.status != Enrollment.Status.PENDING:
            raise ValidationError('Yalnızca beklemedeki (PENDING) başvurular onaylanabilir.')
        EnrollmentService._check_prerequisites(enrollment.student, offering)
        check_schedule(enrollment.student, offering.term, offering)

        gpa = get_student_gpa(enrollment.student)
        max_ects = max_ects_for_gpa(gpa)
        approved_ects = sum(
            Enrollment.objects.filter(
                student=enrollment.student,
                offering__term=offering.term,
                status=Enrollment.Status.APPROVED,
            ).values_list('offering__course__ects', flat=True)
        )
        if approved_ects + offering.course.ects > max_ects:
            raise ValidationError(
                f"Öğrencinin dönemlik AKTS üst sınırı ({max_ects} AKTS) aşıldığı için onaylanamadı."
            )

        approved_count = Enrollment.objects.filter(
            offering=offering,
            status=Enrollment.Status.APPROVED,
        ).count()
        if approved_count >= offering.quota:
            raise ValidationError('Kontenjan dolduğu için onaylanamadı.')

        enrollment.status = Enrollment.Status.APPROVED
        enrollment.save(update_fields=['status'])

        # If all pending courses for this term are now approved and >=30 ECTS is met,
        # synchronize TermRegistration to APPROVED so the student cannot re-select in the same term.
        remaining_pending = Enrollment.objects.filter(
            student=enrollment.student,
            offering__term=offering.term,
            status=Enrollment.Status.PENDING,
        ).exists()
        if not remaining_pending and (approved_ects + offering.course.ects) >= MIN_SEMESTER_ECTS:
            now = get_current_time()
            registration, _ = TermRegistration.objects.get_or_create(
                student=enrollment.student,
                term=offering.term,
            )
            registration.status = TermRegistration.Status.APPROVED
            registration.approved_at = now
            registration.reopen_until = None
            registration.save(update_fields=['status', 'approved_at', 'reopen_until'])
        return enrollment

    @staticmethod
    def reject_enrollment_request(enrollment_id: int) -> Enrollment:
        """Reject a PENDING enrollment request (releases its reserved quota seat)."""
        with _sqlite_fallback_lock():
            return EnrollmentService._reject_enrollment_tx(enrollment_id)

    @staticmethod
    @transaction.atomic
    def _reject_enrollment_tx(enrollment_id: int) -> Enrollment:
        try:
            enrollment = Enrollment.objects.select_related('offering__term').get(id=enrollment_id)
        except Enrollment.DoesNotExist as exc:
            raise ValidationError('Kayıt başvurusu bulunamadı.') from exc

        StudentProfile.objects.select_for_update().get(pk=enrollment.student_id)
        CourseOffering.objects.select_for_update().get(id=enrollment.offering_id)
        try:
            enrollment.refresh_from_db()
        except Enrollment.DoesNotExist as exc:
            raise ValidationError('Kayıt başvurusu artık mevcut değil.') from exc

        EnrollmentService.ensure_approval_window_open(enrollment.offering.term)

        if enrollment.status != Enrollment.Status.PENDING:
            raise ValidationError('Yalnızca beklemedeki (PENDING) başvurular reddedilebilir.')

        enrollment.status = Enrollment.Status.REJECTED
        enrollment.save(update_fields=['status'])
        return enrollment
