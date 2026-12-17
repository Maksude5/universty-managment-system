from datetime import date, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.academics.models import (
    AcademicTerm,
    Course,
    CourseOffering,
    CoursePrerequisite,
    Department,
)
from apps.academics.time_service import get_current_time
from apps.accounts.models import AcademicStaffProfile, StudentProfile, User
from apps.dashboard.models import Announcement
from apps.enrollment.models import Enrollment
from apps.grades.models import Grade


DEMO_TERM = '2026-2027 Güz'
# SEC201 and SEC202 intentionally overlap for the registration demo.
DEMO_MEETINGS = {
    'CEN101': (1, 9, 'A101'),
    'CEN201': (1, 13, 'A102'),
    'CEN203': (2, 9, 'A103'),
    'CEN205': (2, 13, 'A104'),
    'CEN207': (3, 9, 'A101'),
    'CEN209': (3, 13, 'A102'),
    'FIZ101': (4, 9, 'B101'),
    'MAT101': (4, 13, 'B102'),
    'SEC201': (5, 9, 'B103'),
    'SEC202': (5, 9, 'B104'),
}


class Command(BaseCommand):
    help = 'UMS (CEN317) için başlangıç verilerini oluşturur.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--meetings-only', action='store_true',
            help='Sadece örnek derslerin eksik saatlerini ekler.',
        )

    def seed_meetings(self):
        offerings = CourseOffering.objects.filter(
            term__name=DEMO_TERM, course__department__code='CEN',
            course__code__in=DEMO_MEETINGS,
        ).select_related('course')
        added = 0
        for offering in offerings:
            if offering.meetings.exists():
                continue
            day, hour, room = DEMO_MEETINGS[offering.course.code]
            offering.meetings.create(
                day=day, start_time=time(hour), end_time=time(hour + 2), room=room,
            )
            added += 1
        self.stdout.write(f'Eklenen ders saati kaydı: {added}')
        if not offerings:
            self.stdout.write(self.style.WARNING('Örnek dönem veya dersler bulunamadı.'))

    @transaction.atomic
    def handle(self, *args, **options):
        if options['meetings_only']:
            self.seed_meetings()
            return

        dept, _ = Department.objects.get_or_create(
            code='CEN',
            defaults={'name': 'Bilgisayar Mühendisliği', 'numeric_code': '555'},
        )
        if dept.numeric_code != '555':
            dept.numeric_code = '555'
            dept.save(update_fields=['numeric_code'])

        past_term, _ = AcademicTerm.objects.get_or_create(
            name='2025-2026 Bahar',
            defaults={
                'start_date': date(2026, 2, 15),
                'end_date': date(2026, 6, 15),
                'is_active': False,
            },
        )
        now = get_current_time()
        active_term, _ = AcademicTerm.objects.get_or_create(
            name=DEMO_TERM,
            defaults={
                'start_date': date(2026, 9, 21),
                'end_date': date(2027, 1, 15),
                'registration_start': now - timedelta(days=1),
                'registration_end': now + timedelta(days=5),
                'approval_start': now + timedelta(days=5),
                'approval_end': now + timedelta(days=10),
                'is_active': True,
            },
        )
        updated_term_fields = []
        if not active_term.is_active:
            active_term.is_active = True
            updated_term_fields.append('is_active')
        if active_term.registration_start is None and active_term.registration_end is None:
            active_term.registration_start = now - timedelta(days=1)
            active_term.registration_end = now + timedelta(days=5)
            active_term.approval_start = now + timedelta(days=5)
            active_term.approval_end = now + timedelta(days=10)
            updated_term_fields.extend(
                ['registration_start', 'registration_end', 'approval_start', 'approval_end']
            )
        if updated_term_fields:
            active_term.save(update_fields=updated_term_fields)

        # Admin user
        admin_user, _ = User.objects.get_or_create(
            username='admin1',
            defaults={
                'first_name': 'Sistem',
                'last_name': 'Yöneticisi',
                'email': 'admin1@ums.edu.tr',
                'role': User.Role.ADMIN,
                'is_staff': True,
                'is_superuser': True,
            },
        )
        admin_user.role = User.Role.ADMIN
        admin_user.is_staff = True
        admin_user.is_superuser = True
        admin_user.set_password('Test1234!')
        admin_user.save()

        # Academic staff user
        staff_user, _ = User.objects.get_or_create(
            username='hoca1',
            defaults={
                'first_name': 'Ahmet',
                'last_name': 'Yılmaz',
                'email': 'hoca1@ums.edu.tr',
                'role': User.Role.ACADEMIC,
            },
        )
        staff_user.role = User.Role.ACADEMIC
        staff_user.first_name = 'Ahmet'
        staff_user.last_name = 'Yılmaz'
        staff_user.set_password('Test1234!')
        staff_user.save()

        staff_profile, _ = AcademicStaffProfile.objects.get_or_create(
            user=staff_user,
            defaults={
                'department': dept,
                'title': 'Dr. Öğr. Üyesi',
            },
        )

        # Students
        students_spec = [
            ('ogr1', 'Maksude', 'Meydanoğulları', '2023555064'),
            ('ogr2', 'Alperen', 'Özcan', '2023555066'),
            ('ogr3', 'Doğan', 'Murt', '2023555065'),
        ]
        student_profiles = {}
        for username, first_name, last_name, student_number in students_spec:
            u, _ = User.objects.get_or_create(
                username=username,
                defaults={
                    'first_name': first_name,
                    'last_name': last_name,
                    'email': f'{username}@ums.edu.tr',
                    'role': User.Role.STUDENT,
                },
            )
            u.role = User.Role.STUDENT
            u.first_name = first_name
            u.last_name = last_name
            u.set_password('Test1234!')
            u.save()

            profile, _ = StudentProfile.objects.get_or_create(
                user=u,
                defaults={
                    'department': dept,
                    'student_number': student_number,
                },
            )
            student_profiles[username] = profile

        # Realistic course catalog supporting 30 / 35 / 45 ECTS testing
        courses_spec = [
            ('CEN101', 'Programlama I', Course.CourseType.REQUIRED, 4, 6, 30),
            ('CEN201', 'Veri Yapıları', Course.CourseType.REQUIRED, 4, 6, 30),
            ('CEN203', 'Sayısal Tasarım', Course.CourseType.REQUIRED, 3, 5, 1),
            ('MAT101', 'Matematik I', Course.CourseType.REQUIRED, 4, 6, 40),
            ('FIZ101', 'Fizik I', Course.CourseType.REQUIRED, 4, 6, 40),
            ('CEN205', 'Ayrık Matematik', Course.CourseType.REQUIRED, 3, 6, 35),
            ('CEN207', 'Bilgisayar Organizasyonu', Course.CourseType.REQUIRED, 3, 5, 35),
            ('CEN209', 'Nesne Yönelimli Programlama', Course.CourseType.REQUIRED, 4, 6, 30),
            ('SEC201', 'Mühendislik Etiği ve İletişim', Course.CourseType.ELECTIVE, 2, 4, 40),
            ('SEC202', 'Girişimcilik ve Proje Yönetimi', Course.CourseType.ELECTIVE, 2, 4, 40),
        ]
        courses = {}
        active_offerings = {}
        for code, title, ctype, credits, ects, quota in courses_spec:
            course_obj, _ = Course.objects.get_or_create(
                code=code,
                defaults={
                    'department': dept,
                    'title': title,
                    'course_type': ctype,
                    'credits': credits,
                    'ects': ects,
                },
            )
            courses[code] = course_obj
            off_obj, _ = CourseOffering.objects.get_or_create(
                course=course_obj,
                term=active_term,
                defaults={
                    'instructor': staff_profile,
                    'quota': quota,
                    'midterm_weight': 40,
                    'final_weight': 60,
                },
            )
            active_offerings[code] = off_obj

        self.seed_meetings()

        # Prerequisite: CEN201 requires CEN101 (min CC)
        CoursePrerequisite.objects.get_or_create(
            course=courses['CEN201'],
            prerequisite_course=courses['CEN101'],
            defaults={'min_grade': 'CC'},
        )

        # Past term CEN101 offering
        past_cen101_offering, _ = CourseOffering.objects.get_or_create(
            course=courses['CEN101'],
            term=past_term,
            defaults={
                'instructor': staff_profile,
                'quota': 30,
                'midterm_weight': 40,
                'final_weight': 60,
            },
        )
        now = timezone.now()

        # ogr1: past CEN101 passed with Vize 80 / Final 88 -> 85 (BA, GANO 3.50 >= 3.00 -> 45 AKTS limit)
        ogr1_past_enr, _ = Enrollment.objects.get_or_create(
            student=student_profiles['ogr1'],
            offering=past_cen101_offering,
            defaults={'status': Enrollment.Status.APPROVED},
        )
        if ogr1_past_enr.status != Enrollment.Status.APPROVED:
            ogr1_past_enr.status = Enrollment.Status.APPROVED
            ogr1_past_enr.save(update_fields=['status'])

        ogr1_grade, _ = Grade.objects.get_or_create(
            enrollment=ogr1_past_enr,
            defaults={
                'midterm_score': 80,
                'final_score': 88,
                'midterm_approved': True,
                'midterm_approved_at': now,
                'final_approved': True,
                'final_approved_at': now,
            },
        )
        ogr1_grade.midterm_score = 80
        ogr1_grade.final_score = 88
        ogr1_grade.midterm_approved = True
        ogr1_grade.midterm_approved_at = ogr1_grade.midterm_approved_at or now
        ogr1_grade.final_approved = True
        ogr1_grade.final_approved_at = ogr1_grade.final_approved_at or now
        ogr1_grade.save()

        # ogr3: past CEN101 with Vize 62 / Final 67 -> 65 (DC, GANO 1.50 < 3.00 -> 35 AKTS limit)
        ogr3_past_enr, _ = Enrollment.objects.get_or_create(
            student=student_profiles['ogr3'],
            offering=past_cen101_offering,
            defaults={'status': Enrollment.Status.APPROVED},
        )
        if ogr3_past_enr.status != Enrollment.Status.APPROVED:
            ogr3_past_enr.status = Enrollment.Status.APPROVED
            ogr3_past_enr.save(update_fields=['status'])

        ogr3_grade, _ = Grade.objects.get_or_create(
            enrollment=ogr3_past_enr,
            defaults={
                'midterm_score': 62,
                'final_score': 67,
                'midterm_approved': True,
                'midterm_approved_at': now,
                'final_approved': True,
                'final_approved_at': now,
            },
        )
        ogr3_grade.midterm_score = 62
        ogr3_grade.final_score = 67
        ogr3_grade.midterm_approved = True
        ogr3_grade.midterm_approved_at = ogr3_grade.midterm_approved_at or now
        ogr3_grade.final_approved = True
        ogr3_grade.final_approved_at = ogr3_grade.final_approved_at or now
        ogr3_grade.save()

        # Enroll ogr1 in active CEN201 so hoca1 can immediately test midterm/final grading & locking
        Enrollment.objects.get_or_create(
            student=student_profiles['ogr1'],
            offering=active_offerings['CEN201'],
            defaults={'status': Enrollment.Status.APPROVED},
        )

        # Default general announcement
        Announcement.objects.get_or_create(
            title='2026-2027 Güz Dönemi Ders Kayıtları ve Akademik Takvim',
            defaults={
                'category': Announcement.Category.GENERAL,
                'body': (
                    'Sevgili Öğrencilerimiz,\n\n'
                    '2026-2027 Güz dönemi ders kayıtları başlamıştır. Dönemlik en az 30 AKTS ders seçimi zorunludur. '
                    'Genel not ortalaması (GANO) 3.00 ve üzerinde olan öğrenciler 45 AKTS, 3.00 altında olan öğrenciler ise 35 AKTS\'ye kadar ders seçebilir.\n\n'
                    'Ders seçiminizi tamamladıktan sonra "Dönem Kaydını Kesinleştir" işlemiyle kaydınızı onaya göndermeyi unutmayınız.\n\n'
                    'Başarılı bir dönem dileriz.'
                ),
                'is_active': True,
            },
        )

        self.stdout.write(self.style.SUCCESS('Örnek veriler başarıyla oluşturuldu.'))
