from collections import deque

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction

from apps.academics.time_service import get_current_time


class Department(models.Model):
    """Academic department (supports numeric code matching student numbers, e.g. 555)."""

    code = models.CharField(max_length=10, unique=True, verbose_name='Bölüm Kodu')
    numeric_code = models.CharField(
        max_length=10,
        blank=True,
        db_index=True,
        verbose_name='Sayısal Bölüm Kodu',
        help_text='Öğrenci numarasındaki bölüm kodu (Örn: 2023555064 için 555)',
    )
    name = models.CharField(max_length=120, verbose_name='Bölüm Adı')
    faculty_name = models.CharField(
        max_length=120,
        default='Mühendislik Fakültesi',
        verbose_name='Fakülte Adı',
    )

    class Meta:
        verbose_name = 'Bölüm'
        verbose_name_plural = 'Bölümler'
        ordering = ['code']

    @staticmethod
    def extract_numeric_code(student_number: str) -> str:
        """Extract 3-digit department code from YYYY + DDD + NNN student numbers (e.g. '2023555064' -> '555')."""
        digits = ''.join(ch for ch in (student_number or '') if ch.isdigit())
        if len(digits) < 7:
            return ''
        return digits[4:7]

    @classmethod
    def resolve_from_student_number(cls, student_number: str):
        """
        Infer Department from standard Turkish university student number format
        YYYY + DDD + NNN (e.g. '2023555064' -> '555').
        """
        dept_digits = cls.extract_numeric_code(student_number)
        if not dept_digits:
            return None
        return cls.objects.filter(numeric_code=dept_digits).first()

    def __str__(self) -> str:
        if self.numeric_code:
            return f"{self.code} ({self.numeric_code}) - {self.name}"
        return f"{self.code} - {self.name}"


class AcademicTerm(models.Model):
    """Academic semester / term with course registration and admin approval windows."""

    name = models.CharField(max_length=50, verbose_name='Dönem Adı')
    start_date = models.DateField(verbose_name='Başlangıç Tarihi')
    end_date = models.DateField(verbose_name='Bitiş Tarihi')
    registration_start = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Ders Seçim Başlangıcı',
    )
    registration_end = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Ders Seçim Bitişi',
    )
    approval_start = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Yönetici Onay Başlangıcı',
    )
    approval_end = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Yönetici Onay Bitişi',
    )
    is_active = models.BooleanField(default=False, verbose_name='Aktif Dönem')

    class Meta:
        verbose_name = 'Akademik Dönem'
        verbose_name_plural = 'Akademik Dönemler'
        ordering = ['-start_date']

    def clean(self) -> None:
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError('Dönem bitişi başlangıçtan önce olamaz.')
        if (
            self.registration_start
            and self.registration_end
            and self.registration_end <= self.registration_start
        ):
            raise ValidationError('Ders seçim bitiş tarihi, başlangıç tarihinden sonra olmalıdır.')
        if (
            self.approval_start
            and self.approval_end
            and self.approval_end <= self.approval_start
        ):
            raise ValidationError('Yönetici onay bitiş tarihi, başlangıç tarihinden sonra olmalıdır.')
        if (
            self.registration_end
            and self.approval_start
            and self.approval_start < self.registration_end
        ):
            raise ValidationError(
                'Yönetici onay dönemi, ders seçim süresi bitmeden başlayamaz.'
            )

    @property
    def is_registration_open(self) -> bool:
        if not self.is_active:
            return False
        if self.registration_start is None and self.registration_end is None:
            return True
        now = get_current_time()
        if self.registration_start and now < self.registration_start:
            return False
        if self.registration_end and now > self.registration_end:
            return False
        return True

    @property
    def is_approval_open(self) -> bool:
        if not self.is_active:
            return False
        now = get_current_time()
        if self.approval_start is None and self.approval_end is None:
            if self.registration_end is not None:
                return now > self.registration_end
            return True
        if self.approval_start and now < self.approval_start:
            return False
        if self.approval_end and now > self.approval_end:
            return False
        return True

    @property
    def registration_phase(self) -> str:
        """Return REGISTRATION, APPROVAL, UPCOMING, or CLOSED."""
        if not self.is_active:
            return 'CLOSED'
        if self.is_registration_open:
            return 'REGISTRATION'
        if self.is_approval_open:
            return 'APPROVAL'
        now = get_current_time()
        if self.registration_start and now < self.registration_start:
            return 'UPCOMING'
        if self.approval_start and now < self.approval_start:
            return 'UPCOMING'
        return 'CLOSED'

    @property
    def registration_phase_display(self) -> str:
        labels = {
            'REGISTRATION': 'Ders Seçimi Açık',
            'APPROVAL': 'Yönetici Onay Dönemi',
            'UPCOMING': 'Kayıt / Onay Dönemi Bekleniyor',
            'CLOSED': 'Kayıt & Onay Süreci Kapalı',
        }
        return labels[self.registration_phase]

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.clean()
        if self.is_active:
            qs = AcademicTerm.objects.filter(is_active=True)
            if self.pk is not None:
                qs = qs.exclude(pk=self.pk)
            qs.update(is_active=False)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        status = ' (Aktif)' if self.is_active else ''
        return f"{self.name}{status}"


