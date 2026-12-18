from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

FINAL_PASS_THRESHOLD = 50


class Grade(models.Model):
    """Student grade record with midterm/final breakdown, absent flags, and approval locks."""

    enrollment = models.OneToOneField(
        'enrollment.Enrollment',
        on_delete=models.CASCADE,
        related_name='grade',
        verbose_name='Ders Kaydı',
    )
    midterm_score = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name='Vize Notu',
    )
    midterm_absent = models.BooleanField(
        default=False,
        verbose_name='Vizeye Girmedi (G)',
    )
    final_score = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name='Final Notu',
    )
    final_absent = models.BooleanField(
        default=False,
        verbose_name='Finale Girmedi (G)',
    )
    score = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name='Başarı Puanı',
    )
    midterm_approved = models.BooleanField(
        default=False,
        verbose_name='Vize Onaylandı (Kilitli)',
    )
    midterm_approved_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Vize Onay Tarihi',
    )
    midterm_edit_unlocked = models.BooleanField(
        default=False,
        verbose_name='Vize Değişiklik İzni Açık',
    )
    final_approved = models.BooleanField(
        default=False,
        verbose_name='Final Onaylandı (Kilitli)',
    )
    final_approved_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Final Onay Tarihi',
    )
    final_edit_unlocked = models.BooleanField(
        default=False,
        verbose_name='Final Değişiklik İzni Açık',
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

    @property
    def has_midterm_entry(self) -> bool:
        return self.midterm_score is not None or self.midterm_absent

    @property
    def has_final_entry(self) -> bool:
        return self.final_score is not None or self.final_absent

    @property
    def effective_midterm_score(self) -> int | None:
        if self.midterm_absent:
            return 0
        return self.midterm_score

    @property
    def effective_final_score(self) -> int | None:
        if self.final_absent:
            return 0
        return self.final_score

    @property
    def midterm_display(self) -> str:
        if self.midterm_absent:
            return 'G (Girmedi)'
        if self.midterm_score is not None:
            return str(self.midterm_score)
        return '-'

    @property
    def final_display(self) -> str:
        if self.final_absent:
            return 'G (Girmedi)'
        if self.final_score is not None:
            return str(self.final_score)
        return '-'

    @property
    def subtotal_score(self) -> Decimal | None:
        """
        Return weighted running subtotal:
        - If both midterm and final exist: full weighted score (0-100)
        - If only midterm exists: midterm weighted contribution (e.g., score * 40%)
        - Legacy score-only records: score as Decimal
        """
        offering = self.enrollment.offering
        mw = Decimal(offering.midterm_weight)
        fw = Decimal(offering.final_weight)
        if self.has_midterm_entry and self.has_final_entry:
            val = (
                Decimal(self.effective_midterm_score) * mw
                + Decimal(self.effective_final_score) * fw
            ) / Decimal(100)
            return val.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        if self.has_midterm_entry:
            val = (Decimal(self.effective_midterm_score) * mw) / Decimal(100)
            return val.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        if self.score is not None:
            return Decimal(self.score).quantize(Decimal('0.1'))
        return None

    @property
    def is_midterm_locked(self) -> bool:
        return self.midterm_approved and not self.midterm_edit_unlocked

    @property
    def is_final_locked(self) -> bool:
        return self.final_approved and not self.final_edit_unlocked

    @property
    def is_finalized(self) -> bool:
        """Only locked exam results and historical score-only records are official."""
        if not self.letter or self.score is None:
            return False
        if not self.has_midterm_entry and not self.has_final_entry:
            return not (self.midterm_edit_unlocked or self.final_edit_unlocked)
        return self.is_midterm_locked and self.is_final_locked

    @property
    def course_letter(self):
        """Keep exam marks intact when attendance is corrected after grading."""
        from .services import attendance_failures

        if self.is_finalized and attendance_failures([self.enrollment]):
            return 'DZ'
        return self.letter

    @property
    def failed_by_final_threshold(self) -> bool:
        return (
            self.has_midterm_entry
            and self.has_final_entry
            and (self.final_absent or (self.final_score is not None and self.final_score < FINAL_PASS_THRESHOLD))
        )

    def _validate_bound(self, value, label: str) -> None:
        if value is not None and (value < 0 or value > 100):
            raise ValidationError(f'{label} 0 ile 100 arasında olmalıdır.')

    def save(self, *args, **kwargs):
        if self.midterm_absent:
            self.midterm_score = None
        if self.final_absent:
            self.final_score = None

        self._validate_bound(self.midterm_score, 'Vize notu')
        self._validate_bound(self.final_score, 'Final notu')

        if self.has_midterm_entry and self.has_final_entry:
            offering = self.enrollment.offering
            mw = Decimal(offering.midterm_weight)
            fw = Decimal(offering.final_weight)
            weighted = (
                Decimal(self.effective_midterm_score) * mw
                + Decimal(self.effective_final_score) * fw
            ) / Decimal(100)
            self.score = int(weighted.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            if self.final_absent or self.effective_final_score < FINAL_PASS_THRESHOLD:
                self.letter, self.is_passed = 'FF', False
            else:
                self.letter, self.is_passed = self.compute_letter_and_pass(self.score)
        elif self.has_midterm_entry or self.has_final_entry:
            self.score = None
            self.letter = ''
            self.is_passed = False
        else:
            if self.score is None or self.score < 0 or self.score > 100:
                raise ValidationError('Not 0 ile 100 arasında olmalıdır.')
            self.letter, self.is_passed = self.compute_letter_and_pass(self.score)

        super().save(*args, **kwargs)

    def __str__(self) -> str:
        code = self.enrollment.offering.course.code
        stu = self.enrollment.student.student_number
        if self.letter:
            return f"{stu} - {code}: {self.score} ({self.letter})"
        if self.has_midterm_entry:
            return f"{stu} - {code}: Vize {self.midterm_display} (Final bekleniyor)"
        return f"{stu} - {code}: Beklemede"


class GradeChangeRequest(models.Model):
    """Instructor request to unlock/modify an approved (locked) exam score."""

    class ExamType(models.TextChoices):
        MIDTERM = 'MIDTERM', 'Vize'
        FINAL = 'FINAL', 'Final'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Beklemede'
        APPROVED = 'APPROVED', 'İzin Verildi'
        REJECTED = 'REJECTED', 'Reddedildi'

    grade = models.ForeignKey(
        Grade,
        on_delete=models.CASCADE,
        related_name='change_requests',
        verbose_name='Not Kaydı',
    )
    exam_type = models.CharField(
        max_length=10,
        choices=ExamType.choices,
        default=ExamType.MIDTERM,
        verbose_name='Sınav Türü',
    )
    requested_by = models.ForeignKey(
        'accounts.AcademicStaffProfile',
        on_delete=models.CASCADE,
        related_name='grade_change_requests',
        verbose_name='Talep Eden Akademisyen',
    )
    current_score = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='Mevcut Not',
    )
    requested_score = models.PositiveIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name='Önerilen Yeni Not',
    )
    reason = models.TextField(verbose_name='Değişiklik Gerekçesi')
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='Durum',
    )
    reviewed_by = models.ForeignKey(
        'accounts.User',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reviewed_grade_requests',
        verbose_name='Değerlendiren Yönetici',
    )
    admin_note = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Yönetici Notu',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Talep Tarihi')
    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Değerlendirme Tarihi',
    )

    class Meta:
        verbose_name = 'Not Değişiklik İzni Talebi'
        verbose_name_plural = 'Not Değişiklik İzni Talepleri'
        ordering = ['-created_at']

    def __str__(self) -> str:
        stu = self.grade.enrollment.student.student_number
        course = self.grade.enrollment.offering.course.code
        return f"{stu} - {course} ({self.get_exam_type_display()}: {self.current_score} -> {self.requested_score})"
