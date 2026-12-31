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

    def test_the_sample_keeps_the_margins(self):
        self.assertNotIn("margins", [f["rule"] for f in k.check(b.build(BOOK)[0])["findings"]])

    def test_a_shape_in_the_margin_is_reported_with_its_page_and_side(self):
        # The inside edge is the left of an odd page and the right of an even one. All four boxes sit 0.3 in from one side.
        for page, x, side in ((3, 21.6, "inside"), (4, 540.4, "inside"), (3, 540.4, None), (4, 21.6, None)):
            found = margins([f"{x} 300 50 50 re f" if i == page else "" for i in range(1, 25)])
            self.assertEqual(found, [("warn", [page])] if side else [], (page, x))
        text = k.check(b.make_pdf(["100 5 50 50 re f"] * 24))["findings"][0]["message"]
        self.assertIn("0.07 in from the bottom edge on page 1", text)

    def test_the_inside_margin_grows_with_the_page_count(self):
        for pages, inches in ((150, .375), (151, .5), (301, .625), (501, .75), (701, .875)):
            for gap, expected in ((inches, []), (inches - .05, [("warn", [1])])):
                self.assertEqual(margins([f"{gap * 72} 300 50 50 re f"] + [""] * (pages - 1)), expected, (pages, gap))

    def test_only_visible_ink_counts(self):
        near, far = [("warn", [1])], []
        for ops, expected in (
                ("1 1 1 rg 0 0 612 792 re f", far),                      # a white background
                (".9999966 1 1 rg 0 0 612 792 re f", far),               # white as macOS writes it
                ("0 0 612 792 re W n 300 300 10 10 re f", far),          # a clipping path is not drawn
                ("200 200 99 99 re W n 0 0 612 792 re f", far),          # art cut to a box
                ("q 200 200 99 99 re W n Q 0 0 612 792 re f", near),     # the cut ends with Q
                ("2 0 0 2 0 0 cm 20 100 50 50 re f", far),               # scaled away from the edge
                (".5 0 0 .5 0 0 cm 40 400 50 50 re f", near),            # scaled towards it
                ("20 w 30 300 m 30 400 l S", near),                      # half the line width
                ("100 300 m 0 350 0 400 100 450 c S", near),             # a curve that bends 25 pt from the edge
                ("100 300 m 20 350 20 400 100 450 c S", far)):           # its control points alone do not count
            self.assertEqual(margins([ops] + [""] * 23), expected, ops)

    def test_text_is_measured_and_spaces_are_not(self):
        for text, expected in (("(AAAA)", []), ("(AAAAA)", [1]), ("(AAAA    )", []), (r"(AAA\101A)", [1]), ("<41 41 41 41 41>", [1]), ("[(AAAA) -900 (A)] ", [1])):
            show = "TJ" if text.startswith("[") else "Tj"
            self.assertEqual([p for _, w in margins([f"BT /F 20 Tf 500 300 Td {text} {show} ET"] + [""] * 23, FONT) for p in w], expected, text)

    def test_a_bleed_book_is_judged_on_its_text_only(self):
        art, text = "0 0 612 792 re f", "BT /F 20 Tf 300 22 Td (A) Tj ET"
        self.assertEqual(margins([art] * 24, FONT, bleed=True), [])
        self.assertEqual(margins([text] + [""] * 23, FONT, bleed=True), [("warn", [1])])  # 0.31 in: enough without bleed, not with it
        self.assertEqual(margins([text] + [""] * 23, FONT), [])

    def test_what_cannot_be_measured_is_said(self):
        self.assertEqual(margins(["BT /F 20 Tf 300 300 Td (A) Tj ET"] + [""] * 23), [("note", [1])])  # the font is missing
        self.assertEqual(margins(["BI /W 1 /H 1 /BPC 8 /CS /G ID x EI"] + [""] * 23), [("note", [1])])


FONT = "/Font<</F<</Type/Font/Subtype/TrueType/FirstChar 32/LastChar 65/Widths[" + "500 " * 33 + "1000]/FontDescriptor<</Descent 0/CapHeight 700/FontFile2 1 0 R>>>>>>"


def margins(pages, resources="", **options):
    """[(level, pages)] of the margin findings for a PDF with these page contents."""
    data = b.make_pdf(pages).replace(b"/Resources<<>>", f"/Resources<<{resources}>>".encode())
    return [(f["level"], f["pages"]) for f in k.check(data, **options)["findings"] if f["rule"] == "margins"]


if __name__ == "__main__":
    unittest.main()
