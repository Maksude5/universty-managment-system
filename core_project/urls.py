"""
URL configuration for core_project.
"""
from django.contrib import admin
from django.urls import path

admin.site.site_header = 'UMS - Sistem Yönetimi'
admin.site.site_title = 'UMS Yönetim'
admin.site.index_title = 'Sistem Yönetim Paneli'

from apps.accounts.views import login_view, logout_view
from apps.attendance.views import staff_attendance_entry_view
from apps.dashboard.views import (
    admin_dashboard_view,
    home_redirect_view,
    staff_dashboard_view,
    student_dashboard_view,
)
from apps.enrollment.timetable import student_timetable
from apps.enrollment.views import (
    admin_enrollment_approvals_view,
    admin_student_enrollments_view,
    student_course_select_view,
    student_my_courses_view,
)
from apps.grades.views import (
    admin_grade_change_requests_view,
    staff_course_list_view,
    staff_grade_entry_view,
    student_grades_attendance_view,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', home_redirect_view, name='home'),
    path('login/', login_view, name='login'),
    path('logout/', logout_view, name='logout'),
    path('dashboard/admin/', admin_dashboard_view, name='admin_dashboard'),
    path('dashboard/staff/', staff_dashboard_view, name='staff_dashboard'),
    path('dashboard/student/', student_dashboard_view, name='student_dashboard'),
    # Student routes
    path('student/timetable/', student_timetable, name='student_timetable'),
    path('student/courses/', student_course_select_view, name='student_course_select'),
    path('student/my-courses/', student_my_courses_view, name='student_my_courses'),
    path(
        'student/grades-attendance/',
        student_grades_attendance_view,
        name='student_grades_attendance',
    ),
    # Academic staff routes
    path('staff/courses/', staff_course_list_view, name='staff_course_list'),
    path(
        'staff/courses/<int:offering_id>/grades/',
        staff_grade_entry_view,
        name='staff_grade_entry',
    ),
    path(
        'staff/courses/<int:offering_id>/attendance/',
        staff_attendance_entry_view,
        name='staff_attendance_entry',
    ),
    # Admin approval routes
    path(
        'admin-panel/approvals/',
        admin_enrollment_approvals_view,
        name='admin_enrollment_approvals',
    ),
    path(
        'admin-panel/approvals/student/<int:student_id>/',
        admin_student_enrollments_view,
        name='admin_student_enrollments',
    ),
    path(
        'admin-panel/grade-requests/',
        admin_grade_change_requests_view,
        name='admin_grade_change_requests',
    ),
]
