from datetime import time
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from apps.academics.models import CourseMeeting
from apps.accounts.models import User
from apps.enrollment.models import Enrollment
from apps.grades.models import Grade


class DemoScheduleTests(TestCase):
    def test_meetings_only_on_empty_database(self):
        call_command('seed_data', '--meetings-only', stdout=StringIO())
        self.assertFalse(User.objects.exists())
        self.assertFalse(CourseMeeting.objects.exists())

    def test_sample_schedule_and_safe_repair(self):
        call_command('seed_data', stdout=StringIO())
        meetings = CourseMeeting.objects.all()
        self.assertEqual(meetings.filter(offering__course__department__code='CEN').count(), 10)
        self.assertEqual(meetings.filter(offering__course__department__code='EEE').count(), 9)
        self.assertEqual(meetings.count(), 19)
        self.assertEqual(meetings.filter(
            offering__course__code__in=['SEC201', 'SEC202'],
            day=5, start_time=time(9), end_time=time(11),
        ).count(), 2)
        custom = meetings.get(offering__course__code='MAT101')
        custom.room = 'D301'
        custom.start_time = time(14)
        custom.save()
        meetings.filter(offering__course__code='FIZ101').delete()
        before = [list(model.objects.order_by('pk').values()) for model in (User, Enrollment, Grade)]
        for _ in range(2):
            call_command('seed_data', '--meetings-only', stdout=StringIO())
        self.assertEqual(meetings.count(), 19)
        self.assertTrue(meetings.filter(offering__course__code='FIZ101', room='B101').exists())
        custom.refresh_from_db()
        self.assertEqual((custom.start_time, custom.room), (time(14), 'D301'))
        self.assertEqual(before, [list(model.objects.order_by('pk').values())
                                  for model in (User, Enrollment, Grade)])
