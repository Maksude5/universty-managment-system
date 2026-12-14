from collections import deque

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction


class Department(models.Model):
    """Academic department."""

    code = models.CharField(max_length=10, unique=True, verbose_name='Bölüm Kodu')
    name = models.CharField(max_length=120, verbose_name='Bölüm Adı')

    class Meta:
        verbose_name = 'Bölüm'
        verbose_name_plural = 'Bölümler'
        ordering = ['code']

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class AcademicTerm(models.Model):
    """Academic semester / term."""

    name = models.CharField(max_length=50, verbose_name='Dönem Adı')
    start_date = models.DateField(verbose_name='Başlangıç Tarihi')
    end_date = models.DateField(verbose_name='Bitiş Tarihi')
    is_active = models.BooleanField(default=False, verbose_name='Aktif Dönem')

    class Meta:
        verbose_name = 'Akademik Dönem'
        verbose_name_plural = 'Akademik Dönemler'
        ordering = ['-start_date']

    @transaction.atomic
    def save(self, *args, **kwargs):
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

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name='courses',
        verbose_name='Bölüm',
    )
    code = models.CharField(max_length=15, unique=True, verbose_name='Ders Kodu')
    title = models.CharField(max_length=200, verbose_name='Ders Adı')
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

    class Meta:
        verbose_name = 'Açılan Ders'
        verbose_name_plural = 'Açılan Dersler'
        unique_together = ('course', 'term')
        ordering = ['course__code']

    @property
    def approved_count(self) -> int:
        return self.enrollments.filter(status='APPROVED').count()

    @property
    def remaining_quota(self) -> int:
        return max(0, self.quota - self.approved_count)

    def __str__(self) -> str:
        return f"{self.course.code} - {self.course.title} ({self.term.name})"
