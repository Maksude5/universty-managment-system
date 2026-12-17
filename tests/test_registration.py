from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import AcademicTerm, Course, CourseOffering, Department
from apps.accounts.models import AcademicStaffProfile, StudentProfile, User
from apps.enrollment.models import Enrollment
from apps.enrollment.services import EnrollmentService


class RegistrationTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.term = AcademicTerm.objects.create(
            name='Güz', is_active=True, start_date=today, end_date=today + timedelta(days=90),
        )
        dept = Department.objects.create(code='CEN', name='Bilgisayar')
        self.student = StudentProfile.objects.create(
            user=User.objects.create(username='student', role='STUDENT'),
            student_number='1001', department=dept,
        )
        teacher = AcademicStaffProfile.objects.create(
            user=User.objects.create(username='teacher', role='ACADEMIC'), department=dept,
        )
        self.offering = CourseOffering.objects.create(
            course=Course.objects.create(code='CEN201', title='Veri Yapıları', department=dept),
            instructor=teacher, term=self.term, quota=10,
        )

    def submit(self):
        return EnrollmentService.submit_enrollment_request(self.student, self.offering.pk)

    def test_duplicate_application_preserves_original_registration(self):
        original = self.submit()
        for status in ('PENDING', 'APPROVED'):
            original.status = status
            original.save()
            with self.assertRaisesMessage(ValidationError, 'zaten aktif'):
                self.submit()
            self.assertEqual(Enrollment.objects.get().status, status)

    def test_student_cannot_drop_another_students_request(self):
        original = self.submit()
        other = StudentProfile.objects.create(
            user=User.objects.create(username='other', role='STUDENT'),
            student_number='1002', department=self.student.department,
        )
        with self.assertRaises(ValidationError):
            EnrollmentService.drop_enrollment(other, original.pk)
        original.refresh_from_db()
        self.assertEqual(original.status, 'PENDING')

    def test_student_cannot_drop_approved_course(self):
        original = Enrollment.objects.create(
            student=self.student, offering=self.offering, status='APPROVED',
        )
        with self.assertRaises(ValidationError):
            EnrollmentService.drop_enrollment(self.student, original.pk)
        original.refresh_from_db()
        self.assertEqual(original.status, 'APPROVED')

    def test_reapplication_reuses_rejected_record(self):
        rejected = Enrollment.objects.create(
            student=self.student, offering=self.offering, status='REJECTED',
        )
        request = self.submit()
        self.assertEqual(request.pk, rejected.pk)
        self.assertEqual(Enrollment.objects.get().status, 'PENDING')

    def test_repeated_phase_action_does_not_shift_dates(self):
        admin = User.objects.create(username='manager', role='ADMIN', is_superuser=True, is_staff=True)
        self.client.force_login(admin)
        url = reverse('admin_enrollment_approvals')
        register, approve = 'quick_open_registration', 'quick_open_approval'
        for action, other in [(approve, register), (register, approve)]:
            response = self.client.post(url, {'action': action}, follow=True)
            self.assertNotContains(response, action)
            self.assertContains(response, other)
            self.term.refresh_from_db()
            dates = (self.term.registration_end, self.term.approval_end)
            later = timezone.now() + timedelta(minutes=10)
            with patch('apps.enrollment.views.get_current_time', return_value=later):
                self.client.post(url, {'action': action})
            self.term.refresh_from_db()
            self.assertEqual(dates, (self.term.registration_end, self.term.approval_end))
