from django.db.models import Sum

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
    """Summarize saved plays; minutes estimate song lengths, not time heard."""
    listens = monthly_listens(profile, month)
    plays = listens.count()
    known_duration_plays = listens.filter(track__duration_ms__isnull=False).count()
    duration_ms = listens.aggregate(total=Sum("track__duration_ms"))["total"]

    return {
        "plays": plays,
        "artist_count": listens.values("track__artist_key").distinct().count(),
        "known_duration_plays": known_duration_plays,
        "estimated_minutes": duration_ms / 60_000 if duration_ms is not None else None,
        "duration_coverage": known_duration_plays / plays * 100 if plays else 0.0,
    }
