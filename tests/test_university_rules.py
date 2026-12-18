from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.academics.time_service import get_current_time, reset_time_cache

from apps.academics.models import (
    AcademicTerm,
    Course,
    CourseOffering,
    CoursePrerequisite,
    Department,
)
from apps.accounts.models import AcademicStaffProfile, StudentProfile, User
from apps.enrollment.models import Enrollment, TermRegistration
from apps.enrollment.services import EnrollmentService
from apps.grades.models import Grade, GradeChangeRequest
from apps.grades.services import (
    GradeService,
    calculate_transcript,
    get_student_ects_policy,
)


class MidtermFinalAndLockWorkflowTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code='CEN', name='Bilgisayar Mühendisliği')
        self.term = AcademicTerm.objects.create(
            name='2026-2027 Güz',
            start_date=date(2026, 9, 21),
            end_date=date(2027, 1, 15),
            is_active=True,
        )
        self.admin_user = User.objects.create_superuser(
            username='admin_u',
            email='admin_u@ums.edu.tr',
            password='Test1234!',
            role=User.Role.ADMIN,
        )
        self.hoca1_user = User.objects.create_user(
            username='hoca_a', password='Test1234!', role=User.Role.ACADEMIC
        )
        self.hoca2_user = User.objects.create_user(
            username='hoca_b', password='Test1234!', role=User.Role.ACADEMIC
        )
        self.hoca1 = AcademicStaffProfile.objects.create(user=self.hoca1_user, department=self.dept)
        self.hoca2 = AcademicStaffProfile.objects.create(user=self.hoca2_user, department=self.dept)

        self.student_user = User.objects.create_user(
            username='stu_grade', password='Test1234!', role=User.Role.STUDENT
        )
        self.student = StudentProfile.objects.create(
            user=self.student_user, department=self.dept, student_number='20261001'
        )
        self.course = Course.objects.create(
            department=self.dept, code='CEN210', title='Algoritmalar', credits=4, ects=6
        )
        self.offering = CourseOffering.objects.create(
            course=self.course,
            term=self.term,
            instructor=self.hoca1,
            quota=30,
            midterm_weight=40,
            final_weight=60,
        )
        self.enrollment = Enrollment.objects.create(
            student=self.student,
            offering=self.offering,
            status=Enrollment.Status.APPROVED,
        )

    def test_midterm_final_weighted_score_and_final_threshold(self):
        # Only midterm entered -> no letter grade or GPA yet
        grade = Grade.objects.create(enrollment=self.enrollment, midterm_score=80)
        self.assertIsNone(grade.score)
        self.assertEqual(grade.letter, '')
        self.assertFalse(grade.is_passed)

        # Enter final 88 -> 80*0.4 + 88*0.6 = 32 + 52.8 = 84.8 -> 85 (BA)
        grade.final_score = 88
        grade.save()
        self.assertEqual(grade.score, 85)
        self.assertEqual(grade.letter, 'BA')
        self.assertTrue(grade.is_passed)
        self.assertFalse(grade.failed_by_final_threshold)

        # High midterm (100) + final below 50 (45) -> weighted 67, but FF due to final threshold!
        grade.midterm_score = 100
        grade.final_score = 45
        grade.save()
        self.assertEqual(grade.score, 67)
        self.assertEqual(grade.letter, 'FF')
        self.assertFalse(grade.is_passed)
        self.assertTrue(grade.failed_by_final_threshold)

    def test_midterm_approval_locks_and_requires_admin_permission_to_edit(self):
        # Instructor saves draft midterm via view
        self.client.force_login(self.hoca1_user)
        resp = self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'midterm_{self.enrollment.id}': '75'},
        )
        self.assertEqual(resp.status_code, 302)
        grade = Grade.objects.get(enrollment=self.enrollment)
        self.assertEqual(grade.midterm_score, 75)
        self.assertFalse(grade.is_midterm_locked)

        # Approve & lock midterms
        resp = self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'approve_midterms'},
        )
        self.assertEqual(resp.status_code, 302)
        grade.refresh_from_db()
        self.assertTrue(grade.midterm_approved)
        self.assertTrue(grade.is_midterm_locked)

        # Instructor attempts to edit locked midterm directly -> must be rejected
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'midterm_{self.enrollment.id}': '90'},
        )
        grade.refresh_from_db()
        self.assertEqual(grade.midterm_score, 75)

        # Other instructor cannot request change
        with self.assertRaises(PermissionDenied):
            GradeService.request_grade_change(
                grade, self.hoca2, GradeChangeRequest.ExamType.MIDTERM, 85, 'Yetkisiz'
            )

        # Owner instructor requests change permission from Admin
        resp = self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {
                'action': 'request_change',
                'grade_id': grade.id,
                'exam_type': 'MIDTERM',
                'requested_score': '85',
                'reason': 'Sınav kağıdı yeniden değerlendirildi.',
            },
        )
        self.assertEqual(resp.status_code, 302)
        change_req = GradeChangeRequest.objects.get(grade=grade)
        self.assertEqual(change_req.status, GradeChangeRequest.Status.PENDING)
        self.assertEqual(change_req.current_score, 75)
        self.assertEqual(change_req.requested_score, 85)

        # Duplicate pending request blocked
        with self.assertRaises(ValidationError):
            GradeService.request_grade_change(
                grade, self.hoca1, GradeChangeRequest.ExamType.MIDTERM, 86, 'Tekrar'
            )

        # Admin unlocks midterm edit permission
        self.client.force_login(self.admin_user)
        resp = self.client.post(
            '/admin-panel/grade-requests/',
            {'request_id': change_req.id, 'action': 'unlock', 'admin_note': 'Onaylandı'},
        )
        self.assertEqual(resp.status_code, 302)
        grade.refresh_from_db()
        change_req.refresh_from_db()
        self.assertEqual(change_req.status, GradeChangeRequest.Status.APPROVED)
        self.assertTrue(grade.midterm_edit_unlocked)
        self.assertFalse(grade.is_midterm_locked)

        # Instructor updates the unlocked midterm -> updates AND automatically re-locks!
        self.client.force_login(self.hoca1_user)
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'midterm_{self.enrollment.id}': '85'},
        )
        grade.refresh_from_db()
        self.assertEqual(grade.midterm_score, 85)
        self.assertTrue(grade.midterm_approved)
        self.assertFalse(grade.midterm_edit_unlocked)
        self.assertTrue(grade.is_midterm_locked)

        # Further edit without new admin permission is blocked again
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'midterm_{self.enrollment.id}': '99'},
        )
        grade.refresh_from_db()
        self.assertEqual(grade.midterm_score, 85)

    def test_midterm_absent_gate_blocks_locking_and_final_entry_until_all_locked(self):
        # Add a second approved student to the same course
        stu2_user = User.objects.create_user(
            username='stu_grade_2', password='Test1234!', role=User.Role.STUDENT
        )
        stu2 = StudentProfile.objects.create(
            user=stu2_user, department=self.dept, student_number='20261002'
        )
        enr2 = Enrollment.objects.create(
            student=stu2, offering=self.offering, status=Enrollment.Status.APPROVED
        )

        self.client.force_login(self.hoca1_user)

        # Enter midterm ONLY for student 1, leave student 2 blank
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'midterm_{self.enrollment.id}': '80'},
        )

        # Trying to lock midterms while student 2 has no midterm or 'Girmedi' -> blocked!
        with self.assertRaises(ValidationError) as ctx:
            GradeService.approve_midterms(self.offering, self.hoca1)
        self.assertIn('20261002', str(ctx.exception))

        # Trying to enter final while midterms are incomplete -> blocked!
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'final_{self.enrollment.id}': '90'},
        )
        g1 = Grade.objects.get(enrollment=self.enrollment)
        self.assertIsNone(g1.final_score)
        self.assertEqual(g1.subtotal_score, Decimal('32.0'))  # 80 * 40%

        # Mark student 2 as 'Girmedi (G)' for midterm
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'midterm_absent_{enr2.id}': '1'},
        )
        g2 = Grade.objects.get(enrollment=enr2)
        self.assertTrue(g2.midterm_absent)
        self.assertIsNone(g2.midterm_score)
        self.assertEqual(g2.subtotal_score, Decimal('0.0'))

        # All midterms entered (1 score + 1 Girmedi), but NOT locked yet -> final still blocked!
        gate_before_lock = GradeService.get_midterm_gate_status(self.offering)
        self.assertTrue(gate_before_lock['all_midterms_entered'])
        self.assertFalse(gate_before_lock['can_enter_finals'])
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {'action': 'save_grades', f'final_{self.enrollment.id}': '90'},
        )
        g1.refresh_from_db()
        self.assertIsNone(g1.final_score)

        # Now approve & lock midterms -> succeeds and unlocks final entry!
        approved_cnt, _ = GradeService.approve_midterms(self.offering, self.hoca1)
        self.assertEqual(approved_cnt, 2)
        gate_after_lock = GradeService.get_midterm_gate_status(self.offering)
        self.assertTrue(gate_after_lock['can_enter_finals'])

        # Now instructor enters finals (stu1: 90, stu2: Girmedi) -> succeeds!
        self.client.post(
            f'/staff/courses/{self.offering.id}/grades/',
            {
                'action': 'save_grades',
                f'final_{self.enrollment.id}': '90',
                f'final_absent_{enr2.id}': '1',
            },
        )
        g1.refresh_from_db()
        g2.refresh_from_db()
        self.assertEqual(g1.final_score, 90)
        self.assertEqual(g1.score, 86)  # 80*0.4 + 90*0.6 = 86 (BA)
        self.assertEqual(g1.letter, 'BA')
        self.assertTrue(g2.final_absent)
        self.assertEqual(g2.score, 0)
        self.assertEqual(g2.letter, 'FF')
        self.assertFalse(g2.is_passed)

        # Student My Courses rectangular card screen renders Vize, Final, Ara Toplam, Harf Notu
        self.client.force_login(self.student_user)
        resp = self.client.get('/student/my-courses/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('Ara Toplam', html)
        self.assertIn('BA', html)
        self.assertIn('Onay bekliyor', html)


class EctsCreditLimitAndUniversityRulesTests(TestCase):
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
            username='hoca_ects', password='Test1234!', role=User.Role.ACADEMIC
        )
        self.staff = AcademicStaffProfile.objects.create(user=staff_user, department=self.dept)

        u_high = User.objects.create_user(username='high_gpa', password='Test1234!', role=User.Role.STUDENT)
        u_low = User.objects.create_user(username='low_gpa', password='Test1234!', role=User.Role.STUDENT)
        self.high_student = StudentProfile.objects.create(
            user=u_high, department=self.dept, student_number='20262001'
        )
        self.low_student = StudentProfile.objects.create(
            user=u_low, department=self.dept, student_number='20262002'
        )

        # Past course for GPA setup
        self.past_course = Course.objects.create(
            department=self.dept, code='CEN100', title='Giriş', credits=4, ects=6
        )
        past_off = CourseOffering.objects.create(
            course=self.past_course, term=self.past_term, instructor=self.staff, quota=30
        )
        # high_student gets BA (3.50 >= 3.00 -> 45 ECTS cap)
        enr_h = Enrollment.objects.create(
            student=self.high_student, offering=past_off, status=Enrollment.Status.APPROVED
        )
        Grade.objects.create(
            enrollment=enr_h, midterm_score=85, final_score=85,
            midterm_approved=True, final_approved=True,
        )

        # low_student gets DC (1.50 < 3.00 -> 35 ECTS cap)
        enr_l = Enrollment.objects.create(
            student=self.low_student, offering=past_off, status=Enrollment.Status.APPROVED
        )
        Grade.objects.create(
            enrollment=enr_l, midterm_score=65, final_score=65,
            midterm_approved=True, final_approved=True,
        )

        # Create 10 active courses of 5 ECTS each (total 50 ECTS)
        self.active_offerings = []
        for idx in range(1, 11):
            c = Course.objects.create(
                department=self.dept,
                code=f'CEN30{idx}',
                title=f'Ders {idx}',
                credits=3,
                ects=5,
            )
            off = CourseOffering.objects.create(
                course=c, term=self.active_term, instructor=self.staff, quota=30
            )
            self.active_offerings.append(off)

    def test_high_gpa_gets_45_ects_cap_and_low_gpa_gets_35_ects_cap(self):
        high_policy = get_student_ects_policy(self.high_student, self.active_term)
        low_policy = get_student_ects_policy(self.low_student, self.active_term)
        self.assertEqual(high_policy['gpa'], Decimal('3.50'))
        self.assertEqual(high_policy['max_ects'], 45)
        self.assertEqual(low_policy['gpa'], Decimal('1.50'))
        self.assertEqual(low_policy['max_ects'], 35)

        # Low GPA student can enroll in 7 x 5 = 35 ECTS, blocked on 8th (40 ECTS)
        for off in self.active_offerings[:7]:
            EnrollmentService.submit_enrollment_request(self.low_student, off.id)
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.submit_enrollment_request(self.low_student, self.active_offerings[7].id)
        self.assertIn('35 AKTS', str(ctx.exception))

        # High GPA student can enroll in 9 x 5 = 45 ECTS, blocked on 10th (50 ECTS)
        for off in self.active_offerings[:9]:
            EnrollmentService.submit_enrollment_request(self.high_student, off.id)
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.submit_enrollment_request(self.high_student, self.active_offerings[9].id)
        self.assertIn('45 AKTS', str(ctx.exception))

    def test_mandatory_30_ects_for_term_registration_and_drop_reverts(self):
        # 5 x 5 = 25 ECTS -> cannot finalize (< 30 ECTS)
        enrollments = []
        for off in self.active_offerings[:5]:
            enrollments.append(
                EnrollmentService.submit_enrollment_request(self.low_student, off.id)
            )
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.finalize_term_registration(self.low_student, self.active_term)
        self.assertIn('30 AKTS', str(ctx.exception))

        # Add 6th course -> 30 ECTS -> finalize freezes registration (SUBMITTED)
        EnrollmentService.submit_enrollment_request(self.low_student, self.active_offerings[5].id)
        reg = EnrollmentService.finalize_term_registration(self.low_student, self.active_term)
        self.assertEqual(reg.status, TermRegistration.Status.SUBMITTED)

        # Once finalized (frozen), student CANNOT add or drop courses!
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.submit_enrollment_request(self.low_student, self.active_offerings[6].id)
        self.assertIn('dondurulmuştur', str(ctx.exception))
        with self.assertRaises(ValidationError):
            EnrollmentService.drop_enrollment(self.low_student, enrollments[0].id)

        # Admin recalls student -> now student can drop a PENDING course
        EnrollmentService.reopen_student_registration(
            self.low_student, self.active_term, reason='Düzeltme', hours=24
        )
        EnrollmentService.drop_enrollment(self.low_student, enrollments[0].id)
        reg.refresh_from_db()
        self.assertEqual(reg.status, TermRegistration.Status.REVISION_REQUESTED)

        # Approved course cannot be dropped by student
        EnrollmentService.approve_enrollment_request(enrollments[1].id)
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.drop_enrollment(self.low_student, enrollments[1].id)
        self.assertIn('Onaylanmış', str(ctx.exception))

    def test_prerequisite_min_grade_and_no_retake_above_cc(self):
        # CEN301 requires CEN100 with min_grade='CC'
        CoursePrerequisite.objects.create(
            course=self.active_offerings[0].course,
            prerequisite_course=self.past_course,
            min_grade='CC',
        )
        # low_student passed CEN100 with DC (< CC) -> must be blocked
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.submit_enrollment_request(
                self.low_student, self.active_offerings[0].id
            )
        self.assertIn('CC', str(ctx.exception))

        # high_student passed CEN100 with BA (>= CC) -> allowed
        enr = EnrollmentService.submit_enrollment_request(
            self.high_student, self.active_offerings[0].id
        )
        self.assertEqual(enr.status, Enrollment.Status.PENDING)

        # Active offering of CEN100 -> high_student (BA) blocked from retaking; low_student (DC) allowed
        active_cen100 = CourseOffering.objects.create(
            course=self.past_course, term=self.active_term, instructor=self.staff, quota=30
        )
        with self.assertRaises(ValidationError):
            EnrollmentService.submit_enrollment_request(self.high_student, active_cen100.id)
        retake_enr = EnrollmentService.submit_enrollment_request(
            self.low_student, active_cen100.id
        )
        self.assertEqual(retake_enr.status, Enrollment.Status.PENDING)

    def test_transcript_academic_standing_and_term_gpa(self):
        enrollments = Enrollment.objects.filter(
            student=self.high_student, status=Enrollment.Status.APPROVED
        ).select_related('offering__course', 'offering__term', 'grade')
        transcript = calculate_transcript(enrollments)
        self.assertEqual(transcript['gpa'], Decimal('3.50'))
        self.assertEqual(transcript['academic_standing'], 'Yüksek Onur Öğrencisi')
        self.assertEqual(transcript['term_groups'][0]['term_gpa'], Decimal('3.50'))

    def test_student_my_courses_term_filter_defaults_to_active_and_switches_to_past(self):
        enr_active = EnrollmentService.submit_enrollment_request(
            self.high_student, self.active_offerings[0].id
        )
        EnrollmentService.approve_enrollment_request(enr_active.id)

        self.client.force_login(self.high_student.user)

        # Default view shows active term course (CEN301), not past term course (CEN100)
        default_resp = self.client.get('/student/my-courses/')
        self.assertEqual(default_resp.status_code, 200)
        default_html = default_resp.content.decode()
        self.assertIn(self.active_offerings[0].course.code, default_html)
        self.assertNotIn(self.past_course.code, default_html)

        # Selecting past term shows past course (CEN100) and its grade, not active course
        past_resp = self.client.get(f'/student/my-courses/?term={self.past_term.id}')
        self.assertEqual(past_resp.status_code, 200)
        past_html = past_resp.content.decode()
        self.assertIn(self.past_course.code, past_html)
        self.assertNotIn(self.active_offerings[0].course.code, past_html)

    def test_admin_student_grouped_approval_and_bulk_approve(self):
        admin_user = User.objects.create_superuser(
            username='admin_grp',
            email='admin_grp@ums.edu.tr',
            password='Test1234!',
            role=User.Role.ADMIN,
        )
        # Enroll high_student in 6 x 5 = 30 ECTS and finalize (freeze) before admin approves
        enrs = [
            EnrollmentService.submit_enrollment_request(self.high_student, off.id)
            for off in self.active_offerings[:6]
        ]
        EnrollmentService.finalize_term_registration(self.high_student, self.active_term)
        self.client.force_login(admin_user)

        # Grouped student list displays student name and links to detail page
        list_resp = self.client.get('/admin-panel/approvals/')
        self.assertEqual(list_resp.status_code, 200)
        self.assertIn(f'/admin-panel/approvals/student/{self.high_student.id}/', list_resp.content.decode())

        # Per-student detail page shows this student's courses and approves all at once
        detail_resp = self.client.get(f'/admin-panel/approvals/student/{self.high_student.id}/')
        self.assertEqual(detail_resp.status_code, 200)
        self.assertIn(self.active_offerings[0].course.code, detail_resp.content.decode())

        bulk_resp = self.client.post(
            f'/admin-panel/approvals/student/{self.high_student.id}/',
            {'action': 'approve_all'},
        )
        self.assertEqual(bulk_resp.status_code, 302)
        for enr in enrs:
            enr.refresh_from_db()
            self.assertEqual(enr.status, Enrollment.Status.APPROVED)
        reg = TermRegistration.objects.get(student=self.high_student, term=self.active_term)
        self.assertEqual(reg.status, TermRegistration.Status.APPROVED)

        # After approval, student CANNOT add any more courses even while registration window is open!
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.submit_enrollment_request(
                self.high_student, self.active_offerings[6].id
            )
        self.assertIn('onaylandığı için', str(ctx.exception))

    def test_registration_and_approval_windows_and_admin_recall(self):
        now = timezone.now()
        # Phase 1: Registration open, approval NOT open yet
        self.active_term.registration_start = now - timedelta(hours=2)
        self.active_term.registration_end = now + timedelta(hours=5)
        self.active_term.approval_start = now + timedelta(hours=5)
        self.active_term.approval_end = now + timedelta(days=3)
        self.active_term.save()

        # Student can enroll in 6 x 5 = 30 ECTS during registration window
        enrs = [
            EnrollmentService.submit_enrollment_request(self.high_student, off.id)
            for off in self.active_offerings[:6]
        ]
        # Quota immediately dropped on selection
        self.assertEqual(self.active_offerings[0].occupied_count, 1)
        self.assertEqual(self.active_offerings[0].remaining_quota, 29)

        # Admin CANNOT approve while registration window is still open!
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.approve_student_registration(self.high_student, self.active_term)
        self.assertIn('devam ediyor', str(ctx.exception))

        # Phase 2: Registration closed, Admin approval window now open
        self.active_term.registration_end = now - timedelta(minutes=5)
        self.active_term.approval_start = now - timedelta(minutes=5)
        self.active_term.approval_end = now + timedelta(days=3)
        self.active_term.save()

        # Regular students can NO LONGER add or drop courses after registration ended
        with self.assertRaises(ValidationError) as ctx:
            EnrollmentService.submit_enrollment_request(
                self.low_student, self.active_offerings[6].id
            )
        self.assertIn('sona erdi', str(ctx.exception))
        with self.assertRaises(ValidationError):
            EnrollmentService.drop_enrollment(self.high_student, enrs[0].id)

        # Admin recalls ONLY low_student for revision (24h personal window)
        reg = EnrollmentService.reopen_student_registration(
            self.low_student, self.active_term, reason='30 AKTS eksik, lütfen tamamlayın', hours=24
        )
        self.assertTrue(reg.is_reopened_for_student)

        # Recalled low_student CAN now add & drop courses, while high_student is still blocked!
        low_enr = EnrollmentService.submit_enrollment_request(
            self.low_student, self.active_offerings[6].id
        )
        self.assertEqual(low_enr.status, Enrollment.Status.PENDING)
        EnrollmentService.drop_enrollment(self.low_student, low_enr.id)
        self.assertEqual(self.active_offerings[6].occupied_count, 0)

        with self.assertRaises(ValidationError):
            EnrollmentService.submit_enrollment_request(
                self.high_student, self.active_offerings[6].id
            )

        # Admin approves all of high_student's 6 courses at once during approval window!
        approved = EnrollmentService.approve_student_registration(
            self.high_student, self.active_term
        )
        self.assertEqual(len(approved), 6)
        self.assertTrue(all(e.status == Enrollment.Status.APPROVED for e in approved))

    @override_settings(USE_GLOBAL_TIME=True)
    def test_global_time_blocks_local_clock_tampering(self):
        reset_time_cache()
        real_global_utc = datetime(2026, 4, 15, 12, 0, tzinfo=dt_timezone.utc)
        # Registration ended 1 day before real global time (April 14)
        self.active_term.registration_start = real_global_utc - timedelta(days=5)
        self.active_term.registration_end = real_global_utc - timedelta(days=1)
        self.active_term.approval_start = real_global_utc - timedelta(days=1)
        self.active_term.approval_end = real_global_utc + timedelta(days=3)
        self.active_term.save()

        # Even if local OS clock (timezone.now) is tampered back inside the registration window (April 12),
        # global network time (April 15) must prevail and block enrollment!
        tampered_local_time = real_global_utc - timedelta(days=3)
        with (
            patch('apps.academics.time_service.fetch_global_utc_time', return_value=(real_global_utc, 'NTP (mock)')),
            patch('django.utils.timezone.now', return_value=tampered_local_time),
        ):
            self.assertEqual(get_current_time().date(), real_global_utc.date())
            self.assertFalse(self.active_term.is_registration_open)
            with self.assertRaises(ValidationError) as ctx:
                EnrollmentService.submit_enrollment_request(
                    self.high_student, self.active_offerings[0].id
                )
            self.assertIn('sona erdi', str(ctx.exception))
        reset_time_cache()

    def test_department_code_resolution_and_department_scoped_admin_and_catalog(self):
        # Assign numeric code 555 to CEN and create second department EEE (556)
        self.dept.numeric_code = '555'
        self.dept.save(update_fields=['numeric_code'])
        eee_dept = Department.objects.create(
            code='EEE', numeric_code='556', name='Elektrik-Elektronik Mühendisliği'
        )

        # Student number automatically resolves department from digits[4:7]
        self.assertEqual(Department.resolve_from_student_number('2023555064'), self.dept)
        self.assertEqual(Department.resolve_from_student_number('2023556010'), eee_dept)

        # Create an EEE student (department auto-resolved from student_number!)
        eee_stu_user = User.objects.create_user(
            username='eee_stu', password='Test1234!', role=User.Role.STUDENT
        )
        eee_student = StudentProfile.objects.create(
            user=eee_stu_user, student_number='2023556010'
        )
        self.assertEqual(eee_student.department, eee_dept)

        # Create an EEE required course and offering
        eee_course = Course.objects.create(
            department=eee_dept,
            code='EEE101',
            title='Devre Analizi',
            course_type=Course.CourseType.REQUIRED,
            credits=4,
            ects=6,
        )
        eee_offering = CourseOffering.objects.create(
            course=eee_course, term=self.active_term, instructor=self.staff, quota=30
        )

        # CEN student sees CEN courses on /student/courses/, NOT EEE required course
        self.client.force_login(self.high_student.user)
        resp = self.client.get('/student/courses/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn(self.active_offerings[0].course.code, html)
        self.assertNotIn('EEE101', html)

        # CEN student is blocked from enrolling in EEE required course
        with self.assertRaises(ValidationError):
            EnrollmentService.submit_enrollment_request(self.high_student, eee_offering.id)

        # Department-scoped CEN admin sees CEN students, NOT EEE students, and gets 403 on EEE student detail
        cen_admin = User.objects.create_user(
            username='cen_admin',
            password='Test1234!',
            role=User.Role.ADMIN,
            department=self.dept,
        )
        self.client.force_login(cen_admin)
        list_resp = self.client.get('/admin-panel/approvals/')
        self.assertEqual(list_resp.status_code, 200)
        list_html = list_resp.content.decode()
        self.assertIn(self.high_student.student_number, list_html)
        self.assertNotIn(eee_student.student_number, list_html)

        self.assertEqual(
            self.client.get(f'/admin-panel/approvals/student/{self.high_student.id}/').status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f'/admin-panel/approvals/student/{eee_student.id}/').status_code,
            403,
        )

    def test_student_number_and_email_login_with_department_verification(self):
        self.dept.numeric_code = '555'
        self.dept.save(update_fields=['numeric_code'])
        eee_dept = Department.objects.create(
            code='EEE', numeric_code='556', name='Elektrik-Elektronik Mühendisliği'
        )
        eee_course = Course.objects.create(
            department=eee_dept,
            code='EEE101',
            title='Devre Analizi I',
            course_type=Course.CourseType.REQUIRED,
            credits=4,
            ects=6,
        )
        CourseOffering.objects.create(
            course=eee_course, term=self.active_term, instructor=self.staff, quota=30
        )

        # Create EEE student with intentional wrong department (CEN) to verify auto-sync on login
        eee_user = User.objects.create_user(
            username='ogr_eee_t',
            email='2023556001@ums.edu.tr',
            password='Test1234!',
            role=User.Role.STUDENT,
        )
        eee_profile = StudentProfile.objects.create(
            user=eee_user, department=self.dept, student_number='2023556001'
        )

        # Login by student number -> succeeds and auto-syncs department to EEE (556)
        resp = self.client.post('/login/', {'username': '2023556001', 'password': 'Test1234!'})
        self.assertEqual(resp.status_code, 302)
        eee_profile.refresh_from_db()
        self.assertEqual(eee_profile.department, eee_dept)

        # Course selection immediately opens EEE catalog (EEE101), not CEN required courses
        courses_html = self.client.get('/student/courses/').content.decode()
        self.assertIn('EEE101', courses_html)
        self.assertNotIn(self.active_offerings[0].course.code, courses_html)
        self.client.post('/logout/')

        # Login by university email (<student_number>@ums.edu.tr) -> succeeds
        resp = self.client.post('/login/', {'username': '2023556001@ums.edu.tr', 'password': 'Test1234!'})
        self.assertEqual(resp.status_code, 302)
        self.client.post('/logout/')

        # Student with unregistered department code (999) is blocked from logging in
        bad_user = User.objects.create_user(
            username='bad_dept_stu',
            email='2023999001@ums.edu.tr',
            password='Test1234!',
            role=User.Role.STUDENT,
        )
        StudentProfile.objects.create(
            user=bad_user, department=self.dept, student_number='2023999001'
        )
        bad_resp = self.client.post('/login/', {'username': '2023999001', 'password': 'Test1234!'})
        self.assertEqual(bad_resp.status_code, 200)
        self.assertIn('999', bad_resp.content.decode())
        self.assertFalse(bad_resp.wsgi_request.user.is_authenticated)

    def test_completed_term_blocks_reselection_and_syncs_status(self):
        # Approve 6 courses (30 ECTS) for high_student while leaving TermRegistration stale (SUBMITTED)
        for off in self.active_offerings[:6]:
            Enrollment.objects.create(
                student=self.high_student,
                offering=off,
                status=Enrollment.Status.APPROVED,
            )
        TermRegistration.objects.create(
            student=self.high_student,
            term=self.active_term,
            status=TermRegistration.Status.SUBMITTED,
        )

        # Even if registration window is open, completed approved load blocks re-selection
        policy = get_student_ects_policy(self.high_student, self.active_term)
        self.assertTrue(policy['is_approved'])
        self.assertFalse(policy['can_modify'])

        with self.assertRaises(ValidationError):
            EnrollmentService.submit_enrollment_request(
                self.high_student, self.active_offerings[6].id
            )

        # Course selection page shows approved/completed state, not 'Onay Bekleniyor'
        self.client.force_login(self.high_student.user)
        html = self.client.get('/student/courses/').content.decode()
        self.assertIn('Dönem Ders Kaydınız Onaylandı', html)
        self.assertNotIn('Yönetici Onayı Bekleniyor', html)

        # Admin student detail page does not expose individual 'Reddet' and blocks action='reject'
        enr_low = Enrollment.objects.create(
            student=self.low_student,
            offering=self.active_offerings[0],
            status=Enrollment.Status.PENDING,
        )
        admin_user = User.objects.create_user(
            username='admin_bulk_only', password='Test1234!', role=User.Role.ADMIN
        )
        self.client.force_login(admin_user)
        detail_url = f'/admin-panel/approvals/student/{self.low_student.id}/'
        detail_html = self.client.get(detail_url).content.decode()
        self.assertNotIn('name="action" value="reject"', detail_html)
        self.assertIn('Öğrenciyi Yanına Çağır', detail_html)
        self.client.post(detail_url, {'action': 'reject', 'enrollment_id': enr_low.id})
        enr_low.refresh_from_db()
        self.assertEqual(enr_low.status, Enrollment.Status.PENDING)
