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
    )
    course = models.ForeignKey(
        'academics.Course',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='announcements',
        verbose_name='İlgili Ders (Opsiyonel)',
    )
    target_student = models.ForeignKey(
        'accounts.StudentProfile',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='personal_announcements',
        verbose_name='Hedef Öğrenci (Kişisel Duyuru)',
    )
    is_active = models.BooleanField(default=True, verbose_name='Yayında')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Yayın Tarihi')

    class Meta:
        verbose_name = 'Duyuru'
        verbose_name_plural = 'Duyurular'
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f"[{self.get_category_display()}] {self.title}"
