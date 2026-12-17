from django.shortcuts import render
from django.utils import timezone

from apps.academics.time_service import get_current_time

from apps.academics.models import AcademicTerm, CourseMeeting, CourseOffering
from apps.accounts.decorators import role_required
from apps.enrollment.models import Enrollment


@role_required(['STUDENT'])
def student_timetable(request):
    term = AcademicTerm.objects.filter(is_active=True).first()
    offerings = CourseOffering.objects.filter(
        pk__in=Enrollment.objects.filter(
            student__user=request.user, status=Enrollment.Status.APPROVED,
        ).values('offering_id'),
        term=term,
    ).select_related('course', 'instructor__user').prefetch_related('meetings')

    days = {number: [] for number in CourseMeeting.Day.values}
    unscheduled = []
    for offering in offerings:
        meetings = offering.meetings.all()
        if not meetings:
            unscheduled.append(offering.course)
        for meeting in meetings:
            days[meeting.day].append(meeting)

    # One row for each distinct time interval in the student's week.
    intervals = sorted({
        (m.start_time, m.end_time) for meetings in days.values() for m in meetings
    })
    # Insert only gaps that are free across the whole week.
    rows = []
    latest_end = None
    for start, end in intervals:
        if latest_end and start > latest_end:
            rows.append((latest_end, start, True))
        rows.append((start, end, False))
        latest_end = max(latest_end, end) if latest_end else end

    schedule = []
    for number, label in CourseMeeting.Day.choices:
        if number > 5 and not (days[6] or days[7]):
            continue
        slots = {}
        for meeting in days[number]:
            key = (meeting.start_time, meeting.end_time)
            slots.setdefault(key, []).append(meeting)
        schedule.append((label, [(slots.get((a, b), []), gap) for a, b, gap in rows], len(days[number])))

    return render(request, 'student/timetable.html', {
        'term': term, 'schedule': schedule if intervals else [],
        'intervals': intervals, 'rows': rows,
        'today': timezone.localtime(get_current_time()).isoweekday(),
        'day_count': sum(bool(items) for items in days.values()),
        'course_count': len(offerings) - len(unscheduled), 'unscheduled': unscheduled,
    })
