"""Monthly statistics checks using synthetic records and an isolated test database."""
from datetime import date, datetime, timedelta, timezone

from django.test import TestCase

from .models import Listen, ListeningProfile, Track
from .statistics import monthly_listens, monthly_summary, top_artists, top_tracks


class MonthlyListensTests(TestCase):
    def setUp(self):
        self.profile = ListeningProfile.objects.create(
            username="sample-listener",
            username_key="sample-listener",
        )
        self.other_profile = ListeningProfile.objects.create(
            username="another-listener",
            username_key="another-listener",
        )
        self.track = Track.objects.create(
            artist="Sample Artist",
            title="Sample Track",
            artist_key="sample artist",
            title_key="sample track",
        )

    def play(self, played_at, profile=None):
        return Listen.objects.create(
            profile=profile if profile is not None else self.profile,
            track=self.track,
            played_at=played_at,
        )

    def test_local_month_includes_start_and_excludes_next_month(self):
        # Expected UTC instants are explicit, independent of month_bounds().
        # March and October have different offsets at their two boundaries.
        cases = [
            (date(2026, 11, 19), (2026, 10, 31, 23), (2026, 11, 30, 23)),
            (date(2026, 3, 1), (2026, 2, 28, 23), (2026, 3, 31, 22)),
            (date(2026, 10, 1), (2026, 9, 30, 22), (2026, 10, 31, 23)),
            (date(2026, 12, 1), (2026, 11, 30, 23), (2026, 12, 31, 23)),
            (date(2024, 2, 1), (2024, 1, 31, 23), (2024, 2, 29, 23)),
        ]
        for month, start_parts, end_parts in cases:
            with self.subTest(month=month):
                profile = ListeningProfile.objects.create(
                    username=f"boundary-{month:%Y-%m}",
                    username_key=f"boundary-{month:%Y-%m}",
                )
                start = datetime(*start_parts, tzinfo=timezone.utc)
                end = datetime(*end_parts, tzinfo=timezone.utc)
                self.play(start - timedelta(microseconds=1), profile=profile)
                first = self.play(start, profile=profile)
                last = self.play(end - timedelta(microseconds=1), profile=profile)
                self.play(end, profile=profile)

                self.assertCountEqual(
                    monthly_listens(profile, month),
                    [first, last],
                )

    def test_only_returns_the_requested_profile(self):
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        own_play = self.play(instant)
        self.play(instant, profile=self.other_profile)

        self.assertCountEqual(
            monthly_listens(self.profile, date(2026, 11, 1)),
            [own_play],
        )

    def test_repeated_track_plays_remain_separate(self):
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        first = self.play(instant)
        second = self.play(instant + timedelta(minutes=4))

        self.assertCountEqual(
            monthly_listens(self.profile, date(2026, 11, 1)),
            [first, second],
        )

    def test_month_without_saved_plays_returns_an_empty_queryset(self):
        self.play(datetime(2026, 10, 15, 12, tzinfo=timezone.utc))

        self.assertEqual(
            monthly_listens(self.profile, date(2026, 11, 1)).count(),
            0,
        )

    def test_uses_the_profiles_reporting_timezone(self):
        self.profile.reporting_timezone = "UTC"
        self.profile.save(update_fields=["reporting_timezone"])
        # Stockholm would place this play in November; UTC places it in October.
        self.play(datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc))
        first = self.play(datetime(2026, 11, 1, tzinfo=timezone.utc))
        # Stockholm would place this play in December; UTC keeps it in November.
        last = self.play(datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc))
        self.play(datetime(2026, 12, 1, tzinfo=timezone.utc))

        self.assertCountEqual(
            monthly_listens(self.profile, date(2026, 11, 1)),
            [first, last],
        )


class MonthlySummaryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.profile = ListeningProfile.objects.create(
            username="summary-listener",
            username_key="summary-listener",
        )
        cls.other_profile = ListeningProfile.objects.create(
            username="other-summary-listener",
            username_key="other-summary-listener",
        )
        cls.tracks = [
            Track.objects.create(
                artist=artist,
                title=title,
                artist_key=artist_key,
                title_key=title.lower(),
            )
            for artist, title, artist_key in [
                ("Sample Artist", "First Track", "sample artist"),
                ("SAMPLE ARTIST", "Second Track", "sample artist"),
                ("Another Artist", "Third Track", "another artist"),
            ]
        ]

    def test_counts_plays_and_distinct_normalized_artists(self):
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        for index, track in enumerate([
            self.tracks[0], self.tracks[0], self.tracks[1], self.tracks[2],
        ]):
            Listen.objects.create(
                profile=self.profile,
                track=track,
                played_at=instant + timedelta(minutes=4 * index),
            )

        self.assertEqual(
            monthly_summary(self.profile, date(2026, 11, 1)),
            {"plays": 4, "artist_count": 2, "known_duration_plays": 0,
             "estimated_minutes": None, "duration_coverage": 0.0},
        )

    def test_empty_month_has_zero_plays_and_artists(self):
        self.assertEqual(
            monthly_summary(self.profile, date(2026, 11, 1)),
            {"plays": 0, "artist_count": 0, "known_duration_plays": 0,
             "estimated_minutes": None, "duration_coverage": 0.0},
        )

    def test_excludes_other_profiles_and_months(self):
        self.tracks[2].duration_ms = 180_000
        self.tracks[2].save(update_fields=["duration_ms"])
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        Listen.objects.create(
            profile=self.profile, track=self.tracks[0], played_at=instant,
        )
        Listen.objects.create(
            profile=self.other_profile, track=self.tracks[2], played_at=instant,
        )
        Listen.objects.create(
            profile=self.profile,
            track=self.tracks[2],
            played_at=datetime(2026, 10, 10, 12, tzinfo=timezone.utc),
        )

        self.assertEqual(
            monthly_summary(self.profile, date(2026, 11, 1)),
            {"plays": 1, "artist_count": 1, "known_duration_plays": 0,
             "estimated_minutes": None, "duration_coverage": 0.0},
        )

    def test_counts_each_play_with_a_known_duration(self):
        self.tracks[0].duration_ms = 180_000
        self.tracks[0].save(update_fields=["duration_ms"])
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        for index, track in enumerate([
            self.tracks[0], self.tracks[0], self.tracks[1],
        ]):
            Listen.objects.create(
                profile=self.profile,
                track=track,
                played_at=instant + timedelta(minutes=4 * index),
            )

        self.assertEqual(
            monthly_summary(self.profile, date(2026, 11, 1)),
            {"plays": 3, "artist_count": 1, "known_duration_plays": 2,
             "estimated_minutes": 6.0, "duration_coverage": 2 / 3 * 100},
        )

    def test_all_plays_can_have_known_durations(self):
        for track in self.tracks[:2]:
            track.duration_ms = 180_000
            track.save(update_fields=["duration_ms"])
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        for index, track in enumerate(self.tracks[:2]):
            Listen.objects.create(
                profile=self.profile,
                track=track,
                played_at=instant + timedelta(minutes=4 * index),
            )

        self.assertEqual(
            monthly_summary(self.profile, date(2026, 11, 1)),
            {"plays": 2, "artist_count": 1, "known_duration_plays": 2,
             "estimated_minutes": 6.0, "duration_coverage": 100.0},
        )

    def test_sums_milliseconds_before_converting_without_rounding(self):
        for track, duration in zip(self.tracks[:2], [60_001, 60_002]):
            track.duration_ms = duration
            track.save(update_fields=["duration_ms"])
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        for index, track in enumerate([
            self.tracks[0], self.tracks[0], self.tracks[1], self.tracks[2],
        ]):
            Listen.objects.create(
                profile=self.profile,
                track=track,
                played_at=instant + timedelta(minutes=4 * index),
            )

        summary = monthly_summary(self.profile, date(2026, 11, 1))

        # 60,001 + 60,001 + 60,002 ms; the fourth play has no duration.
        self.assertAlmostEqual(summary["estimated_minutes"], 3.000066666666667)
        self.assertEqual(summary["known_duration_plays"], 3)
        self.assertEqual(summary["duration_coverage"], 75.0)


class TopArtistsTests(TestCase):
    def setUp(self):
        self.profile = ListeningProfile.objects.create(
            username="ranking-listener",
            username_key="ranking-listener",
        )
        self.other_profile = ListeningProfile.objects.create(
            username="other-ranking-listener",
            username_key="other-ranking-listener",
        )

    def track(self, artist, title="Sample Track"):
        return Track.objects.create(
            artist=artist,
            title=title,
            artist_key=artist.casefold(),
            title_key=title.casefold(),
        )

    def plays(self, track, count=1, profile=None, start=None):
        instant = start or datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        for index in range(count):
            Listen.objects.create(
                profile=profile if profile is not None else self.profile,
                track=track,
                played_at=instant + timedelta(minutes=4 * index),
            )

    def test_combines_tracks_and_case_variations_and_counts_repeated_plays(self):
        first = self.track("Sample Artist", "First Track")
        second = self.track("SAMPLE ARTIST", "Second Track")
        # A shared song title must not merge two different artists.
        other = self.track("Another Artist", "First Track")
        self.plays(first, count=2)
        self.plays(second)
        self.plays(other)

        self.assertEqual(
            top_artists(self.profile, date(2026, 11, 1)),
            [
                {"name": "SAMPLE ARTIST", "plays": 3, "rank": 1},
                {"name": "Another Artist", "plays": 1, "rank": 2},
            ],
        )

    def test_ties_share_rank_and_sort_by_normalized_artist_name(self):
        # Insert in a different order from both the ranking and the tie order.
        self.plays(self.track("Beta Band"), count=2)
        self.plays(self.track("Tail Artist"))
        self.plays(self.track("Zebra"), count=3)
        self.plays(self.track("amber"), count=2)

        self.assertEqual(
            top_artists(self.profile, date(2026, 11, 1)),
            [
                {"name": "Zebra", "plays": 3, "rank": 1},
                {"name": "amber", "plays": 2, "rank": 2},
                {"name": "Beta Band", "plays": 2, "rank": 2},
                {"name": "Tail Artist", "plays": 1, "rank": 4},
            ],
        )

    def test_excludes_other_profiles_and_months(self):
        own = self.track("Own Artist")
        excluded = self.track("Excluded Artist")
        self.plays(own)
        self.plays(excluded, count=3, profile=self.other_profile)
        self.plays(
            excluded,
            count=3,
            start=datetime(2026, 10, 15, 12, tzinfo=timezone.utc),
        )

        self.assertEqual(
            top_artists(self.profile, date(2026, 11, 1)),
            [{"name": "Own Artist", "plays": 1, "rank": 1}],
        )

    def test_empty_month_has_no_rankings(self):
        self.assertEqual(top_artists(self.profile, date(2026, 11, 1)), [])


