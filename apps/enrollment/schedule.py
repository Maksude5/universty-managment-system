from django.core.exceptions import ValidationError

from apps.academics.models import CourseMeeting
from apps.enrollment.models import Enrollment


def selected_meetings(student, term):
    selected = Enrollment.objects.filter(
        student=student, offering__term=term,
        status__in=[Enrollment.Status.PENDING, Enrollment.Status.APPROVED],
    )
    return list(CourseMeeting.objects.filter(
        offering_id__in=selected.values('offering_id')
    ).select_related('offering__course'))


def find_conflict(meetings, selected):
    for first in meetings:
        for other in selected:
            if first.offering_id == other.offering_id or first.day != other.day:
                continue
            if first.start_time < other.end_time and other.start_time < first.end_time:
                return other
    return None


def check_schedule(student, term, offering=None):
    selected = selected_meetings(student, term)
    candidates = offering.meetings.all() if offering is not None else selected
    for meeting in candidates:
        other = find_conflict([meeting], selected)
        if other:
            raise ValidationError(
                f'{meeting.offering.course.code} ({meeting}) ile '
                f'{other.offering.course.code} ({other}) derslerinin saatleri çakışıyor.'
            )
