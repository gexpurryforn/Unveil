"""Working-day holiday calendars (observed dates).

NZ national public holidays (observed dates) transcribed from the
official Employment New Zealand table
(employment.govt.nz "Public holidays and anniversary dates", read
2026-12-26). Regional anniversary days are deliberately excluded —
a computed deadline can still differ where regional holidays apply,
and years outside the table fall back to Mon–Fri counting only.
"""

import datetime

NZ_NATIONAL = {
    2026: frozenset(
        [
            datetime.date(2026, 1, 1),
            datetime.date(2026, 1, 2),
            datetime.date(2026, 2, 6),
            datetime.date(2026, 4, 3),
            datetime.date(2026, 4, 6),
            datetime.date(2026, 4, 27),
            datetime.date(2026, 6, 1),
            datetime.date(2026, 7, 10),
            datetime.date(2026, 10, 26),
            datetime.date(2026, 12, 25),
            datetime.date(2026, 12, 28),
        ]
    ),
    2027: frozenset(
        [
            datetime.date(2027, 1, 1),
            datetime.date(2027, 1, 4),
            datetime.date(2027, 2, 8),
            datetime.date(2027, 3, 26),
            datetime.date(2027, 3, 29),
            datetime.date(2027, 4, 26),
            datetime.date(2027, 6, 7),
            datetime.date(2027, 6, 25),
            datetime.date(2027, 10, 25),
            datetime.date(2027, 12, 27),
            datetime.date(2027, 12, 28),
        ]
    ),
}

CALENDARS = {"NZ": NZ_NATIONAL}


def holidays_for(calendar_id, year):
    calendar = CALENDARS.get(calendar_id or "")
    if not calendar:
        return frozenset()
    return calendar.get(year, frozenset())
