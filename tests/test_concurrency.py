from concurrent.futures import ThreadPoolExecutor
from datetime import date
import threading

from django.core.exceptions import ValidationError
from django.db import connections
from django.test import TestCase, TransactionTestCase

from apps.academics.models import (
    AcademicTerm,
    Course,
    CourseOffering,
    CoursePrerequisite,
    Department,
)
from apps.accounts.models import AcademicStaffProfile, StudentProfile, User
from apps.enrollment.models import Enrollment
from apps.enrollment.services import EnrollmentService
from apps.grades.models import Grade
from apps.grades.services import get_student_ects_policy, get_student_gpa


class PrerequisiteAndGradeTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code='CEN', name='Bilgisayar Mühendisliği')
        self.past_term = AcademicTerm.objects.create(
            name='2025-2026 Bahar',
            start_date=date(2026, 2, 15),
            end_date=date(2026, 6, 15),
            is_active=False,
        )
        self.active_term = AcademicTerm.objects.create(
            name='2026-2027 Güz',
            start_date=date(2026, 9, 21),
            end_date=date(2027, 1, 15),
            is_active=True,
        )
        staff_user = User.objects.create_user(
            username='hoca_test',
            password='Test1234!',
            role=User.Role.ACADEMIC,
        )
        self.staff = AcademicStaffProfile.objects.create(user=staff_user, department=self.dept)

        u1 = User.objects.create_user(username='s1', password='Test1234!', role=User.Role.STUDENT)
        u2 = User.objects.create_user(username='s2', password='Test1234!', role=User.Role.STUDENT)
        self.s1 = StudentProfile.objects.create(user=u1, department=self.dept, student_number='1001')
        self.s2 = StudentProfile.objects.create(user=u2, department=self.dept, student_number='1002')

        self.cen101 = Course.objects.create(department=self.dept, code='CEN101', title='Programlama I')
        self.cen201 = Course.objects.create(department=self.dept, code='CEN201', title='Veri Yapıları')
        CoursePrerequisite.objects.create(course=self.cen201, prerequisite_course=self.cen101)

        self.past_off_101 = CourseOffering.objects.create(
            course=self.cen101, term=self.past_term, instructor=self.staff, quota=30
        )
        self.off_201 = CourseOffering.objects.create(
            course=self.cen201, term=self.active_term, instructor=self.staff, quota=30
        )

    def _prior_result(self, score, approved=True):
        past = Enrollment.objects.create(
            student=self.s1, offering=self.past_off_101, status=Enrollment.Status.APPROVED,
        )
        return Grade.objects.create(
            enrollment=past, midterm_score=score, final_score=score,
            midterm_approved=True, final_approved=approved,
        )

    def test_draft_final_cannot_unlock_course_or_raise_limit(self):
        grade = self._prior_result(90, approved=False)
        self.client.force_login(self.s1.user)
        self.assertContains(self.client.get('/student/courses/'), 'CEN101 - Sağlanmadı (en az CC)')
        with self.assertRaisesMessage(ValidationError, 'Ön koşul'):
            EnrollmentService.submit_enrollment_request(self.s1, self.off_201.pk)
        self.assertIsNone(get_student_gpa(self.s1))
        self.assertEqual(get_student_ects_policy(self.s1, self.active_term)['max_ects'], 35)
        grade.final_approved = True
        grade.save()
        self.assertEqual(get_student_gpa(self.s1), 4)
        self.assertEqual(get_student_ects_policy(self.s1, self.active_term)['max_ects'], 45)
        self.assertContains(self.client.get('/student/courses/'), 'CEN101 - Sağlandı')

    def test_cc_boundary_for_prerequisite(self):
        result = self._prior_result(69)
        self.assertEqual(result.letter, 'DC')
        with self.assertRaisesMessage(ValidationError, 'Ön koşul'):
            EnrollmentService.submit_enrollment_request(self.s1, self.off_201.pk)
        result.midterm_score = result.final_score = 70
        result.save()
        self.assertEqual(result.letter, 'CC')
        request = EnrollmentService.submit_enrollment_request(self.s1, self.off_201.pk)
        self.assertEqual(request.status, Enrollment.Status.PENDING)

    def test_reopened_grade_rechecked_on_approval(self):
        result = self._prior_result(75)
        request = EnrollmentService.submit_enrollment_request(self.s1, self.off_201.pk)
        for field in ('final_edit_unlocked', 'midterm_edit_unlocked'):
            with self.subTest(field=field):
                setattr(result, field, True)
                result.save()
                self.assertIsNone(get_student_gpa(self.s1))
                with self.assertRaisesMessage(ValidationError, 'Ön koşul'):
                    EnrollmentService.approve_enrollment_request(request.pk)
                request.refresh_from_db()
                self.assertEqual(request.status, Enrollment.Status.PENDING)
                setattr(result, field, False)
        result.save()
        EnrollmentService.approve_enrollment_request(request.pk)
        request.refresh_from_db()
        self.assertEqual(request.status, Enrollment.Status.APPROVED)

    def test_draft_grade_does_not_block_retake(self):
        result = self._prior_result(85, approved=False)
        repeat = CourseOffering.objects.create(
            course=self.cen101, term=self.active_term, instructor=self.staff, quota=30,
        )
        request = EnrollmentService.submit_enrollment_request(self.s1, repeat.pk)
        self.assertEqual(request.status, Enrollment.Status.PENDING)

        result.final_approved = True
        result.save()
        with self.assertRaisesMessage(ValidationError, 'tekrar alamazsınız'):
            EnrollmentService.approve_enrollment_request(request.pk)
        request.refresh_from_db()
        self.assertEqual(request.status, Enrollment.Status.PENDING)

    def _attendance(self, absent, total):
        from apps.attendance.models import AttendanceRecord, AttendanceSession

        records = []
        for i in range(total):
            session = AttendanceSession.objects.create(
                offering=self.past_off_101, session_date=date(2026, 3, 1), sequence=i + 1,
            )
            records.append(AttendanceRecord.objects.create(
                student=self.s1, session=session,
                status=AttendanceRecord.Status.ABSENT if i < absent else AttendanceRecord.Status.PRESENT,
            ))
        return records

    def test_full_absence_blocks_high_grade_and_allows_repeat(self):
        grade = self._prior_result(95)
        self._attendance(10, 10)
        self.assertEqual(grade.course_letter, 'DZ')
        self.assertEqual(get_student_gpa(self.s1), 0)
        with self.assertRaisesMessage(ValidationError, 'Ön koşul'):
            EnrollmentService.submit_enrollment_request(self.s1, self.off_201.pk)
        repeat = CourseOffering.objects.create(
            course=self.cen101, term=self.active_term, instructor=self.staff, quota=30,
        )
        self.client.force_login(self.s1.user)
        response = self.client.get('/student/courses/')
        self.assertContains(response, 'Alttan (DZ)')
        self.assertContains(response, 'CEN101 - Sağlanmadı')
        self.assertContains(self.client.get('/dashboard/student/'), 'DZ')
        request = EnrollmentService.submit_enrollment_request(self.s1, repeat.pk)
        self.assertEqual(request.status, Enrollment.Status.PENDING)

    def test_exact_absence_limit_and_correction(self):
        grade = self._prior_result(85)
        records = self._attendance(3, 10)
        self.assertEqual(grade.course_letter, 'DZ')
        self.assertEqual(get_student_gpa(self.s1), 0)
        records[0].status = 'EXCUSED'
        records[0].save()
        self.assertEqual(grade.course_letter, 'BA')
        self.assertEqual(get_student_gpa(self.s1), 3.5)
        EnrollmentService.submit_enrollment_request(self.s1, self.off_201.pk)

    def test_absence_does_not_finalize_draft(self):
        self._prior_result(90, approved=False)
        self._attendance(1, 1)
        self.assertIsNone(get_student_gpa(self.s1))

    def test_absence_rechecked_before_approval(self):
        self._prior_result(90)
        request = EnrollmentService.submit_enrollment_request(self.s1, self.off_201.pk)
        self._attendance(3, 10)
        with self.assertRaisesMessage(ValidationError, 'Ön koşul'):
            EnrollmentService.approve_enrollment_request(request.pk)

    def test_course_selection_buttons(self):
        self.client.force_login(self.s1.user)
        url = '/student/courses/'

        response = self.client.get(url)
        self.assertContains(response, 'CEN101 - Sağlanmadı')
        self.assertContains(response, 'Ön Koşul Sağlanmadı')
        self.assertContains(response, 'disabled')
        self.assertNotContains(response, 'name="offering_id"')

        past = Enrollment.objects.create(
            student=self.s1, offering=self.past_off_101,
            status=Enrollment.Status.APPROVED,
        )
        Grade.objects.create(enrollment=past, score=85)

        response = self.client.get(url)
        self.assertContains(response, 'CEN101 - Sağlandı')
        self.assertContains(response, 'name="offering_id"')

        self.off_201.quota = 1
        self.off_201.save()
        Enrollment.objects.create(
            student=self.s2, offering=self.off_201,
            status=Enrollment.Status.APPROVED,
        )

        response = self.client.get(url)
        self.assertContains(response, 'Kontenjan Dolu')
        self.assertContains(response, 'disabled')
        self.assertNotContains(response, 'name="offering_id"')

    def test_grade_letter_and_pass_calculation(self):
        enr = Enrollment.objects.create(
            student=self.s1, offering=self.past_off_101, status=Enrollment.Status.APPROVED
        )
        grade = Grade.objects.create(enrollment=enr, score=85)
        self.assertEqual(grade.letter, 'BA')
        self.assertTrue(grade.is_passed)

        grade.score = 59
        grade.save()
        self.assertEqual(grade.letter, 'FF')
        self.assertFalse(grade.is_passed)

    def test_prerequisite_validation_blocks_and_allows_enrollment(self):
        # s2 has no CEN101 grade -> must fail with ValidationError citing CEN101
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.submit_enrollment_request(self.s2, self.off_201.id)
        self.assertIn('CEN101', str(ctx.exception))

        # s1 passed CEN101 -> can submit PENDING enrollment for CEN201
        enr_101 = Enrollment.objects.create(
            student=self.s1, offering=self.past_off_101, status=Enrollment.Status.APPROVED
        )
        Grade.objects.create(enrollment=enr_101, score=85)

        enr_201 = EnrollmentService.submit_enrollment_request(self.s1, self.off_201.id)
        self.assertEqual(enr_201.status, Enrollment.Status.PENDING)

        # Duplicate PENDING request must raise ValidationError
        with self.assertRaises(ValidationError):
            EnrollmentService.submit_enrollment_request(self.s1, self.off_201.id)

    def test_approval_rechecks_prerequisites(self):
        enr_101 = Enrollment.objects.create(
            student=self.s1, offering=self.past_off_101,
            status=Enrollment.Status.APPROVED
        )
        grade = Grade.objects.create(enrollment=enr_101, score=85)

        enr_201 = EnrollmentService.submit_enrollment_request(
            self.s1, self.off_201.id
        )
        self.assertEqual(enr_201.status, Enrollment.Status.PENDING)

        grade.score = 40
        grade.save()

        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.approve_enrollment_request(enr_201.id)

        self.assertIn('CEN101', str(ctx.exception))

        enr_201.refresh_from_db()
        self.assertEqual(enr_201.status, Enrollment.Status.PENDING)

    def test_inactive_term_submission_rejected(self):
        with self.assertRaises(ValidationError):
            EnrollmentService.submit_enrollment_request(self.s2, self.past_off_101.id)

    def test_activating_term_deactivates_others(self):
        self.past_term.is_active = True
        self.past_term.save()

        self.active_term.refresh_from_db()
        self.past_term.refresh_from_db()
        self.assertTrue(self.past_term.is_active)
        self.assertFalse(self.active_term.is_active)

        new_term = AcademicTerm.objects.create(
            name='2027-2028 Güz',
            start_date=date(2027, 9, 20),
            end_date=date(2028, 1, 15),
            is_active=True,
        )
        self.past_term.refresh_from_db()
        self.active_term.refresh_from_db()
        self.assertTrue(new_term.is_active)
        self.assertFalse(self.past_term.is_active)
        self.assertFalse(self.active_term.is_active)

    def test_admin_panel_and_django_admin_switch_active_term(self):
        admin_user = User.objects.create_superuser(
            username='super_term_test',
            email='admin@ums.edu.tr',
            password='Test1234!',
            role=User.Role.ADMIN,
        )
        self.client.force_login(admin_user)

        # Switch active term from Admin Panel
        resp = self.client.post(
            '/admin-panel/approvals/',
            {'action': 'set_active_term', 'term_id': self.past_term.id},
        )
        self.assertEqual(resp.status_code, 302)
        self.past_term.refresh_from_db()
        self.active_term.refresh_from_db()
        self.assertTrue(self.past_term.is_active)
        self.assertFalse(self.active_term.is_active)

        # Switch back from Django Admin changelist action
        resp = self.client.post(
            '/admin/academics/academicterm/',
            {
                'action': 'make_active_term',
                '_selected_action': [str(self.active_term.id)],
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.past_term.refresh_from_db()
        self.active_term.refresh_from_db()
        self.assertTrue(self.active_term.is_active)
        self.assertFalse(self.past_term.is_active)


class PrerequisiteDAGTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code='CEN', name='Bilgisayar Mühendisliği')
        self.c1 = Course.objects.create(department=self.dept, code='CEN101', title='Course 1')
        self.c2 = Course.objects.create(department=self.dept, code='CEN201', title='Course 2')
        self.c3 = Course.objects.create(department=self.dept, code='CEN301', title='Course 3')
        self.c4 = Course.objects.create(department=self.dept, code='CEN401', title='Course 4')

    def test_self_prerequisite_rejected(self):
        with self.assertRaises(ValidationError):
            CoursePrerequisite.objects.create(course=self.c1, prerequisite_course=self.c1)

    def test_transitive_cycle_rejected(self):
        CoursePrerequisite.objects.create(course=self.c2, prerequisite_course=self.c1)
        CoursePrerequisite.objects.create(course=self.c3, prerequisite_course=self.c2)
        with self.assertRaises(ValidationError):
            CoursePrerequisite.objects.create(course=self.c1, prerequisite_course=self.c3)

    def test_valid_diamond_dag_allowed(self):
        CoursePrerequisite.objects.create(course=self.c2, prerequisite_course=self.c1)
        CoursePrerequisite.objects.create(course=self.c3, prerequisite_course=self.c1)
        CoursePrerequisite.objects.create(course=self.c4, prerequisite_course=self.c2)
        CoursePrerequisite.objects.create(course=self.c4, prerequisite_course=self.c3)
        self.assertEqual(CoursePrerequisite.objects.count(), 4)


class RBACIsolationTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code='CEN', name='Bilgisayar Mühendisliği')
        self.term = AcademicTerm.objects.create(
            name='2026-2027 Güz',
            start_date=date(2026, 9, 21),
            end_date=date(2027, 1, 15),
            is_active=True,
        )
        self.admin_user = User.objects.create_user(
            username='admin_t', password='Test1234!', role=User.Role.ADMIN
        )
        self.hoca1_user = User.objects.create_user(
            username='hoca1_t', password='Test1234!', role=User.Role.ACADEMIC
        )
        self.hoca2_user = User.objects.create_user(
            username='hoca2_t', password='Test1234!', role=User.Role.ACADEMIC
        )
        self.student_user = User.objects.create_user(
            username='ogr1_t', password='Test1234!', role=User.Role.STUDENT
        )

        self.hoca1 = AcademicStaffProfile.objects.create(user=self.hoca1_user, department=self.dept)
        self.hoca2 = AcademicStaffProfile.objects.create(user=self.hoca2_user, department=self.dept)
        self.student = StudentProfile.objects.create(
            user=self.student_user, department=self.dept, student_number='2023999'
        )
        course = Course.objects.create(department=self.dept, code='CEN101', title='Programlama I')
        self.offering = CourseOffering.objects.create(
            course=course, term=self.term, instructor=self.hoca1, quota=30
        )

    def test_anonymous_redirects_to_login(self):
        resp = self.client.get('/student/courses/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login/', resp.url)

    def test_role_isolation_enforces_403(self):
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get('/staff/courses/').status_code, 403)
        self.assertEqual(self.client.get('/admin-panel/approvals/').status_code, 403)

        self.client.force_login(self.hoca1_user)
        self.assertEqual(self.client.get('/student/courses/').status_code, 403)
        self.assertEqual(self.client.get('/admin-panel/approvals/').status_code, 403)

        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.get('/student/courses/').status_code, 403)
        self.assertEqual(self.client.get('/staff/courses/').status_code, 403)

    def test_object_level_instructor_isolation(self):
        self.client.force_login(self.hoca2_user)
        self.assertEqual(
            self.client.get(f'/staff/courses/{self.offering.id}/grades/').status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f'/staff/courses/{self.offering.id}/attendance/').status_code,
            403,
        )

        self.client.force_login(self.hoca1_user)
        self.assertEqual(
            self.client.get(f'/staff/courses/{self.offering.id}/grades/').status_code,
            200,
        )


