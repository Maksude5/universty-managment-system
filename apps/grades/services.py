from decimal import Decimal, ROUND_HALF_UP


LETTER_GRADE_POINTS = {
    'AA': Decimal('4.0'),
    'BA': Decimal('3.5'),
    'BB': Decimal('3.0'),
    'CB': Decimal('2.5'),
    'CC': Decimal('2.0'),
    'DC': Decimal('1.5'),
    'DD': Decimal('1.0'),
    'FF': Decimal('0.0'),
}


def calculate_transcript(enrollments):
    """Return a cumulative AKTS-weighted GPA and course rows grouped by term."""
    term_groups = []
    groups_by_term_id = {}
    total_ects = 0
    weighted_total = Decimal('0')
    graded_course_count = 0

    for enrollment in enrollments:
        term = enrollment.offering.term
        ects = enrollment.offering.course.ects
        grade = getattr(enrollment, 'grade', None)
        group = groups_by_term_id.get(term.id)
        if group is None:
            group = {'term': term, 'rows': [], 'total_ects': 0}
            groups_by_term_id[term.id] = group
            term_groups.append(group)

        group['rows'].append({'enrollment': enrollment, 'grade': grade})
        if ects > 0:
            group['total_ects'] += ects

        if grade is None or ects <= 0:
            continue
        grade_points = LETTER_GRADE_POINTS.get(grade.letter)
        if grade_points is None:
            continue

        weighted_total += grade_points * ects
        total_ects += ects
        graded_course_count += 1

    gpa = None
    if total_ects:
        gpa = (weighted_total / total_ects).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )

    return {
        'term_groups': term_groups,
        'gpa': gpa,
        'graded_course_count': graded_course_count,
    }
