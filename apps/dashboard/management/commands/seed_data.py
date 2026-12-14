from datetime import date

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import (
    AcademicTerm,
    Course,
    CourseOffering,
    CoursePrerequisite,
    Department,
)
from apps.accounts.models import AcademicStaffProfile, StudentProfile, User
from apps.enrollment.models import Enrollment
from apps.grades.models import Grade


class Command(BaseCommand):
    help = 'UMS (CEN317) için başlangıç verilerini oluşturur.'

    @transaction.atomic
    def handle(self, *args, **options):
        dept, _ = Department.objects.get_or_create(
            code='CEN',
            defaults={'name': 'Bilgisayar Mühendisliği'},
        )

        past_term, _ = AcademicTerm.objects.get_or_create(
            name='2025-2026 Bahar',
            defaults={
                'start_date': date(2026, 2, 15),
                'end_date': date(2026, 6, 15),
                'is_active': False,
            },
        )
        active_term, _ = AcademicTerm.objects.get_or_create(
            name='2026-2027 Güz',
            defaults={
                'start_date': date(2026, 9, 21),
                'end_date': date(2027, 1, 15),
                'is_active': True,
            },
        )
        if not active_term.is_active:
            active_term.is_active = True
            active_term.save(update_fields=['is_active'])

        # Admin user
        admin_user, created = User.objects.get_or_create(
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

        # Courses
        cen101, _ = Course.objects.get_or_create(
            code='CEN101',
            defaults={
                'department': dept,
                'title': 'Programlama I',
                'credits': 4,
                'ects': 6,
            },
        )
        cen201, _ = Course.objects.get_or_create(
            code='CEN201',
            defaults={
                'department': dept,
                'title': 'Veri Yapıları',
                'credits': 4,
                'ects': 6,
            },
        )
        cen203, _ = Course.objects.get_or_create(
            code='CEN203',
            defaults={
                'department': dept,
                'title': 'Sayısal Tasarım',
                'credits': 3,
                'ects': 5,
            },
        )

        # Prerequisite: CEN201 requires CEN101
        CoursePrerequisite.objects.get_or_create(
            course=cen201,
            prerequisite_course=cen101,
            defaults={'min_grade': 'CC'},
        )

        # Active term offerings
        CourseOffering.objects.get_or_create(
            course=cen101,
            term=active_term,
            defaults={'instructor': staff_profile, 'quota': 30},
        )
        CourseOffering.objects.get_or_create(
            course=cen201,
            term=active_term,
            defaults={'instructor': staff_profile, 'quota': 30},
        )
        CourseOffering.objects.get_or_create(
            course=cen203,
            term=active_term,
            defaults={'instructor': staff_profile, 'quota': 1},
        )

        # Past term CEN101 offering & passed grade for ogr1 (score=85, BA, is_passed=True)
        past_cen101_offering, _ = CourseOffering.objects.get_or_create(
            course=cen101,
            term=past_term,
            defaults={'instructor': staff_profile, 'quota': 30},
        )
        ogr1_enrollment, _ = Enrollment.objects.get_or_create(
            student=student_profiles['ogr1'],
            offering=past_cen101_offering,
            defaults={'status': Enrollment.Status.APPROVED},
        )
        if ogr1_enrollment.status != Enrollment.Status.APPROVED:
            ogr1_enrollment.status = Enrollment.Status.APPROVED
            ogr1_enrollment.save(update_fields=['status'])

        grade_obj, _ = Grade.objects.get_or_create(
            enrollment=ogr1_enrollment,
            defaults={'score': 85},
        )
        grade_obj.score = 85
        grade_obj.save()

        self.stdout.write(self.style.SUCCESS('Örnek veriler başarıyla oluşturuldu.'))