class TopTracksTests(TestCase):
    def setUp(self):
        self.profile = ListeningProfile.objects.create(
            username="track-ranking-listener",
            username_key="track-ranking-listener",
        )
        self.other_profile = ListeningProfile.objects.create(
            username="other-track-ranking-listener",
            username_key="other-track-ranking-listener",
        )

    def track(self, title, artist="Sample Artist"):
        return Track.objects.create(
            artist=artist,
            title=title,
            artist_key=artist.casefold(),
            title_key=title.casefold(),
        )

    def plays(self, track, count=1, profile=None, start=None):
        instant = start or datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        for index in range(count):
            Listen.objects.create(
                profile=profile if profile is not None else self.profile,
                track=track,
                played_at=instant + timedelta(minutes=4 * index),
            )

    def test_counts_repeated_track_plays_across_album_names(self):
        track = self.track("Repeated Song")
        instant = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        for index, album in enumerate(["Original Album", "Compilation", ""]):
            Listen.objects.create(
                profile=self.profile,
                track=track,
                played_at=instant + timedelta(minutes=4 * index),
                album=album,
            )
        self.plays(self.track("Another Song"))

        self.assertEqual(
            top_tracks(self.profile, date(2026, 11, 1)),
            [
                {"title": "Repeated Song", "artist": "Sample Artist", "plays": 3, "rank": 1},
                {"title": "Another Song", "artist": "Sample Artist", "plays": 1, "rank": 2},
            ],
        )

    def test_keeps_live_versions_and_remixes_separate(self):
        self.plays(self.track("Song"), count=3)
        self.plays(self.track("Song - Live"), count=2)
        self.plays(self.track("Song (Remix)"))

        self.assertEqual(
            top_tracks(self.profile, date(2026, 11, 1)),
            [
                {"title": "Song", "artist": "Sample Artist", "plays": 3, "rank": 1},
                {"title": "Song - Live", "artist": "Sample Artist", "plays": 2, "rank": 2},
                {"title": "Song (Remix)", "artist": "Sample Artist", "plays": 1, "rank": 3},
            ],
        )

    def test_ties_sort_by_normalized_title_then_artist_and_share_ranks(self):
        self.plays(self.track("Blue Track", artist="Beta"), count=2)
        self.plays(self.track("Tail Track"))
        self.plays(self.track("Leader"), count=3)
        self.plays(self.track("Blue Track", artist="alpha"), count=2)
        self.plays(self.track("a song"), count=2)

        self.assertEqual(
            top_tracks(self.profile, date(2026, 11, 1)),
            [
                {"title": "Leader", "artist": "Sample Artist", "plays": 3, "rank": 1},
                {"title": "a song", "artist": "Sample Artist", "plays": 2, "rank": 2},
                {"title": "Blue Track", "artist": "alpha", "plays": 2, "rank": 2},
                {"title": "Blue Track", "artist": "Beta", "plays": 2, "rank": 2},
                {"title": "Tail Track", "artist": "Sample Artist", "plays": 1, "rank": 5},
            ],
        )

    def test_excludes_other_profiles_and_months(self):
        own = self.track("Own Track")
        excluded = self.track("Excluded Track")
        self.plays(own)
        self.plays(excluded, count=3, profile=self.other_profile)
        self.plays(
            excluded,
            count=3,
            start=datetime(2026, 10, 15, 12, tzinfo=timezone.utc),
        )

        self.assertEqual(
            top_tracks(self.profile, date(2026, 11, 1)),
            [{"title": "Own Track", "artist": "Sample Artist", "plays": 1, "rank": 1}],
        )

    def test_empty_month_has_no_rankings(self):
        self.assertEqual(top_tracks(self.profile, date(2026, 11, 1)), [])
