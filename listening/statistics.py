from .models import Listen
from .time_ranges import month_bounds


def monthly_listens(profile, month):
    """Return this profile's recorded plays for the selected month."""
    start, end = month_bounds(month, profile.reporting_timezone)
    return Listen.objects.filter(
        profile=profile,
        played_at__gte=start,
        played_at__lt=end,
    )

def monthly_summary(profile, month):
    listens = monthly_listens(profile, month)
    return {
        "plays": listens.count(),
        "artist_count": listens.values("track__artist_key").distinct().count(),
    }