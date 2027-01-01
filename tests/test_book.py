import sys
import struct
import time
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
                ("/S cs 1 scn 0 g 1 g 0 0 612 792 re f 0 sc 0 0 612 792 re f", near),
                ("BT /F 20 Tf 7 Tr 300 300 Td (AA) Tj ET 0 0 612 792 re f", far),  # letters that cut a fill
                ("0 0 m 100 100 m 200 100 l S", far),                    # a move draws nothing
                ("-50 300 50 50 re f", far),                             # beside the page, not on it
                ("20 w 30 300 m 30 400 l S", near),                      # half the line width
                ("100 300 m 0 350 0 400 100 450 c S", near),             # a curve that bends 25 pt from the edge
                ("100 300 m 20 350 20 400 100 450 c S", far),
                ("6 w 300 19 m 300 20 302 20 500 60 c S", near),         # the thick start of a curve
                ("6 w 27 300 m 100 300 150 250 200 250 c S", far),       # a curve with a flat end is not longer than it looks
                ("W n 2 300 50 50 re f", near)):                         # a cut without a path
            self.assertEqual(margins([ops] + [""] * 23, FONT + "/ColorSpace<</S[/Separation/Spot/DeviceCMYK 9 0 R]>>"), expected, ops)

    def test_pointed_corners_and_square_ends_count(self):
        near, far = [("warn", [1])], []
        for ops, expected in (
                ("4 w 30 300 m 200 320 l 200 280 l s", near),            # the tip reaches about 13 pt from the edge
                ("4 w 1 j 30 300 m 200 320 l 200 280 l s", far),         # round corners stay at 28 pt
                ("4 w 2 M 30 300 m 200 320 l 200 280 l s", far),         # the miter limit cuts the tip
                ("20 w 100 300 m 45 310 l 100 320 l S", near),
                ("20 w 2 J 38 300 m 138 400 l S", near),                 # a square end on a slanted line
                ("20 w 38 300 m 138 400 l S", far),
                ("20 w 28 300 m 500 300 l S", far),                      # an ordinary line ends where it is told to
                ("20 w 2 J 30 300 m 30 300 l S", near),                  # a square dot
                ("20 w 1 J 28 300 m 500 300 l S", near),                 # a round end reaches further
                ("4 w 1 j /G gs 30 300 m 200 320 l 200 280 l s", near),  # settings that arrive through a dictionary
                ("20 w 1 J 24 300 m h S", near),                         # round dots, closed at once or after a line without a length
                ("20 w 1 J 24 300 m 24 300 l h S", near),
                ("20 w 1 J 1 j 38 300 m h 400 300 l S", far),            # drawing goes on after it
                ("24 300 m h W n 0 0 612 792 re f", far),                # a cut without an inside hides everything
                ("300 300 m W n 0 0 612 792 re f", far),
                ("20 w 2 J 24 300 m h S", far),                          # only round ends make a dot of it
                ("20 w 24 300 m h S", far),                              # without round or square ends there is no dot
                ("20 w 1 Tr BT /F 20 Tf 35 300 Td (A) Tj ET", near + [("note", [1])])):  # outlined letters, whose corners can reach further
            self.assertEqual(margins([ops] + [""] * 23, FONT + "/ExtGState<</G<</LJ 0/ML 40>>>>"), expected, ops)

    def test_many_lines_in_one_path_are_measured_in_one_go(self):
        # A maze can be one path of thousands of lines, and a second path of curves that lie within the first lines or reach out of them.
        maze = "".join(f"{60 + i % 480} {60 + i // 480 * 4} m {62 + i % 480} {60 + i // 480 * 4} l " for i in range(20000)) + "S "
        begun = time.process_time()
        self.assertEqual(margins([maze] + [""] * 23), [])
        self.assertLess(time.process_time() - begun, 10)  # about 0.3 s; it was minutes when every line looked at all earlier ones
        for x, expected in ((100, []), (30, [("warn", [1])])):  # the curve reaches to a quarter of the way between x and 100, less half its width
            curve = f"6 w 90 290 m 120 290 l 120 460 l 90 460 l h 100 300 m {x} 350 {x} 400 100 450 c S"
            self.assertEqual(margins([curve.replace("6 w", "46 w")] + [""] * 23), expected, x)

    def test_transparent_ink_does_not_count(self):
        near, states = [("warn", [1])], FONT + "/ExtGState<</F<</ca 0>>/S<</CA 0>>/H<</ca .1>>>>"
        for ops, expected in (("/F gs 0 300 50 50 re f", []), ("/H gs 0 300 50 50 re f", near), ("/S gs 0 300 50 50 re f", near), ("/S gs 0 300 50 50 re S", []),
                              ("/F gs 0 300 50 50 re B", near), ("q /F gs Q 0 300 50 50 re f", near), ("/F gs BT /F 20 Tf 5 300 Td (A) Tj ET", [])):
            self.assertEqual(margins([ops] + [""] * 23, states), expected, ops)

    def test_a_comment_on_the_page_is_mentioned(self):
        for kind, expected in (("Stamp/AP<<>>", [("note", [1])]), ("Link", [])):
            data = b.make_pdf(["300 300 9 9 re f"] + [""] * 23).replace(b"/Contents 4 0 R", f"/Annots[<</Subtype/{kind}>>]/Contents 4 0 R".encode())
            self.assertEqual([(f["level"], f["pages"]) for f in k.check(data)["findings"] if f["rule"] == "margins"], expected, kind)

    def test_a_form_starts_with_the_state_of_the_page(self):
        for page, form, expected in (("40 w /X Do", "40 300 m 40 400 l S", [1]), ("1 g /X Do", "0 0 612 792 re f", []), ("/X Do", "0 0 612 792 re f", [1])):
            data = b.make_pdf([page] + [""] * 23).replace(b"/Resources<<>>", b"/Resources<</XObject<</X 99 0 R>>>>")
            data = data.replace(b"xref", f"99 0 obj\n<</Type/XObject/Subtype/Form/BBox[0 0 612 792]/Length {len(form)}>>\nstream\n{form}\nendstream\nendobj\nxref".encode(), 1)
            self.assertEqual([f["pages"] for f in k.check(data)["findings"] if f["rule"] == "margins"], [expected] if expected else [], page + form)

    def test_hidden_groups_and_white_masks_are_left_out(self):
        for page, x, expected in (("/G gs /X Do", "/Subtype/Form/Group<</S/Transparency>>/BBox[0 0 612 792]", []), ("/X Do", "/Subtype/Form/Group<</S/Transparency>>/BBox[0 0 612 792]", [1]),
                                  ("612 0 0 792 0 0 cm 1 g /X Do", "/Subtype/Image/ImageMask true/Width 9000/Height 9000", []),
                                  ("612 0 0 792 0 0 cm 0 g /X Do", "/Subtype/Image/ImageMask true/Width 9000/Height 9000", [1])):
            data = b.make_pdf([page] + [""] * 23).replace(b"/Resources<<>>", b"/Resources<</ExtGState<</G<</ca 0/CA 0>>>>/XObject<</X 99 0 R>>>>")
            form = "/H gs 0 0 612 792 re f"
            data = data.replace(b"xref", f"99 0 obj\n<<{x}/Resources<</ExtGState<</H<</ca 1>>>>>>/Length {len(form)}>>\nstream\n{form}\nendstream\nendobj\nxref".encode(), 1)
            self.assertEqual([f["pages"] for f in k.check(data)["findings"] if f["rule"] == "margins"], [expected] if expected else [], page + x)

    def test_text_is_measured_and_spaces_are_not(self):
        for text, expected in (("(AAAA)", []), ("(AAAAA)", [1]), ("(AAAA    )", []), (r"(AAA\101A)", [1]), ("<41 41 41 41 41>", [1]), ("[(AAAA) -900 (A)] ", [1])):
            show = "TJ" if text.startswith("[") else "Tj"
            self.assertEqual([p for _, w in margins([f"BT /F 20 Tf 500 300 Td {text} {show} ET"] + [""] * 23, FONT) for p in w][:1], expected, text)

    def test_a_bleed_book_is_judged_on_its_text_only(self):
        art, text = "0 0 612 792 re f", "BT /F 20 Tf 300 22 Td (A) Tj ET"
        self.assertEqual(margins([art] * 24, FONT, bleed=True), [("note", list(range(1, 25)))])  # it may have letters in it, so a person must look
        self.assertEqual(margins(["200 300 50 50 re f"] * 24, FONT, bleed=True), [])
        number = b.number(8, 10, 300, 30)
        self.assertEqual(margins([number] + [""] * 23, FONT, bleed=True), [("note", [1])])  # this program draws its numbers as lines
        self.assertEqual(margins([text] + [""] * 23, FONT, bleed=True), [("warn", [1])])  # 0.31 in: enough without bleed, not with it
        self.assertEqual(margins([text] + [""] * 23, FONT), [])

    def test_every_page_and_side_is_listed(self):
        found = [f for f in k.check(b.make_pdf(["5 5 50 50 re f"] * 32))["findings"] if f["rule"] == "margins"]
        self.assertEqual(found[0]["pages"], list(range(1, 33)))
        self.assertEqual(len(found[0]["sides"]), 64)
        self.assertEqual(found[0]["sides"][0], {"page": 1, "side": "inside", "distance": .0694, "needed": .375, "estimated": False})
        self.assertEqual(found[0]["sides"][2], {"page": 2, "side": "outside", "distance": .0694, "needed": .25, "estimated": False})
        self.assertEqual(k.listed([1, 2, 3, 5]), "1-3, 5")
        self.assertEqual(k.listed(range(1, 200, 2)).count(","), 99)

    def test_a_hair_under_the_limit_is_a_note(self):
        for inches, expected in ((.36, [("warn", [1])]), (.368, [("note", [1])]), (.3745, [("note", [1])]), (.375, [])):
            self.assertEqual(margins([f"{inches * 72} 300 50 50 re f"] + [""] * 23), expected, inches)

    def test_art_cut_to_a_shape_is_a_note(self):
        triangle = "0 0 m 300 0 l 0 300 l h W n "
        self.assertEqual(margins([triangle + "290 290 50 50 re f"] + [""] * 23), [])  # outside the box of the shape
        self.assertEqual(margins([triangle + "10 250 280 40 re f"] + [""] * 23), [("note", [1])])
        self.assertEqual(margins(["200 200 99 99 re W n .7 .7 -.7 .7 0 0 cm 0 0 900 900 re f"] + [""] * 23), [])  # an upright cut

    def test_page_boxes_and_units_are_mentioned(self):
        for extra, expected in (("/CropBox[0 0 612 792]", []), ("/CropBox[36 36 576 756]", [("note", [1])]), ("/UserUnit 2", [("note", [1])]), ("/UserUnit 1", [])):
            data = b.make_pdf(["15 300 9 9 re f" if expected else "300 300 9 9 re f"] + [""] * 23).replace(b"/Contents 4 0 R", f"{extra}/Contents 4 0 R".encode())
            self.assertEqual([(f["level"], f["pages"]) for f in k.check(data)["findings"] if f["rule"] == "margins"], expected, extra)

    def test_letters_are_measured_by_their_outlines(self):
        # A small TrueType font: letter 1 reaches from -200 to 900 although it is 500 wide; letter 2 is empty.
        def font(cmap):
            glyf = struct.pack(">5h", 1, -200, -100, 900, 800) + b"\0\0"
            head = b"\0" * 18 + struct.pack(">H", 1000) + b"\0" * 30 + struct.pack(">H", 0) + b"\0\0"
            tables = {b"head": head, b"maxp": b"\0\1\0\0\0\3", b"loca": struct.pack(">4H", 0, 0, len(glyf) // 2, len(glyf) // 2), b"glyf": glyf, b"cmap": cmap}
            data, at = struct.pack(">4s4H", b"\0\1\0\0", len(tables), 0, 0, 0), 12 + 16 * len(tables)
            for name, table in tables.items():
                data += name + struct.pack(">3I", 0, at, len(table))
                at += len(table)
            return data + b"".join(tables.values())
        four = struct.pack(">7H", 4, 32, 0, 4, 0, 0, 0) + struct.pack(">2H", 65, 0xFFFF) + b"\0\0" + struct.pack(">2H", 65, 0xFFFF) + struct.pack(">2H", 1 - 65 & 0xFFFF, 1) + b"\0" * 4
        six, zero = struct.pack(">5H", 6, 12, 0, 65, 1) + b"\0\1", struct.pack(">3H", 0, 262, 0) + bytes(65) + b"\1" + bytes(190)
        for platform, table, encoding in (((3, 1), four, "WinAnsiEncoding"), ((1, 0), six, None), ((1, 0), zero, None), ((3, 0), four, None)):
            o = k.Outlines(font(struct.pack(">4HI", 0, 1, *platform, 12) + table))
            self.assertEqual(o.simple(65, encoding, {}), 1, (platform, encoding))
            self.assertIsNone(o.simple(66, encoding, {}))
            self.assertEqual([round(v, 3) for v in o.box(1)], [-.2, -.1, .9, .8])
            self.assertEqual((o.box(2), o.box(3)), ((), None))
            o.glyf = len(o.d) - 5
            self.assertIsNone(o.box(1))  # the file ends too early
        # On the page: the letter is 10 wide but is drawn from 4 before its start to 18 after it, and the page needs 18 free on the right.
        cid = "/Font<</F<</Subtype/Type0/Encoding/Identity-H/DescendantFonts[<</DW 500/FontDescriptor<</FontFile2 98 0 R>>>>]>>>>"
        for x, text, expected in ((577, "0001", [("warn", [1])]), (575, "0001", []), (575, "00010002", []), (28, "0001", [("warn", [1])]), (32, "0001", [])):
            data = b.make_pdf([f"BT /F 20 Tf {x} 300 Td <{text}> Tj ET"] + [""] * 23).replace(b"/Resources<<>>", f"/Resources<<{cid}>>".encode())
            file = font(four).hex()
            data = data.replace(b"xref", f"98 0 obj\n<</Filter/ASCIIHexDecode/Length {len(file)}>>\nstream\n{file}\nendstream\nendobj\nxref".encode(), 1)
            slanted = k.check(data.replace(f"{x} 300 Td".encode(), f"1 0 .3 1 {x} 300 Tm".encode()))["findings"]
            self.assertTrue(all(side["estimated"] for f in slanted for side in f.get("sides", [])), x)  # on a slant the box reaches further than the letter
            pdf_font = [(f["level"], f["pages"]) for f in k.check(data)["findings"] if f["rule"] == "margins"]
            self.assertEqual(pdf_font, expected, (x, text))

        # The same letter through a table that says which code is which letter, and in a font with a list of changed codes.
        file = font(struct.pack(">4HI", 0, 1, 3, 1, 12) + four).hex()
        for resources, text in ((cid.replace("/DW 500", "/DW 500/CIDToGIDMap 97 0 R"), "0003"),
                                ("/Font<</F<</Subtype/TrueType/FirstChar 65/Widths[500 500]/Encoding<</BaseEncoding/WinAnsiEncoding/Differences[66/A/uni0041/quotesingle]>>"
                                 "/FontDescriptor<</FontFile2 98 0 R>>>>>>", ("41", "42", "43"))):
            for code in [text] if isinstance(text, str) else text:
                for x, expected in ((577, [("warn", [1])]), (575, [])):
                    data = b.make_pdf([f"BT /F 20 Tf {x} 300 Td <{code}> Tj ET"] + [""] * 23).replace(b"/Resources<<>>", f"/Resources<<{resources}>>".encode())
                    for n, hexed in ((98, file), (97, "0000000000000001")):
                        data = data.replace(b"xref", f"{n} 0 obj\n<</Filter/ASCIIHexDecode/Length {len(hexed)}>>\nstream\n{hexed}\nendstream\nendobj\nxref".encode(), 1)
                    self.assertEqual([(f["level"], f["pages"]) for f in k.check(data)["findings"] if f["rule"] == "margins"], expected, (code, x))

    def test_a_slanted_font_without_outlines_gets_some_room(self):
        slanted = FONT.replace("/CapHeight 700", "/CapHeight 700/ItalicAngle -12")
        for x, resources, expected in ((549, FONT, []), (549, slanted, [("note", [1])]), (552, FONT, [("note", [1])])):  # the end of an upright f can reach out a little
            self.assertEqual(margins([f"BT /F 40 Tf {x} 300 Td (A) Tj ET"] + [""] * 23, resources), expected)
        self.assertEqual(margins(["BT /F 40 Tf 562 300 Td (A) Tj ET"] + [""] * 23, slanted), [("warn", [1]), ("note", [1])])  # too close even when it does not lean, and then closer than measured

    def test_white_text_on_art_is_held_to_the_bleed_margin(self):
        near = [("warn", [1]), ("note", [1]), ("note", [1])]  # the text, its letters that may reach further, and the art
        white = "1 g BT /F 20 Tf 5 300 Td (AA) Tj ET"
        for page, expected in (("0 g 0 0 612 792 re f " + white, near), (white, []),
                               ("0 g 0 0 612 792 re f 1 G 1 Tr " + white, near),  # only the line around the letters, in white
                               ("0 g 200 300 50 50 re f " + white, []), (white + " 0 g 0 0 612 792 re f", [("note", [1])])):
            self.assertEqual(margins([page] + [""] * 23, FONT, bleed=True), expected, page)

        # A thick line under the text, within what an earlier shape covered: all of its width counts.
        line = "0 g 0 742 612 50 re f 0 0 612 50 re f 2 M 10 w 25 300 m 25 320 l S 1 g BT /F 4 Tf 20.5 305 Td (A) Tj ET"
        self.assertEqual(margins([line] + [""] * 23, FONT, bleed=True), near)

        strips = "0 g 0 742 612 50 re f 0 0 612 50 re f 2 300 90 150 re f " + white  # the third box lies within the space between the others
        self.assertEqual(margins([strips] + [""] * 23, FONT, bleed=True), near)

    def test_white_text_gets_the_same_warnings_as_black_text(self):
        art, slanted = "0 g 0 0 612 792 re f ", FONT.replace("/CapHeight 700", "/CapHeight 700/ItalicAngle -12")
        for x in (20, 26.9, 29, 40):  # too close, just under 27, only the end of the letter may be too close, and clear of the edge
            for black, white in (("0 g 0 Tr", "1 g 0 Tr"), ("0 G 4 w 1 Tr", "1 G 4 w 1 Tr")):
                text = [art + f"{color} BT /F 20 Tf {x + 2 * ('1 Tr' in color)} 300 Td (A) Tj ET" for color in (black, white)]
                found = [[(f["level"], f["message"], f.get("sides")) for f in k.check(b.make_pdf([page] + [""] * 23).replace(
                    b"/Resources<<>>", f"/Resources<<{slanted}>>".encode()), bleed=True)["findings"] if f["rule"] == "margins"] for page in text]
                self.assertEqual(found[0], found[1], (x, white))
                self.assertEqual(any("reach further" in message for _, message, _ in found[1]), x < 40, (x, white))

    def test_usual_letters_are_used_where_the_font_does_not_tell(self):
        tall = FONT.replace("/CapHeight 700", "/CapHeight 1112/Ascent 968").replace("FontFile2", "FontFile").replace("/Descent 0", "/Descent -241")
        letters = tall.replace("LastChar 65", "LastChar 122").replace("1000]", "1000 " + "500 " * 57 + "]")
        for text, expected in (("36 Tf 250 736.9 Td (AA)", []), ("36 Tf 250 750 Td (AA)", [("warn", [1])]),  # a cap height above the ascent is a mistake
                               ("20 Tf 250 20 Td (A7)", []), ("20 Tf 250 20 Td (Ag)", [("warn", [1])])):  # only some letters go below the line
            self.assertEqual(margins([f"BT /F {text} Tj ET"] + [""] * 23, letters), expected, text)
        data = b.make_pdf(["BT /F 20 Tf 5 300 Td (A) Tj ET 300 5 9 9 re f"] + [""] * 23).replace(b"/Resources<<>>", f"/Resources<<{tall}>>".encode())
        sides = [f for f in k.check(data)["findings"] if f["rule"] == "margins"][0]["sides"]
        self.assertEqual([(s["side"], s["estimated"]) for s in sides], [("inside", True), ("bottom", False)])

    def test_tips_of_outlined_letters_get_a_note(self):
        for join, expected in ((0, [("note", [1])]), (1, [])):
            self.assertEqual(margins([f"4 w {join} j BT 1 Tr /F 20 Tf 300 24 Td (A) Tj ET"] + [""] * 23, FONT), expected)

    def test_each_reason_to_look_names_its_pages(self):
        pages = ["BI /W 1 /H 1 /BPC 8 /CS /G ID x EI", "BT /F 20 Tf 300 300 Td (A) Tj ET", "BI /W 1 /H 1 /BPC 8 /CS /G ID x EI"]
        self.assertEqual(margins(pages + [""] * 21), [("note", [2]), ("note", [1, 3])])

    def test_a_slanted_line_of_text_is_measured_by_its_letters(self):
        # The lowest corner of the box around the whole line would be the start of the line; both ends stay clear of the edges.
        self.assertEqual(margins(["BT /F 20 Tf .7 .7 -.7 .7 45 100 Tm (AAAA) Tj ET"] + [""] * 23, FONT), [])

    def test_strange_files_do_not_stop_the_check(self):
        self.assertEqual(margins(["1" + "0" * 400 + " 0 0 1.5 0 0 cm 300 300 9 9 re S"] + [""] * 23), [("note", [1])])
        data = b.make_pdf(["300 300 9 9 re f"] + [""] * 23).replace(b"/Contents 4 0 R", b"/CropBox[0 0 612 79x2]/Contents 4 0 R")
        self.assertEqual([(f["level"], f["pages"]) for f in k.check(data)["findings"] if f["rule"] == "margins"], [("note", [1])])
        wide = "/Font<</F<</Type/Font/Subtype/Type0/Encoding/Identity-H/DescendantFonts[<</W[0 4000000000 500]>>]>>>>"
        self.assertEqual(margins(["BT /F 20 Tf 300 300 Td <0041> Tj ET"] + [""] * 23, wide), [])
        for turn, expected in (("null", []), ("0", []), ("90", [("note", [1])]), ("/X", [("note", [1])])):
            data = b.make_pdf(["300 300 9 9 re f"] + [""] * 23).replace(b"/Contents 4 0 R", f"/Rotate {turn}/Contents 4 0 R".encode())
            self.assertEqual([(f["level"], f["pages"]) for f in k.check(data)["findings"] if f["rule"] == "margins"], expected, turn)

    def test_spaces_are_found_in_the_character_map(self):
        for cmap, spaces in (("beginbfchar <0003> <0020> <0041> <0041> endbfchar", {3}), ("beginbfrange <0001> <0009> <001E> endbfrange", {3}),
                             ("beginbfrange <0003> <0004> [<0020> <0041>] <0020> <0020> <003D> endbfrange", {3})):
            data = b.make_pdf([""] * 24).replace(b"xref", f"99 0 obj\n<</Length {len(cmap)}>>\nstream\n{cmap}\nendstream\nendobj\nxref".encode(), 1)
            pdf = k.Pdf(data)
            pdf.objs[98] = {"Subtype": "Type0", "Encoding": "Identity-H", "DescendantFonts": [{}], "ToUnicode": k.Ref(99)}
            self.assertEqual({c for c, letter in pdf.font(k.Ref(98)).meant.items() if letter == " "}, spaces)

    def test_code_32_is_not_always_a_space(self):
        # LibreOffice numbers the letters of a font 1, 2, 3: here 3 is the space and 32 is a letter.
        cmap = "beginbfchar <01> <0041> <03> <0020> <20> <0042> endbfchar"
        font = "/Font<</F<</Type/Font/Subtype/TrueType/FirstChar 0/LastChar 32/Widths[" + "1000 " * 33 + "]/ToUnicode 99 0 R/FontDescriptor<</Descent 0/CapHeight 700/FontFile2 1 0 R>>>>>>"
        for text, expected in (("<0101010303>", []), ("<0101012020>", [("warn", [1]), ("note", [1])])):
            data = b.make_pdf([f"BT /F 20 Tf 510 300 Td {text} Tj ET"] + [""] * 23).replace(b"/Resources<<>>", f"/Resources<<{font}>>".encode())
            data = data.replace(b"xref", f"99 0 obj\n<</Length {len(cmap)}>>\nstream\n{cmap}\nendstream\nendobj\nxref".encode(), 1)
            self.assertEqual([(f["level"], f["pages"]) for f in k.check(data)["findings"] if f["rule"] == "margins"], expected, text)
        pdf = k.Pdf(b.make_pdf([""] * 24))
        pdf.objs[98] = {"Subtype": "Type0", "Encoding": "Identity-H", "DescendantFonts": [{}], "ToUnicode": k.Ref(99)}
        pdf.objs[99], pdf.streams[99] = {}, b"beginbfchar <0003> <2003> <0004> <3000> <0005> <0041> endbfchar"
        self.assertEqual([bool(pdf.font(k.Ref(98)).box(c)) for c in (3, 4, 5)], [False, False, True])  # wide spaces have no ink
        self.assertEqual({c: v for c, v in k.meanings(pdf, {"Subtype": "TrueType", "Encoding": {"Differences": [31, k.Name("space"), k.Name("A")]}}).items() if c in (31, 32)}, {31: " ", 32: "A"})

    def test_what_cannot_be_measured_is_said(self):
        found = margins(["0 300 50 50 re f BI /W 1 /H 1 /BPC 8 /CS /G ID x EI"] + [""] * 23)
        self.assertEqual(found, [("warn", [1]), ("note", [1])])  # what was found before the gap is kept
        self.assertEqual(margins(["BT /F 20 Tf 300 300 Td (A) Tj ET"] + [""] * 23), [("note", [1])])  # the font is missing
        self.assertEqual(margins(["BI /W 1 /H 1 /BPC 8 /CS /G ID x EI"] + [""] * 23), [("note", [1])])


FONT = "/Font<</F<</Type/Font/Subtype/TrueType/FirstChar 32/LastChar 65/Widths[" + "500 " * 33 + "1000]/FontDescriptor<</Descent 0/CapHeight 700/FontFile2 1 0 R>>>>>>"


def margins(pages, resources="", **options):
    """[(level, pages)] of the margin findings for a PDF with these page contents."""
    data = b.make_pdf(pages).replace(b"/Resources<<>>", f"/Resources<<{resources}>>".encode())
    return [(f["level"], f["pages"]) for f in k.check(data, **options)["findings"] if f["rule"] == "margins"]


if __name__ == "__main__":
    unittest.main()
