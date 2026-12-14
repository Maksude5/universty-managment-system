from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Grade(models.Model):
    """Student grade record for an approved enrollment."""

    enrollment = models.OneToOneField(
        'enrollment.Enrollment',
        on_delete=models.CASCADE,
        related_name='grade',
        verbose_name='Ders Kaydı',
    )
    score = models.PositiveIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name='Puan',
    )
    letter = models.CharField(max_length=2, blank=True, verbose_name='Harf Notu')
    is_passed = models.BooleanField(default=False, verbose_name='Geçti mi?')

    class Meta:
        verbose_name = 'Not'
        verbose_name_plural = 'Notlar'

    @staticmethod
    def compute_letter_and_pass(score: int) -> tuple[str, bool]:
        if score >= 90:
            return 'AA', True
        if score >= 85:
            return 'BA', True
        if score >= 80:
            return 'BB', True
        if score >= 75:
            return 'CB', True
        if score >= 70:
            return 'CC', True
        if score >= 65:
            return 'DC', True
        if score >= 60:
            return 'DD', True
        return 'FF', False

    def save(self, *args, **kwargs):
        if self.score is None or self.score < 0 or self.score > 100:
            raise ValidationError('Not 0 ile 100 arasında olmalıdır.')
        self.letter, self.is_passed = self.compute_letter_and_pass(self.score)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.enrollment.student.student_number} - {self.enrollment.offering.course.code}: {self.score} ({self.letter})"
