from django.db import models


class AttendanceSession(models.Model):
    """A single class session for attendance tracking."""

    offering = models.ForeignKey(
        'academics.CourseOffering',
        on_delete=models.CASCADE,
        related_name='sessions',
        verbose_name='Açılan Ders',
    )
    session_date = models.DateField(verbose_name='Oturum Tarihi')
    sequence = models.PositiveIntegerField(verbose_name='Hafta / Oturum Sırası')

    class Meta:
        verbose_name = 'Yoklama Oturumu'
        verbose_name_plural = 'Yoklama Oturumları'
        unique_together = ('offering', 'sequence')
        ordering = ['offering', 'sequence']

    def __str__(self) -> str:
        return f"{self.offering.course.code} - Hafta {self.sequence} ({self.session_date})"


class AttendanceRecord(models.Model):
    """Student attendance status for a specific session."""

    class Status(models.TextChoices):
        PRESENT = 'PRESENT', 'Geldi'
        ABSENT = 'ABSENT', 'Gelmedi'
        EXCUSED = 'EXCUSED', 'İzinli'

    session = models.ForeignKey(
        AttendanceSession,
        on_delete=models.CASCADE,
        related_name='records',
        verbose_name='Oturum',
    )
    student = models.ForeignKey(
        'accounts.StudentProfile',
        on_delete=models.CASCADE,
        related_name='attendance_records',
        verbose_name='Öğrenci',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PRESENT,
        verbose_name='Katılım Durumu',
    )

    class Meta:
        verbose_name = 'Yoklama Kaydı'
        verbose_name_plural = 'Yoklama Kayıtları'
        unique_together = ('session', 'student')
        ordering = ['session__sequence', 'student__student_number']

    def __str__(self) -> str:
        return f"{self.student.student_number} - {self.session} ({self.get_status_display()})"
