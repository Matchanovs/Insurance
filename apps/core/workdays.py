from datetime import timedelta

from django.utils import timezone


def add_working_days(start, days: int):
    """Same clock time after `days` working days (Monday-Friday, company time zone)."""
    moment = timezone.localtime(start)
    while days > 0:
        moment += timedelta(days=1)
        if moment.weekday() < 5:
            days -= 1
    return moment
