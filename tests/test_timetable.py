from datetime import date, time

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.academics.models import AcademicTerm, Course, CourseMeeting, CourseOffering, Department
from apps.accounts.models import AcademicStaffProfile, StudentProfile, User
from apps.enrollment.models import Enrollment
from apps.enrollment.services import EnrollmentService


class TimetableTests(TestCase):
    def setUp(self):
        self.url = reverse('student_timetable')
        self.dept = Department.objects.create(code='CEN', name='Bilgisayar')
        self.term = AcademicTerm.objects.create(
            name='Güz', start_date=date(2026, 9, 1), end_date=date(2027, 1, 1), is_active=True,
        )
        self.staff = AcademicStaffProfile.objects.create(
            user=User.objects.create(username='staff', role='ACADEMIC'), department=self.dept,
        )
        self.student = self.make_student('1001')
        self.client.force_login(self.student.user)

    def make_student(self, number):
        return StudentProfile.objects.create(
            user=User.objects.create(username=number, role='STUDENT'),
            student_number=number, department=self.dept,
        )

    def enroll(self, code, status='APPROVED', student=None, term=None):
        course = Course.objects.create(code=code, title=code, department=self.dept)
        offering = CourseOffering.objects.create(
            course=course, term=term or self.term, instructor=self.staff, quota=10,
        )
        Enrollment.objects.create(student=student or self.student, offering=offering, status=status)
        return offering

    def test_multiple_days_and_time_order(self):
        off = self.enroll('CEN101')
        for day, hour in [(3, 9), (1, 14), (1, 10)]:
            CourseMeeting.objects.create(
                offering=off, day=day, start_time=time(hour), end_time=time(hour+1), room='B12',
            )
        response = self.client.get(self.url)
        self.assertContains(response, 'B12', count=3)
        self.assertContains(response, 'window.print()')
        self.assertEqual(len(response.context['intervals']), 3)
        html = response.content.decode()
        self.assertLess(html.index('Pazartesi'), html.index('Çarşamba'))
        self.assertLess(html.index('10:00'), html.index('14:00'))

    def test_weekend_and_half_hour_position(self):
        CourseMeeting.objects.create(
            offering=self.enroll('CEN202'), day=6,
            start_time=time(17, 30), end_time=time(18, 45),
        )
        response = self.client.get(self.url)
        self.assertContains(response, 'Cumartesi')
        self.assertEqual(response.context['intervals'], [(time(17, 30), time(18, 45))])
        self.assertContains(response, '18:45')

    def test_only_own_active_approved_courses(self):
        self.enroll('CEN101')
        self.enroll('CEN201', 'PENDING')
        self.enroll('CEN202', 'REJECTED')
        self.enroll('CEN203', student=self.make_student('1002'))
        past = AcademicTerm.objects.create(
            name='Bahar', start_date=date(2026, 2, 1), end_date=date(2026, 6, 1), is_active=False,
        )
        self.enroll('CEN204', term=past)
        response = self.client.get(self.url)
        self.assertContains(response, 'Saati henüz belirlenmeyen')
        self.assertContains(response, 'CEN101')
        for code in ('CEN201', 'CEN202', 'CEN203', 'CEN204'):
            self.assertNotContains(response, code)

    def test_empty_timetable(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'henüz onaylanmış dersiniz yok')
        self.assertNotContains(response, 'window.print()')

    def test_access(self):
        self.client.force_login(self.staff.user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_invalid_times(self):
        off = self.enroll('CEN101')
        for end in (time(9), time(10)):
            with self.assertRaises(ValidationError):
                CourseMeeting(offering=off, day=1, start_time=time(10), end_time=end).full_clean()

    def meeting(self, offering, start, end, day=1):
        return CourseMeeting.objects.create(
            offering=offering, day=day, start_time=time(start), end_time=time(end),
        )

    def candidate(self):
        course = Course.objects.create(code='CEN205', title='Ayrık Matematik', department=self.dept)
        return CourseOffering.objects.create(
            course=course, term=self.term, instructor=self.staff, quota=20,
        )

    def test_overlap_blocks_submission_and_shows_reason(self):
        self.meeting(self.enroll('CEN101'), 9, 11)
        other = self.candidate()
        self.meeting(other, 13, 14, day=2)
        self.meeting(other, 10, 12)
        with self.assertRaisesMessage(ValidationError, 'çakışıyor'):
            EnrollmentService.submit_enrollment_request(self.student, other.pk)
        self.assertFalse(Enrollment.objects.filter(offering=other).exists())
        response = self.client.get(reverse('student_course_select'))
        self.assertContains(response, 'CEN101 ile çakışıyor')
        self.assertContains(response, 'Saat çakışması')

    def test_adjacent_times_and_different_days_allowed(self):
        self.meeting(self.enroll('CEN101'), 9, 11)
        other = self.candidate()
        self.meeting(other, 11, 12)
        self.meeting(other, 9, 11, day=2)
        result = EnrollmentService.submit_enrollment_request(self.student, other.pk)
        self.assertEqual(result.status, 'PENDING')

    def test_pending_blocks_but_rejection_releases_time(self):
        first = self.enroll('CEN101', 'PENDING')
        self.meeting(first, 9, 12)
        other = self.candidate()
        self.meeting(other, 10, 11)
        with self.assertRaisesMessage(ValidationError, 'çakışıyor'):
            EnrollmentService.submit_enrollment_request(self.student, other.pk)
        EnrollmentService.reject_enrollment_request(first.enrollments.get().pk)
        result = EnrollmentService.submit_enrollment_request(self.student, other.pk)
        self.assertEqual(result.status, 'PENDING')

    def test_approval_rechecks_updated_times(self):
        self.meeting(self.enroll('CEN101'), 10, 11)
        other = self.candidate()
        pending = EnrollmentService.submit_enrollment_request(self.student, other.pk)
        self.meeting(other, 9, 12)
        with self.assertRaisesMessage(ValidationError, 'çakışıyor'):
            EnrollmentService.approve_enrollment_request(pending.pk)
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'PENDING')

    def test_finalize_and_bulk_approval_recheck_schedule(self):
        first, second = [self.enroll(code, 'PENDING') for code in ('CEN101', 'CEN102')]
        for code in ('CEN103', 'CEN104', 'CEN105', 'CEN106'):
            self.enroll(code, 'PENDING')
        self.meeting(first, 9, 11)
        slot = self.meeting(second, 9, 11)
        with self.assertRaisesMessage(ValidationError, 'çakışıyor'):
            EnrollmentService.finalize_term_registration(self.student, self.term)
        slot.day = 2
        slot.save()
        EnrollmentService.finalize_term_registration(self.student, self.term)
        slot.day = 1
        slot.save()
        with self.assertRaisesMessage(ValidationError, 'çakışıyor'):
            EnrollmentService.approve_student_registration(self.student, self.term)
        self.assertEqual(Enrollment.objects.filter(status='PENDING').count(), 6)
