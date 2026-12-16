import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import json  # noqa: E402

import build_book as b  # noqa: E402
import check_interior as k  # noqa: E402

BOOK = json.loads((ROOT / "examples" / "book.json").read_text(encoding="utf-8"))


class Book(unittest.TestCase):
    def test_sample_passes_the_print_checks(self):
        r = k.check(b.build(BOOK)[0])
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(r["pages"], 26)

    def test_shapes_match_the_requested_counts(self):
        for spec, items in zip(BOOK["puzzles"], b.build(BOOK)[1]):
            self.assertEqual({k: sum(i[0] == k for i in items) for k in spec["count"]}, spec["count"])

    def test_shapes_never_touch(self):
        for items in b.build(BOOK)[1]:
            for i, (_, x, y, r) in enumerate(items):
                for _, x2, y2, r2 in items[i + 1:]:
                    self.assertGreater(((x - x2) ** 2 + (y - y2) ** 2) ** .5, r + r2)

    def test_same_input_gives_the_same_file(self):
        self.assertEqual(b.build(BOOK)[0], b.build(BOOK)[0])

    def test_bad_input_is_refused(self):
        for count in ({"circle": 43}, {"dragon": 1}):
            with self.assertRaises(ValueError):
                b.puzzle({"count": count}, "x")


if __name__ == "__main__":
    unittest.main()
