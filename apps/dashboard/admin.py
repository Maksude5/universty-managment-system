from django.contrib import admin

from .models import Announcement


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'department', 'course', 'is_active', 'created_at')
    list_filter = ('category', 'is_active', 'department')
    search_fields = ('title', 'body')
