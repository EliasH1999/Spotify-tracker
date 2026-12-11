"""Real dashboard calculations with synthetic plays, never the owner's database."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from django.test import TestCase

from .identity import normalize_name
from .models import Listen, ListeningProfile, Track
from .statistics import build_monthly_dashboard, daily_activity, top_albums


class DashboardDataFixtures(TestCase):
    def setUp(self):
        self.profile = ListeningProfile.objects.create(
            username="dashboard-listener",
            username_key="dashboard-listener",
        )
        self.other_profile = ListeningProfile.objects.create(
            username="other-dashboard-listener",
            username_key="other-dashboard-listener",
        )
        self.track = self.make_track("First Track")

    def make_track(self, title, artist="Sample Artist", duration_ms=None):
        return Track.objects.create(
            title=title,
            artist=artist,
            title_key=normalize_name(title),
            artist_key=normalize_name(artist),
            duration_ms=duration_ms,
        )

    def play(self, instant=None, track=None, album="", profile=None):
        return Listen.objects.create(
            profile=profile if profile is not None else self.profile,
            track=track if track is not None else self.track,
            played_at=instant or datetime(2026, 11, 10, 12, tzinfo=timezone.utc),
            album=album,
        )


class TopAlbumsTests(DashboardDataFixtures):
    def test_combines_normalized_album_names_across_tracks_and_repeated_plays(self):
        second = self.make_track("Second Track", artist="SAMPLE ARTIST")
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        self.play(instant, album=" Sample Album ")
        self.play(instant + timedelta(minutes=4), album="Sample Album")
        self.play(track=second, album="sample album")
        self.play(instant + timedelta(minutes=8), album="Other Album")

        self.assertEqual(
            top_albums(self.profile, date(2026, 11, 1)),
            [
                {"name": "Sample Album", "artist": "SAMPLE ARTIST", "plays": 3, "rank": 1},
                {"name": "Other Album", "artist": "Sample Artist", "plays": 1, "rank": 2},
            ],
        )

    def test_same_album_name_by_different_artists_stays_separate(self):
        beta = self.make_track("Beta Track", artist="Beta")
        alpha = self.make_track("Alpha Track", artist="alpha")
        self.play(track=beta, album="Shared Title")
        self.play(track=alpha, album="Shared Title")

        self.assertEqual(
            top_albums(self.profile, date(2026, 11, 1)),
            [
                {"name": "Shared Title", "artist": "alpha", "plays": 1, "rank": 1},
                {"name": "Shared Title", "artist": "Beta", "plays": 1, "rank": 1},
            ],
        )

    def test_excludes_missing_names_other_profiles_and_other_months(self):
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        self.play(instant, album="Known Album")
        self.play(instant + timedelta(minutes=4), album="")
        self.play(instant + timedelta(minutes=8), album="  \t ")
        self.play(album="Other Profile", profile=self.other_profile)
        self.play(
            datetime(2026, 10, 15, 12, tzinfo=timezone.utc), album="Other Month",
        )

        self.assertEqual(
            top_albums(self.profile, date(2026, 11, 1)),
            [{"name": "Known Album", "artist": "Sample Artist", "plays": 1, "rank": 1}],
        )

    def test_no_named_albums_returns_an_empty_list(self):
        self.assertEqual(top_albums(self.profile, date(2026, 11, 1)), [])
        self.play(album=" ")
        self.assertEqual(top_albums(self.profile, date(2026, 11, 1)), [])


class DailyActivityTests(DashboardDataFixtures):
    def test_groups_by_local_date_and_fills_elapsed_days_with_zero(self):
        self.play(datetime(2026, 11, 5, 23, 30, tzinfo=timezone.utc))
        self.play(datetime(2026, 11, 6, 0, 30, tzinfo=timezone.utc))
        self.play(datetime(2026, 11, 7, 12, tzinfo=timezone.utc))
        self.play(
            datetime(2026, 11, 6, 12, tzinfo=timezone.utc), profile=self.other_profile,
        )
        self.play(datetime(2026, 10, 15, 12, tzinfo=timezone.utc))

        rows = daily_activity(
            self.profile, date(2026, 11, 1), today=date(2026, 12, 11),
        )

        expected = [0] * 30
        expected[5] = 2
        expected[6] = 1
        self.assertEqual([row["day"] for row in rows], list(range(1, 31)))
        self.assertEqual([row["plays"] for row in rows], expected)

    def test_current_month_has_zeroes_for_elapsed_days_and_none_for_future_days(self):
        self.play(datetime(2026, 11, 2, 12, tzinfo=timezone.utc))
        self.play(datetime(2026, 11, 2, 13, tzinfo=timezone.utc))

        rows = daily_activity(
            self.profile, date(2026, 11, 19), today=date(2026, 11, 4),
        )

        self.assertEqual([row["plays"] for row in rows], [0, 2, 0, 0] + [None] * 26)

    def test_spring_clock_change_keeps_plays_on_the_correct_local_day(self):
        # UTC 23:30 is local midnight; the other instants straddle the clock jump.
        for instant in [
            datetime(2026, 3, 28, 23, 30, tzinfo=timezone.utc),
            datetime(2026, 3, 29, 0, 30, tzinfo=timezone.utc),
            datetime(2026, 3, 29, 1, 30, tzinfo=timezone.utc),
        ]:
            self.play(instant)

        rows = daily_activity(
            self.profile, date(2026, 3, 1), today=date(2026, 4, 1),
        )

        self.assertEqual(rows[28]["plays"], 3)
        self.assertEqual(sum(row["plays"] for row in rows), 3)

    def test_autumn_repeated_hour_counts_both_distinct_plays(self):
        # Both instants read 02:30 locally, on opposite sides of the clock change.
        self.play(datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc))
        self.play(datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc))

        rows = daily_activity(
            self.profile, date(2026, 10, 1), today=date(2026, 11, 1),
        )

        self.assertEqual(rows[24]["plays"], 2)
        self.assertEqual(sum(row["plays"] for row in rows), 2)

    @patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 11, 1, 3, 30, tzinfo=timezone.utc),
    )
    def test_uses_the_profiles_local_today_and_calendar_dates(self, mocked_now):
        self.profile.reporting_timezone = "America/New_York"
        self.profile.save(update_fields=["reporting_timezone"])
        self.play(datetime(2026, 11, 1, 3, 10, tzinfo=timezone.utc))

        october = daily_activity(self.profile, date(2026, 10, 1))
        november = daily_activity(self.profile, date(2026, 11, 1))

        self.assertEqual(october[-1]["plays"], 1)
        self.assertEqual(sum(row["plays"] for row in october), 1)
        self.assertTrue(all(row["plays"] is None for row in november))

    def test_calendar_lengths_include_leap_years_and_december(self):
        for month, expected_days in [
            (date(2024, 2, 1), 29),
            (date(2025, 2, 1), 28),
            (date(2026, 12, 1), 31),
        ]:
            with self.subTest(month=month):
                rows = daily_activity(self.profile, month, today=date(2027, 1, 1))
                self.assertEqual(len(rows), expected_days)
                self.assertTrue(all(row["plays"] == 0 for row in rows))


class MonthlyDashboardTests(DashboardDataFixtures):
    def test_totals_rankings_and_chart_agree_with_missing_metadata(self):
        self.track.duration_ms = 180_000
        self.track.save(update_fields=["duration_ms"])
        unknown = self.make_track("Unknown Duration", artist="Another Artist")
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        self.play(instant, album="Known Album")
        self.play(instant + timedelta(minutes=4), album="Known Album")
        self.play(track=unknown)

        result = build_monthly_dashboard(
            self.profile, date(2026, 11, 1), today=date(2026, 11, 12),
        )

        self.assertEqual(result["plays"], 3)
        self.assertEqual(result["artist_count"], 2)
        self.assertEqual(result["album_count"], 1)
        self.assertEqual(result["missing_album_plays"], 1)
        self.assertEqual(result["estimated_minutes"], 6.0)
        self.assertAlmostEqual(result["duration_coverage"], 66.66666666666667)
        self.assertEqual(result["known_duration_plays"], 2)
        self.assertEqual(result["available_days"], 12)
        self.assertEqual(result["month_days"], 30)
        for key in ["artists", "tracks"]:
            self.assertEqual(sum(row["plays"] for row in result[key]), 3)
        self.assertEqual(sum(row["plays"] for row in result["albums"]), 2)
        self.assertEqual(sum(day["plays"] or 0 for day in result["activity"]), 3)
        self.assertEqual(result["activity"][9]["height"], 100)
        self.assertTrue(all(day["height"] == 0 for day in result["activity"][:9]))
        self.assertTrue(all(day["plays"] is None for day in result["activity"][12:]))

    def test_empty_month_has_no_invented_rankings_or_chart_heights(self):
        result = build_monthly_dashboard(
            self.profile, date(2026, 11, 1), today=date(2026, 11, 4),
        )

        self.assertEqual(result["plays"], 0)
        self.assertEqual(result["albums"], [])
        self.assertEqual(result["artists"], [])
        self.assertEqual(result["tracks"], [])
        self.assertEqual(result["album_count"], 0)
        self.assertEqual(result["missing_album_plays"], 0)
        self.assertIsNone(result["estimated_minutes"])
        self.assertEqual(result["duration_coverage"], 0.0)
        self.assertEqual([day["plays"] for day in result["activity"][:4]], [0] * 4)
        self.assertTrue(all(day["height"] == 0 for day in result["activity"]))
