from django.core.exceptions import ValidationError
from django.db import models


class Announcement(models.Model):
    """University, course, or personal announcement shown on the student dashboard."""

    class Category(models.TextChoices):
        GENERAL = 'GENERAL', 'Genel Duyuru'
        COURSE = 'COURSE', 'Ders Duyurusu'
        PERSONAL = 'PERSONAL', 'Kişisel Duyuru'

    title = models.CharField(max_length=180, verbose_name='Başlık')
    body = models.TextField(verbose_name='İçerik')
    category = models.CharField(
        max_length=15,
        choices=Category.choices,
        default=Category.GENERAL,
        verbose_name='Kategori',
    )
    department = models.ForeignKey(
        'academics.Department',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='announcements',
        verbose_name='Bölüm (Boşsa Tüm Bölümler)',
        help_text='Genel duyuruda seçilirse yalnızca bu bölüm görür; boş bırakılırsa tüm öğrenciler görür.',
    )
    course = models.ForeignKey(
        'academics.Course',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='announcements',
        verbose_name='İlgili Ders',
        help_text='Ders duyurusu yalnızca bu derse aktif dönemde kayıtlı öğrencilere gösterilir.',
    )
    target_student = models.ForeignKey(
        'accounts.StudentProfile',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='personal_announcements',
        verbose_name='Hedef Öğrenci (Kişisel Duyuru)',
        help_text='Kişisel duyuru yalnızca seçilen öğrenciye gösterilir.',
    )
    is_active = models.BooleanField(default=True, verbose_name='Yayında')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Yayın Tarihi')

    class Meta:
        verbose_name = 'Duyuru'
        verbose_name_plural = 'Duyurular'
        ordering = ['-created_at']

    def clean(self):
        super().clean()
        errors = {}
        if self.category == self.Category.GENERAL:
            if self.course_id:
                errors['course'] = 'Genel duyuruda ders seçilemez; ders duyurusu kategorisini seçin.'
            if self.target_student_id:
                errors['target_student'] = 'Genel duyuruda hedef öğrenci seçilemez; kişisel duyuru kategorisini seçin.'
        elif self.category == self.Category.COURSE:
            if not self.course_id:
                errors['course'] = 'Ders duyurusu için bir ders seçin.'
            if self.target_student_id:
                errors['target_student'] = 'Ders duyurusunda hedef öğrenci seçilemez.'
        elif self.category == self.Category.PERSONAL:
            if not self.target_student_id:
                errors['target_student'] = 'Kişisel duyuru için bir hedef öğrenci seçin.'
            if self.course_id:
                errors['course'] = 'Kişisel duyuruda ders seçilemez.'
            if self.department_id:
                errors['department'] = 'Kişisel duyuruda bölüm seçilemez; hedef öğrenci alanını kullanın.'
        if errors:
            raise ValidationError(errors)

    def __str__(self) -> str:
        return f"[{self.get_category_display()}] {self.title}"
