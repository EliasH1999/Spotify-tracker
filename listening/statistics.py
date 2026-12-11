from django.db.models import Count, Min, Sum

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


def top_artists(profile, month):
    """Rank normalized artists by plays; ties share ranks such as 1, 2, 2, 4."""
    rows = (
        monthly_listens(profile, month)
        .values("track__artist_key")
        .annotate(name=Min("track__artist"), plays=Count("pk"))
        .order_by("-plays", "track__artist_key")
    )

    return _with_ranks(
        {"name": row["name"], "plays": row["plays"]} for row in rows
    )


def top_tracks(profile, month):
    """Rank distinct stored tracks; title then artist breaks alphabetical ties."""
    rows = (
        monthly_listens(profile, month)
        .values(
            "track_id",
            "track__title",
            "track__artist",
            "track__title_key",
            "track__artist_key",
        )
        .annotate(plays=Count("pk"))
        .order_by("-plays", "track__title_key", "track__artist_key")
    )
    return _with_ranks(
        {"title": row["track__title"], "artist": row["track__artist"], "plays": row["plays"]}
        for row in rows
    )


def _with_ranks(rows):
    """Give equally counted rows the same rank without changing their order."""
    ranked_rows = []
    previous_plays = None
    rank = 0
    for position, row in enumerate(rows, start=1):
        if row["plays"] != previous_plays:
            rank = position
        ranked_rows.append({**row, "rank": rank})
        previous_plays = row["plays"]
    return ranked_rows
