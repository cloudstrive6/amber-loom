"""The poster's daily alarm: told once a day when nothing is lined up, quiet otherwise, never in the way of posting."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import social

NOW = dt.datetime(2027, 1, 5, 3, 0, tzinfo=dt.timezone.utc)
at = lambda h: {"id": "x", "at": (NOW + dt.timedelta(hours=h)).isoformat()}


class Alarm(unittest.TestCase):
    def setUp(self):
        self.real = social.telegram, social.save
        self.sent, self.saved, self.up = [], [], True
        social.S = {}
        social.telegram = lambda t: bool(self.up and (self.sent.append(t) or True))
        social.save = lambda why="social: post state": self.saved.append(why)

    def tearDown(self):
        social.telegram, social.save = self.real

    def test_quiet_when_a_short_is_near(self):
        for posts in ([at(1)], [at(24)], [at(-5), at(23), at(60)]):
            social.alarm(posts, NOW)
        self.assertEqual((self.sent, self.saved), ([], []))

    def test_told_once_a_day(self):
        for h in (0, 1, 2, 24):
            social.alarm([at(-2), at(60)], NOW + dt.timedelta(hours=h))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.saved, ["notice: state"] * 2)

    def test_a_failed_notice_is_tried_again(self):
        self.up = False
        social.alarm([], NOW)
        self.assertEqual(self.saved, [])
        self.up = True
        social.alarm([], NOW)
        self.assertEqual(len(self.sent), 1)

    def test_a_broken_post_never_stops_posting(self):
        social.alarm([{"id": "x", "at": "nonsense"}, {}], NOW)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
