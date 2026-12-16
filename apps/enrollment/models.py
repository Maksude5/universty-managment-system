from django.db import models

from apps.academics.time_service import get_current_time


class Enrollment(models.Model):
    """Course enrollment record with approval workflow and immediate seat reservation."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Beklemede'
        APPROVED = 'APPROVED', 'Onaylandı'
        REJECTED = 'REJECTED', 'Reddedildi'

    student = models.ForeignKey(
        'accounts.StudentProfile',
        on_delete=models.CASCADE,
        related_name='enrollments',
        verbose_name='Öğrenci',
    )
    offering = models.ForeignKey(
        'academics.CourseOffering',
        on_delete=models.CASCADE,
        related_name='enrollments',
        verbose_name='Açılan Ders',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='Durum',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Başvuru Tarihi')

    class Meta:
        verbose_name = 'Ders Kaydı'
        verbose_name_plural = 'Ders Kayıtları'
        unique_together = ('student', 'offering')
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f"{self.student.student_number} -> {self.offering.course.code} ({self.get_status_display()})"


class TermRegistration(models.Model):
    """
    Tracks a student's semester registration lifecycle:
    DRAFT -> SUBMITTED (>=30 ECTS) -> APPROVED (all courses approved at once)
    or REVISION_REQUESTED (recalled by admin with a personal window to fix selections).
    """

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Taslak (Eksik AKTS)'
        SUBMITTED = 'SUBMITTED', 'Kesinleştirildi (Onay Bekliyor)'
        APPROVED = 'APPROVED', 'Dönem Kaydı Onaylandı'
        REVISION_REQUESTED = 'REVISION_REQUESTED', 'Tekrar Kayda Açıldı (Yönetici Çağrısı)'

    student = models.ForeignKey(
        'accounts.StudentProfile',
        on_delete=models.CASCADE,
        related_name='term_registrations',
        verbose_name='Öğrenci',
    )
    term = models.ForeignKey(
        'academics.AcademicTerm',
        on_delete=models.CASCADE,
        related_name='student_registrations',
        verbose_name='Akademik Dönem',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        verbose_name='Kayıt Durumu',
    )
    submitted_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Kesinleştirme Tarihi',
    )
    approved_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Yönetici Onay Tarihi',
    )
    reopen_until = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Özel Kayıt Bitiş Tarihi',
    )
    admin_note = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Yönetici Notu / Çağrı Gerekçesi',
    )

    class Meta:
        verbose_name = 'Dönem Ders Kayıt Onayı'
        verbose_name_plural = 'Dönem Ders Kayıt Onayları'
        unique_together = ('student', 'term')
        ordering = ['-term__start_date']

    @property
    def is_reopened_for_student(self) -> bool:
        if self.status != self.Status.REVISION_REQUESTED:
            return False
        if self.reopen_until is None:
            return True
        return get_current_time() <= self.reopen_until

    def __str__(self) -> str:
        return f"{self.student.student_number} - {self.term.name} ({self.get_status_display()})"
