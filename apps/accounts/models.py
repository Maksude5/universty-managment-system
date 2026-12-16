from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom user model supporting STUDENT, ACADEMIC, and ADMIN roles."""

    class Role(models.TextChoices):
        STUDENT = 'STUDENT', 'Öğrenci'
        ACADEMIC = 'ACADEMIC', 'Akademisyen'
        ADMIN = 'ADMIN', 'Yönetici'

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.STUDENT,
        verbose_name='Rol',
    )
    department = models.ForeignKey(
        'academics.Department',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='admin_users',
        verbose_name='Sorumlu Bölüm',
        help_text='Bölüm yöneticisi için bölüm seçin; boş bırakılırsa tüm bölümlere erişir.',
    )

    @property
    def is_student(self) -> bool:
        return self.role == self.Role.STUDENT

    @property
    def is_academic(self) -> bool:
        return self.role == self.Role.ACADEMIC

    @property
    def is_admin_role(self) -> bool:
        return self.role == self.Role.ADMIN or self.is_superuser

    def __str__(self) -> str:
        full_name = self.get_full_name().strip()
        return f"{full_name or self.username} ({self.get_role_display()})"


class StudentProfile(models.Model):
    """Academic profile for students."""

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='student_profile',
        verbose_name='Kullanıcı',
    )
    department = models.ForeignKey(
        'academics.Department',
        on_delete=models.PROTECT,
        related_name='students',
        verbose_name='Bölüm',
    )
    student_number = models.CharField(
        max_length=20,
        unique=True,
        verbose_name='Öğrenci Numarası',
    )

    class Meta:
        verbose_name = 'Öğrenci Profili'
        verbose_name_plural = 'Öğrenci Profilleri'
        ordering = ['student_number']

    @property
    def resolved_department(self):
        """Return department matched from student_number code if available, else assigned department."""
        from apps.academics.models import Department

        inferred = Department.resolve_from_student_number(self.student_number)
        return inferred or self.department

    def save(self, *args, **kwargs):
        if not self.department_id and self.student_number:
            from apps.academics.models import Department

            inferred = Department.resolve_from_student_number(self.student_number)
            if inferred is not None:
                self.department = inferred
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        full_name = self.user.get_full_name().strip() or self.user.username
        return f"{self.student_number} - {full_name}"


class AcademicStaffProfile(models.Model):
    """Profile for academic instructors."""

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='staff_profile',
        verbose_name='Kullanıcı',
    )
    department = models.ForeignKey(
        'academics.Department',
        on_delete=models.PROTECT,
        related_name='staff',
        verbose_name='Bölüm',
    )
    title = models.CharField(
        max_length=50,
        default='Dr. Öğr. Üyesi',
        verbose_name='Ünvan',
    )

    class Meta:
        verbose_name = 'Akademik Personel Profili'
        verbose_name_plural = 'Akademik Personel Profilleri'
        ordering = ['user__last_name', 'user__first_name']

    def __str__(self) -> str:
        full_name = self.user.get_full_name().strip() or self.user.username
        return f"{self.title} {full_name}".strip()