class Course(models.Model):
    """University course catalog item."""

    class CourseType(models.TextChoices):
        REQUIRED = 'REQUIRED', 'Zorunlu'
        ELECTIVE = 'ELECTIVE', 'Seçmeli'

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name='courses',
        verbose_name='Bölüm',
    )
    code = models.CharField(max_length=15, unique=True, verbose_name='Ders Kodu')
    title = models.CharField(max_length=200, verbose_name='Ders Adı')
    course_type = models.CharField(
        max_length=15,
        choices=CourseType.choices,
        default=CourseType.REQUIRED,
        verbose_name='Ders Türü',
    )
    credits = models.PositiveIntegerField(default=3, verbose_name='Kredi')
    ects = models.PositiveIntegerField(default=5, verbose_name='AKTS')

    class Meta:
        verbose_name = 'Ders'
        verbose_name_plural = 'Dersler'
        ordering = ['code']

    def __str__(self) -> str:
        return f"{self.code} - {self.title}"


class CoursePrerequisite(models.Model):
    """Directed Acyclic Graph (DAG) prerequisite relationship between courses."""

    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name='prerequisite_rules',
        verbose_name='Ders',
    )
    prerequisite_course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name='required_by',
        verbose_name='Ön Koşul Dersi',
    )
    min_grade = models.CharField(max_length=2, default='CC', verbose_name='Minimum Not')

    class Meta:
        verbose_name = 'Ders Ön Koşulu'
        verbose_name_plural = 'Ders Ön Koşulları'
        unique_together = ('course', 'prerequisite_course')

    def clean(self) -> None:
        super().clean()
        from apps.grades.services import LETTER_GRADE_POINTS

        self.min_grade = (self.min_grade or '').strip().upper()
        if self.min_grade not in LETTER_GRADE_POINTS or self.min_grade == 'FF':
            raise ValidationError({'min_grade': 'Geçerli bir geçme notu seçin (DD ile AA arası).'})
        if not self.course_id or not self.prerequisite_course_id:
            return

        if self.course_id == self.prerequisite_course_id:
            raise ValidationError('Bir ders kendisinin ön koşulu olamaz.')

        # BFS to verify that adding course -> prerequisite_course does not form a cycle.
        visited = set()
        queue = deque([self.prerequisite_course_id])
        while queue:
            current_course_id = queue.popleft()
            if current_course_id == self.course_id:
                raise ValidationError(
                    'Ön koşul ilişkisi ders grafında döngü (cycle) oluşturamaz.'
                )
            if current_course_id in visited:
                continue
            visited.add(current_course_id)

            qs = CoursePrerequisite.objects.filter(course_id=current_course_id)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            for next_id in qs.values_list('prerequisite_course_id', flat=True):
                if next_id not in visited:
                    queue.append(next_id)

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.course.code} <- {self.prerequisite_course.code} (Min: {self.min_grade})"