class ConcurrencyEnrollmentTests(TransactionTestCase):
    def setUp(self):
        self.dept = Department.objects.create(code='CEN', name='Bilgisayar Mühendisliği')
        self.term = AcademicTerm.objects.create(
            name='2026-2027 Güz',
            start_date=date(2026, 9, 21),
            end_date=date(2027, 1, 15),
            is_active=True,
        )
        staff_user = User.objects.create_user(
            username='hoca_conc', password='Test1234!', role=User.Role.ACADEMIC
        )
        self.staff = AcademicStaffProfile.objects.create(user=staff_user, department=self.dept)
        self.course = Course.objects.create(
            department=self.dept, code='CEN203', title='Sayısal Tasarım'
        )
        self.offering = CourseOffering.objects.create(
            course=self.course,
            term=self.term,
            instructor=self.staff,
            quota=1,
        )

        self.students = []
        for idx in range(10):
            u = User.objects.create_user(
                username=f'conc_student_{idx}',
                password='Test1234!',
                role=User.Role.STUDENT,
            )
            sp = StudentProfile.objects.create(
                user=u,
                department=self.dept,
                student_number=f'202600{idx:02d}',
            )
            self.students.append(sp)

    def test_concurrent_approvals_never_exceed_quota_of_one(self):
        # Create 10 PENDING rows directly to stress-test pessimistic row locking on approvals
        enrollments = [
            Enrollment.objects.create(
                student=sp, offering=self.offering, status=Enrollment.Status.PENDING
            )
            for sp in self.students
        ]
        self.assertEqual(len(enrollments), 10)

        barrier = threading.Barrier(10)

        def approve_worker(enrollment_id: int):
            try:
                barrier.wait(timeout=10)
                EnrollmentService.approve_enrollment_request(enrollment_id)
                return ('ok', None)
            except ValidationError as exc:
                return ('rejected', str(exc))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=10) as executor:
            results = list(executor.map(approve_worker, [e.id for e in enrollments]))

        approved_results = [r for r in results if r[0] == 'ok']
        rejected_results = [r for r in results if r[0] == 'rejected']

        self.assertEqual(len(approved_results), 1)
        self.assertEqual(len(rejected_results), 9)
        for _, err_msg in rejected_results:
            self.assertIn('Kontenjan dolduğu için onaylanamadı', err_msg)

        self.assertEqual(
            Enrollment.objects.filter(
                offering=self.offering, status=Enrollment.Status.APPROVED
            ).count(),
            1,
        )
        self.assertEqual(
            Enrollment.objects.filter(
                offering=self.offering, status=Enrollment.Status.PENDING
            ).count(),
            9,
        )

    def test_concurrent_submissions_immediately_reserve_quota_of_one(self):
        # 10 students race simultaneously for a single quota=1 seat -> exactly 1 reserves it
        barrier = threading.Barrier(len(self.students))

        def submit_worker(student_profile):
            try:
                barrier.wait(timeout=10)
                EnrollmentService.submit_enrollment_request(student_profile, self.offering.id)
                return ('ok', None)
            except ValidationError as exc:
                return ('rejected', str(exc))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(self.students)) as executor:
            results = list(executor.map(submit_worker, self.students))

        ok_results = [r for r in results if r[0] == 'ok']
        rejected_results = [r for r in results if r[0] == 'rejected']

        self.assertEqual(len(ok_results), 1)
        self.assertEqual(len(rejected_results), 9)
        self.assertTrue(all('Kontenjan dolu' in msg for _, msg in rejected_results))
        self.assertEqual(self.offering.remaining_quota, 0)

        # When the winning student drops during registration, the seat is immediately freed
        winning_enr = Enrollment.objects.get(offering=self.offering, status=Enrollment.Status.PENDING)
        EnrollmentService.drop_enrollment(winning_enr.student, winning_enr.id)
        self.assertEqual(self.offering.remaining_quota, 1)

        # Another student can immediately claim the released seat
        other_student = next(s for s in self.students if s.id != winning_enr.student_id)
        new_enr = EnrollmentService.submit_enrollment_request(other_student, self.offering.id)
        self.assertEqual(new_enr.status, Enrollment.Status.PENDING)
        self.assertEqual(self.offering.remaining_quota, 0)
