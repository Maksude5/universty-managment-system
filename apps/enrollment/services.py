import threading
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import connection, transaction

from apps.academics.models import CourseOffering, CoursePrerequisite
from apps.enrollment.models import Enrollment
from apps.grades.models import Grade

# SQLite does not enforce row-level SELECT ... FOR UPDATE locks across threads
# and raises OperationalError on concurrent write upgrades. When running in SQLite
# fallback mode, serialize critical enrollment transactions in-process; on
# PostgreSQL, native row-level select_for_update() handles concurrency directly.
_SQLITE_TX_LOCK = threading.RLock()


@contextmanager
def _sqlite_fallback_lock():
    if connection.vendor == 'sqlite':
        with _SQLITE_TX_LOCK:
            yield
    else:
        yield


class EnrollmentService:
    """Concurrency-safe course enrollment and approval service."""
    @staticmethod
    def _check_prerequisites(student_profile, offering):
        prerequisites = CoursePrerequisite.objects.filter(
            course=offering.course
        ).select_related('prerequisite_course')

        for prereq in prerequisites:
            passed = Grade.objects.filter(
                enrollment__student=student_profile,
                enrollment__offering__course=prereq.prerequisite_course,
                is_passed=True,
            ).exists()

            if not passed:
                raise ValidationError(
                    f"Ön koşul sağlanmadı: {prereq.prerequisite_course.code} dersini geçmeniz gerekiyor."
                )


    @staticmethod
    def submit_enrollment_request(student_profile, offering_id: int) -> Enrollment:
        """
        Submit a PENDING enrollment request after locking the CourseOffering row,
        checking active term, duplicates, passed prerequisites, and quota.
        """
        with _sqlite_fallback_lock():
            return EnrollmentService._submit_enrollment_tx(student_profile, offering_id)

    @staticmethod
    @transaction.atomic
    def _submit_enrollment_tx(student_profile, offering_id: int) -> Enrollment:
        try:
            offering = (
                CourseOffering.objects.select_for_update()
                .select_related('course', 'term')
                .get(id=offering_id)
            )
        except CourseOffering.DoesNotExist as exc:
            raise ValidationError('Açılan ders bulunamadı.') from exc

        if not offering.term.is_active:
            raise ValidationError('Bu dersin bağlı olduğu akademik dönem aktif değildir.')

        existing = Enrollment.objects.filter(
            student=student_profile,
            offering=offering,
        ).first()
        if existing and existing.status in (
            Enrollment.Status.PENDING,
            Enrollment.Status.APPROVED,
        ):
            raise ValidationError('Bu derse zaten aktif veya bekleyen bir başvurunuz var.')

        EnrollmentService._check_prerequisites(student_profile, offering)
        approved_count = Enrollment.objects.filter(
            offering=offering,
            status=Enrollment.Status.APPROVED,
        ).count()
        if approved_count >= offering.quota:
            raise ValidationError('Kontenjan dolu.')

        if existing and existing.status == Enrollment.Status.REJECTED:
            existing.status = Enrollment.Status.PENDING
            existing.save(update_fields=['status'])
            return existing

        return Enrollment.objects.create(
            student=student_profile,
            offering=offering,
            status=Enrollment.Status.PENDING,
        )

    @staticmethod
    def approve_enrollment_request(enrollment_id: int) -> Enrollment:
        """
        Approve a PENDING enrollment under a pessimistic row lock on CourseOffering
        so concurrent approvals cannot exceed the course quota.
        """
        with _sqlite_fallback_lock():
            return EnrollmentService._approve_enrollment_tx(enrollment_id)

    @staticmethod
    @transaction.atomic
    def _approve_enrollment_tx(enrollment_id: int) -> Enrollment:
        try:
            enrollment = Enrollment.objects.select_related('offering').get(id=enrollment_id)
        except Enrollment.DoesNotExist as exc:
            raise ValidationError('Kayıt başvurusu bulunamadı.') from exc

        offering = (
            CourseOffering.objects.select_for_update()
            .select_related('term', 'course')
            .get(id=enrollment.offering_id)
        )

        # Re-read enrollment inside the offering lock to prevent stale state.
        enrollment.refresh_from_db()

        if not offering.term.is_active:
            raise ValidationError('Aktif olmayan döneme ait kayıt onaylanamaz.')

        if enrollment.status != Enrollment.Status.PENDING:
            raise ValidationError('Yalnızca beklemedeki (PENDING) başvurular onaylanabilir.')
        EnrollmentService._check_prerequisites(enrollment.student, offering)

        approved_count = Enrollment.objects.filter(
            offering=offering,
            status=Enrollment.Status.APPROVED,
        ).count()
        if approved_count >= offering.quota:
            raise ValidationError('Kontenjan dolduğu için onaylanamadı.')

        enrollment.status = Enrollment.Status.APPROVED
        enrollment.save(update_fields=['status'])
        return enrollment

    @staticmethod
    def reject_enrollment_request(enrollment_id: int) -> Enrollment:
        """Reject a PENDING enrollment request."""
        with _sqlite_fallback_lock():
            return EnrollmentService._reject_enrollment_tx(enrollment_id)

    @staticmethod
    @transaction.atomic
    def _reject_enrollment_tx(enrollment_id: int) -> Enrollment:
        try:
            enrollment = Enrollment.objects.select_for_update().get(id=enrollment_id)
        except Enrollment.DoesNotExist as exc:
            raise ValidationError('Kayıt başvurusu bulunamadı.') from exc

        if enrollment.status != Enrollment.Status.PENDING:
            raise ValidationError('Yalnızca beklemedeki (PENDING) başvurular reddedilebilir.')

        enrollment.status = Enrollment.Status.REJECTED
        enrollment.save(update_fields=['status'])
        return enrollment
