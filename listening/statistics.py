from calendar import monthrange
from zoneinfo import ZoneInfo

from django.db.models import Count, Min, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from .identity import normalize_name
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


def top_albums(profile, month):
    """Rank recorded artist/album pairs, excluding absent album names."""
    rows = (
        monthly_listens(profile, month)
        .values("track__artist_key", "album")
        .annotate(artist=Min("track__artist"), plays=Count("pk"))
        .order_by()
    )
    albums = {}
    for row in rows:
        album_key = normalize_name(row["album"])
        if not album_key:
            continue
        key = (row["track__artist_key"], album_key)
        album = albums.setdefault(key, {
            "name": row["album"].strip(),
            "artist": row["artist"],
            "artist_key": row["track__artist_key"],
            "album_key": album_key,
            "plays": 0,
        })
        album["plays"] += row["plays"]
        # Keep a deterministic source spelling when names vary between plays.
        album["name"] = min(album["name"], row["album"].strip())
        album["artist"] = min(album["artist"], row["artist"])

    ordered = sorted(
        albums.values(),
        key=lambda album: (-album["plays"], album["album_key"], album["artist_key"]),
    )
    return _with_ranks(
        {"name": album["name"], "artist": album["artist"], "plays": album["plays"]}
        for album in ordered
    )


def daily_activity(profile, month, today=None):
    """Return local daily counts, with None for days that have not happened."""
    month = month.replace(day=1)
    zone = ZoneInfo(profile.reporting_timezone)
    if today is None:
        today = timezone.localdate(timezone=zone)
    rows = (
        monthly_listens(profile, month)
        .annotate(day=TruncDate("played_at", tzinfo=zone))
        .values("day")
        .annotate(plays=Count("pk"))
        .order_by("day")
    )
    counts = {row["day"].day: row["plays"] for row in rows}
    return [
        {
            "day": day,
            "plays": counts.get(day, 0) if month.replace(day=day) <= today else None,
        }
        for day in range(1, monthrange(month.year, month.month)[1] + 1)
    ]


def build_monthly_dashboard(profile, month, today=None):
    """Collect saved statistics and chart display values without API requests."""
    summary = monthly_summary(profile, month)
    albums = top_albums(profile, month)
    activity = daily_activity(profile, month, today=today)
    peak = max((day["plays"] or 0 for day in activity), default=0)
    labels = {1, 5, 10, 15, 20, 25, len(activity)}
    for day in activity:
        day["height"] = round((day["plays"] or 0) / peak * 100) if peak else 0
        day["label"] = day["day"] in labels

    return {
        **summary,
        "artists": top_artists(profile, month),
        "tracks": top_tracks(profile, month),
        "albums": albums,
        "album_count": len(albums),
        "missing_album_plays": summary["plays"] - sum(album["plays"] for album in albums),
        "activity": activity,
        "month_days": len(activity),
        "available_days": sum(day["plays"] is not None for day in activity),
    }