class CourseOffering(models.Model):
    """A course offered in a specific academic term by an instructor."""

    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name='offerings',
        verbose_name='Ders',
    )
    term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.CASCADE,
        related_name='offerings',
        verbose_name='Dönem',
    )
    instructor = models.ForeignKey(
        'accounts.AcademicStaffProfile',
        on_delete=models.PROTECT,
        related_name='offerings',
        verbose_name='Öğretim Üyesi',
    )
    quota = models.PositiveIntegerField(
        default=30,
        validators=[MinValueValidator(1)],
        verbose_name='Kontenjan',
    )
    midterm_weight = models.PositiveIntegerField(
        default=40,
        validators=[MinValueValidator(0)],
        verbose_name='Vize Ağırlığı (%)',
    )
    final_weight = models.PositiveIntegerField(
        default=60,
        validators=[MinValueValidator(0)],
        verbose_name='Final Ağırlığı (%)',
    )

    class Meta:
        verbose_name = 'Açılan Ders'
        verbose_name_plural = 'Açılan Dersler'
        unique_together = ('course', 'term')
        ordering = ['course__code']

    def clean(self) -> None:
        super().clean()
        if self.quota is None or self.quota < 1:
            raise ValidationError({'quota': 'Kontenjan en az 1 olmalıdır.'})
        if self.pk and self.quota < self.occupied_count:
            raise ValidationError({'quota': 'Kontenjan, onaylı ve bekleyen kayıt toplamından az olamaz.'})
        weights = (self.midterm_weight, self.final_weight)
        if any(w is None or not 0 <= w <= 100 for w in weights) or sum(weights) != 100:
            raise ValidationError('Vize ve final ağırlıklarının toplamı 100 olmalıdır.')

    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self._state.adding:
            CourseOffering.objects.select_for_update().only('pk').order_by().get(pk=self.pk)
        self.clean()
        super().save(*args, **kwargs)

    @property
    def approved_count(self) -> int:
        return self.enrollments.filter(status='APPROVED').count()

    @property
    def occupied_count(self) -> int:
        """Both PENDING and APPROVED enrollments immediately reserve quota."""
        return self.enrollments.filter(status__in=['PENDING', 'APPROVED']).count()

    @property
    def remaining_quota(self) -> int:
        return max(0, self.quota - self.occupied_count)

    def __str__(self) -> str:
        return f"{self.course.code} - {self.course.title} ({self.term.name})"


class CourseMeeting(models.Model):
    class Day(models.IntegerChoices):
        MON = 1, 'Pazartesi'
        TUE = 2, 'Salı'
        WED = 3, 'Çarşamba'
        THU = 4, 'Perşembe'
        FRI = 5, 'Cuma'
        SAT = 6, 'Cumartesi'
        SUN = 7, 'Pazar'

    offering = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name='meetings')
    day = models.PositiveSmallIntegerField(choices=Day.choices, verbose_name='Gün')
    start_time = models.TimeField(verbose_name='Başlangıç')
    end_time = models.TimeField(verbose_name='Bitiş')
    room = models.CharField(max_length=80, blank=True, verbose_name='Derslik')

    class Meta:
        verbose_name = 'Haftalık ders saati'
        verbose_name_plural = 'Haftalık ders saatleri'
        ordering = ['day', 'start_time', 'pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(day__range=(1, 7)), name='meeting_weekday_valid'),
            models.CheckConstraint(
                condition=models.Q(end_time__gt=models.F('start_time')),
                name='meeting_end_after_start',
                violation_error_message='Bitiş saati başlangıçtan sonra olmalıdır.',
            ),
            models.UniqueConstraint(
                fields=['offering', 'day', 'start_time'], name='unique_offering_meeting_start',
            ),
        ]

    def __str__(self):
        return f'{self.get_day_display()} {self.start_time:%H:%M} – {self.end_time:%H:%M}'
