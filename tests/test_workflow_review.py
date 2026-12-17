from datetime import timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import AcademicTerm, CourseOffering, CoursePrerequisite, Department
from apps.accounts.models import User
from apps.attendance.models import AttendanceRecord, AttendanceSession
from apps.enrollment.models import Enrollment, TermRegistration
from apps.enrollment.services import EnrollmentService
from apps.enrollment.views import _build_course_card
from apps.grades.models import Grade
from apps.grades.services import GradeService


class WorkflowReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_data', stdout=StringIO())
        cls.term = AcademicTerm.objects.get(is_active=True)
        cls.course = CourseOffering.objects.get(term=cls.term, course__code='CEN201')
        cls.teacher = cls.course.instructor.user
        cls.student = User.objects.get(username='ogr1').student_profile
        cls.enrollment, _ = Enrollment.objects.update_or_create(
            student=cls.student, offering=cls.course, defaults={'status': 'APPROVED'},
        )

    def attendance(self, **values):
        self.client.force_login(self.teacher)
        data = {'session_date': self.term.start_date.isoformat(), 'sequence': 1}
        for entry in self.course.enrollments.filter(status='APPROVED'):
            data[f'status_{entry.student_id}'] = 'ABSENT'
        data.update(values)
        return self.client.post(reverse('staff_attendance_entry', args=[self.course.pk]), data)

    def test_invalid_attendance_preserves_session_and_absence(self):
        self.attendance()
        session = AttendanceSession.objects.get(offering=self.course, sequence=1)
        self.attendance(session_date=self.term.end_date.isoformat(),
                        **{f'status_{self.student.pk}': 'INVALID'})
        session.refresh_from_db()
        self.assertEqual(session.session_date, self.term.start_date)
        self.assertEqual(session.records.get(student=self.student).status, 'ABSENT')

    def test_missing_status_does_not_mark_student_present(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse('staff_attendance_entry', args=[self.course.pk]), {
            'session_date': self.term.start_date.isoformat(), 'sequence': 8,
        })
        self.assertFalse(AttendanceSession.objects.filter(offering=self.course, sequence=8).exists())

    def test_valid_attendance_can_be_corrected(self):
        self.attendance()
        self.attendance(**{f'status_{self.student.pk}': 'EXCUSED'})
        self.assertEqual(AttendanceRecord.objects.get(
            session__offering=self.course, session__sequence=1, student=self.student,
        ).status, 'EXCUSED')

    def test_attendance_date_must_belong_to_term(self):
        self.attendance(sequence=40, session_date=(self.term.end_date + timedelta(days=1)).isoformat())
        self.assertFalse(AttendanceSession.objects.filter(offering=self.course, sequence=40).exists())

    def test_invalid_term_dates(self):
        self.term.end_date = self.term.start_date - timedelta(days=1)
        with self.assertRaises(ValidationError):
            self.term.save()

    def test_invalid_quota(self):
        self.course.quota = 0
        with self.assertRaises(ValidationError):
            self.course.save()

    def test_cannot_reduce_quota_below_reservations(self):
        self.course.enrollments.update_or_create(
            student=User.objects.get(username='ogr3').student_profile, defaults={'status': 'PENDING'},
        )
        self.course.quota = 1
        with self.assertRaises(ValidationError):
            self.course.save()

    def test_incomplete_weights_produce_validation_error(self):
        self.course.midterm_weight = None
        with self.assertRaises(ValidationError):
            self.course.full_clean()

    def test_profileless_student(self):
        self.client.force_login(User.objects.create(username='missing', role='STUDENT'))
        self.assertEqual(self.client.get(reverse('student_dashboard')).status_code, 403)

    def test_scoped_admin_cannot_change_global_calendar(self):
        admin = User.objects.create(username='local', role='ADMIN', department=self.student.department)
        self.client.force_login(admin)
        page = reverse('admin_enrollment_approvals')
        self.assertEqual(self.client.post(page, {'action': 'quick_open_approval'}).status_code, 403)
        self.assertNotContains(self.client.get(page), 'quick_open_approval')

    def test_scoped_admin_cannot_process_other_department(self):
        other = Department.objects.create(code='XYZ', name='Other')
        admin = User.objects.create(username='local', role='ADMIN', department=other)
        self.client.force_login(admin)
        resp = self.client.post(reverse('admin_enrollment_approvals'), {
            'action': 'reject', 'enrollment_id': self.enrollment.pk,
        })
        self.assertEqual(resp.status_code, 403)

    def test_stale_grade_form_cannot_partially_save(self):
        self.client.force_login(self.teacher)
        second = User.objects.get(username='ogr3').student_profile
        other, _ = Enrollment.objects.update_or_create(
            offering=self.course, student=second, defaults={'status': 'APPROVED'},
        )
        Grade.objects.filter(enrollment__in=[self.enrollment, other]).delete()
        self.client.post(reverse('staff_grade_entry', args=[self.course.pk]), {
            f'midterm_{self.enrollment.pk}': '82', f'midterm_{other.pk}': '101',
        })
        self.assertFalse(Grade.objects.filter(enrollment=self.enrollment).exists())

    def test_recalled_student_must_resubmit_before_approval(self):
        now = timezone.now()
        self.term.registration_start = now - timedelta(days=5)
        self.term.registration_end = now - timedelta(days=2)
        self.term.approval_start = now - timedelta(days=1)
        self.term.approval_end = now + timedelta(days=2)
        self.term.save()
        for code in ['CEN205', 'CEN207', 'CEN209', 'FIZ101', 'MAT101']:
            offering = CourseOffering.objects.get(term=self.term, course__code=code)
            Enrollment.objects.update_or_create(
                student=self.student, offering=offering, defaults={'status': 'PENDING'},
            )
        TermRegistration.objects.update_or_create(
            student=self.student, term=self.term,
            defaults={'status': 'REVISION_REQUESTED', 'reopen_until': now - timedelta(hours=1)},
        )
        with self.assertRaises(ValidationError):
            EnrollmentService.approve_student_registration(self.student, self.term)


    def test_absence_limit_uses_exact_ratio(self):
        AttendanceSession.objects.filter(offering=self.course).delete()
        for i in range(1, 28):
            session = AttendanceSession.objects.create(
                offering=self.course, sequence=i, session_date=self.term.start_date,
            )
            AttendanceRecord.objects.create(
                session=session, student=self.student, status='ABSENT' if i <= 8 else 'PRESENT',
            )
        card = _build_course_card(self.enrollment, self.student)
        self.assertFalse(card['is_failed_by_absence'])
        self.assertEqual(card['absence_rate'], 29.63)
        session.records.update(status='ABSENT')
        self.assertTrue(_build_course_card(self.enrollment, self.student)['is_failed_by_absence'])

    def test_invalid_prerequisite_grade_cannot_be_saved(self):
        rule = CoursePrerequisite.objects.get(course=self.course.course)
        rule.min_grade = 'XX'
        with self.assertRaises(ValidationError):
            rule.save()

    def test_rejected_record_cannot_satisfy_prerequisite(self):
        rule = CoursePrerequisite.objects.get(course=self.course.course)
        self.assertTrue(EnrollmentService._has_satisfied_prerequisite(self.student, rule))
        self.student.enrollments.filter(offering__course=rule.prerequisite_course).update(status='REJECTED')
        self.assertFalse(EnrollmentService._has_satisfied_prerequisite(self.student, rule))

    def test_ects_limit_reflected_on_selection_page(self):
        self.client.force_login(self.student.user)
        course = CourseOffering.objects.get(term=self.term, course__code='CEN205').course
        course.ects = 46
        course.save()
        response = self.client.get(reverse('student_course_select'))
        self.assertContains(response, 'AKTS Sınırı')
        self.assertContains(response, 'id="noCourseMatch"')

    def test_staff_without_profile(self):
        self.client.force_login(User.objects.create(username='orphan', role='ACADEMIC'))
        self.assertEqual(self.client.get(reverse('staff_dashboard')).status_code, 403)

    def test_central_admin_can_manage_calendar(self):
        self.client.force_login(User.objects.get(username='admin1'))
        response = self.client.get(reverse('admin_enrollment_approvals'))
        self.assertContains(response, 'quick_open_approval')

    def test_unlocked_midterm_blocks_finals_until_relocked(self):
        for enrollment in self.course.enrollments.filter(status='APPROVED'):
            Grade.objects.update_or_create(
                enrollment=enrollment, defaults={'midterm_score': 70, 'midterm_approved': True},
            )
        self.assertTrue(GradeService.get_midterm_gate_status(self.course)['can_enter_finals'])
        Grade.objects.filter(enrollment=self.enrollment).update(midterm_edit_unlocked=True)
        self.assertFalse(GradeService.get_midterm_gate_status(self.course)['can_enter_finals'])
