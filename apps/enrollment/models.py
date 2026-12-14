from django.db import models


class Enrollment(models.Model):
    """Course enrollment record with approval workflow."""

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
