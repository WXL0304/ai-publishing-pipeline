"""Pre-upload checks for a paperback interior PDF (Python standard library only, read-only).

Usage: python check_interior.py interior.pdf [--trim 8.5x11] [--min-dpi 300] [--bleed] [--json]
Exit code: 0 no failures, 1 at least one failure, 2 the file could not be read.

Limits come from KDP help pages read on 2026-12-15 (see README.md); the margin limits come from a copy saved on
2026-10-27 of https://kdp.amazon.com/en_US/help/topic/GVBQ3CMEQW3W2VL6. Check them again before upload.
"""
import argparse
import base64
import json
import math
import re
import sys
import zlib

PAGES = (24, 828)       # widest paperback range; ink, paper and trim can narrow it
BLANK_INSIDE, BLANK_END = 4, 10
SPINE_TEXT_MIN = 80  # KDP pages say 79 or 80; the stricter value is used
GUTTER = ((150, .375), (300, .5), (500, .625), (700, .75), (828, .875))  # up to this many pages: inside margin, in
CLOSE = .01  # in; this much under a limit is a note and not a warning, because positions are estimates
OUTSIDE, OUTSIDE_BLEED = .25, .375  # in, from the edge of the page; a bleed page is 0.125 in larger on these sides
STEPS = [(1 - math.cos(math.pi * k / 16)) / 2 for k in range(1, 16)]  # where the sides of a thick curve are measured
SHOWN = 20  # page sides printed for one finding; --json has all of them
WS = b"\x00\t\n\x0c\r "
DELIM = b"()<>[]{}/%"


INTEGER, REAL = re.compile(rb"[+-]?\d+").fullmatch, re.compile(rb"[+-]?(\d+\.\d*|\.\d+)").fullmatch


class PdfError(Exception):
    pass


class Ref(int):
    pass


class Name(str):
    pass


class Lexer:
    def __init__(self, data, pos=0):
        self.d, self.p = data, pos

    def skip(self):
        d = self.d
        while self.p < len(d):
            if d[self.p] in WS:
                self.p += 1
            elif d[self.p] == 37:  # comment
                while self.p < len(d) and d[self.p] not in b"\r\n":
                    self.p += 1
            else:
                return

    def next(self):
        """Return a Python value, or bytes for an operator/keyword; None at the end."""
        self.skip()
        d, p = self.d, self.p
        if p >= len(d):
            return None
        two = d[p:p + 2]
        if two == b"<<":
            self.p += 2
            out = {}
            while True:
                k = self.next()
                if k == b">>" or k is None:
                    return out
                out[k] = self.value()
        if two == b">>":
            self.p += 2
            return b">>"
        c = d[p:p + 1]
        if c == b"[":
            self.p += 1
            out = []
            while True:
                v = self.value()
                if v == b"]" or v is None:
                    return out
                out.append(v)
        if c in (b"]", b"{", b"}"):
            self.p += 1
            return c
        if c == b"(":
            return self.string()
        if c == b"<":
            e = d.index(b">", p)
            self.p = e + 1
            return ("hex", d[p + 1:e])
        if c == b"/":
            e = p + 1
            while e < len(d) and d[e] not in WS and d[e] not in DELIM:
                e += 1
            self.p = e
            return Name(d[p + 1:e].decode("latin-1"))
        e = p
        while e < len(d) and d[e] not in WS and d[e] not in DELIM:
            e += 1
        if e == p:
            self.p += 1
            return c
        tok = d[p:e]
        self.p = e
        if tok[0] in b"+-.0123456789":
            if INTEGER(tok):
                return int(tok)
            if REAL(tok):
                return float(tok)
        return tok

    def string(self):
        d, depth, i = self.d, 0, self.p
        while i < len(d):
            if d[i] == 92:
                i += 1
            elif d[i] == 40:
                depth += 1
            elif d[i] == 41:
                depth -= 1
                if depth == 0:
                    break
            i += 1
        s = d[self.p + 1:i]
        self.p = i + 1
        return ("str", s)

    def value(self):
        v = self.next()
        if type(v) is int:
            m = re.compile(rb"\s+\d+\s+R(?![A-Za-z])").match(self.d, self.p)
            if m:
                self.p = m.end()
                return Ref(v)
        return v


class Pdf:
    def __init__(self, data):
        if not data.startswith(b"%PDF"):
            raise PdfError("not a PDF file")
        self.objs, self.streams, self.fonts, self.words = {}, {}, {}, {}
        pos = 0
        rx = re.compile(rb"(\d+)\s+\d+\s+obj\b")
        pending = []
        while True:
            m = rx.search(data, pos)
            if not m:
                break
            num, lx = int(m.group(1)), Lexer(data, m.end())
            val = lx.value()
            lx.skip()
            pos = lx.p
            if isinstance(val, dict) and data[pos:pos + 6] == b"stream":
                start = pos + 6
                start += 2 if data[start:start + 2] == b"\r\n" else 1
                length = val.get("Length")
                end = start + length if type(length) is int else -1
                if end < 0 or data[end:end + 20].lstrip()[:9] != b"endstream":
                    end = data.find(b"endstream", start)
                    if end < 0:
                        raise PdfError("a stream has no end")
                self.streams[num] = data[start:end]
                pos = end
                if val.get("Type") == "ObjStm":
                    pending.append(num)
            self.objs[num] = val
        self.trailer = {}
        for m in re.finditer(rb"trailer", data):
            t = Lexer(data, m.end()).value()
            if isinstance(t, dict):
                self.trailer.update(t)
        for o in self.objs.values():
            if isinstance(o, dict) and o.get("Type") == "XRef":
                self.trailer.update({k: v for k, v in o.items() if k in ("Root", "Encrypt")})
        if "Encrypt" in self.trailer:
            raise PdfError("the file is encrypted")
        for num in pending:
            head, raw = self.objs[num], self.decode(num)
            nums = [int(x) for x in raw[:self.get(head["First"])].split()]
            for i in range(0, len(nums), 2):
                self.objs.setdefault(nums[i], Lexer(raw, self.get(head["First"]) + nums[i + 1]).value())

    def get(self, v):
        for _ in range(20):
            if not isinstance(v, Ref):
                return v
            v = self.objs.get(int(v))
        raise PdfError("circular reference")

    def decode(self, num):
        raw, filters = self.streams[num], self.get(self.objs[num].get("Filter")) or []
        for f in filters if isinstance(filters, list) else [filters]:
            f = self.get(f)
            if f in ("FlateDecode", "Fl"):
                raw = zlib.decompressobj().decompress(raw)
            elif f in ("ASCIIHexDecode", "AHx"):
                raw = codes(("hex", raw.split(b">")[0]))
            elif f in ("ASCII85Decode", "A85"):
                raw = base64.a85decode(raw.strip().removesuffix(b"~>"))
            else:
                raise PdfError(f"unsupported filter {f}")
        return raw

    def read(self, content):
        """The words of a page or form, up to the first inline image. The two readers of a page share them."""
        if content not in self.words:
            lx, words = Lexer(content), []
            while (tok := lx.next()) is not None:
                words.append(tok)
                if tok == b"BI":
                    break
            self.words[content] = words
        return self.words[content]

    def font(self, ref):
        if ref is None:
            raise Unmeasured("a missing font")
        key = int(ref) if isinstance(ref, Ref) else id(ref)
        if key not in self.fonts:
            self.fonts[key] = Font(self, ref)
        return self.fonts[key]

    def pages(self):
        root = self.get(self.trailer.get("Root"))
        if not isinstance(root, dict):
            raise PdfError("no document catalog")
        out, seen = [], set()

        def walk(ref, inherited):
            if int(ref) in seen:
                raise PdfError("the page tree loops")
            seen.add(int(ref))
            node = self.get(ref)
            inherited = {**inherited, **{k: node[k] for k in ("MediaBox", "CropBox", "Resources", "Rotate") if k in node}}
            if node.get("Type") == "Pages" or "Kids" in node:
                for kid in self.get(node["Kids"]):
                    walk(kid, inherited)
            else:
                out.append({**inherited, **node})
        walk(root["Pages"], {})
        return out


def mul(a, b):
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


PAINT = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"Tj", b"TJ", b"'", b'"', b"sh", b"BI"}


def inspect(pdf, content, resources, ctm, fonts, images, depth=0):
    """Return True if anything is painted; collect fonts used and effective image resolution."""
    res = pdf.get(resources) or {}
    xobjects, fontmap = pdf.get(res.get("XObject")) or {}, pdf.get(res.get("Font")) or {}
    stack, args, painted = [], [], False
    for tok in pdf.read(content):
        if not isinstance(tok, bytes):
            args.append(tok)
            continue
        if tok == b"q":
            stack.append(ctm)
        elif tok == b"Q" and stack:
            ctm = stack.pop()
        elif tok == b"cm" and len(args) >= 6:
            ctm = mul(args[-6:], ctm)
        elif tok == b"Tf" and len(args) >= 2 and args[-2] in fontmap:
            fonts.append(fontmap[args[-2]])
        elif tok == b"Do" and args and args[-1] in xobjects:
            ref = xobjects[args[-1]]
            x = pdf.get(ref)
            if x.get("Subtype") == "Image":
                painted = True
                w = (ctm[0] ** 2 + ctm[1] ** 2) ** .5 / 72
                h = (ctm[2] ** 2 + ctm[3] ** 2) ** .5 / 72
                if w and h:
                    images.append((min(pdf.get(x["Width"]) / w, pdf.get(x["Height"]) / h), w, h))
            elif x.get("Subtype") == "Form" and depth < 8:
                m = mul(pdf.get(x.get("Matrix")) or (1, 0, 0, 1, 0, 0), ctm)
                painted |= inspect(pdf, pdf.decode(int(ref)), x.get("Resources", resources), m, fonts, images, depth + 1)
        elif tok in PAINT:
            painted = True
            if tok == b"BI":  # inline image data is not parsed further
                return True
        args = []
    return painted


def embedded(pdf, ref):
    f = pdf.get(ref)
    if f.get("Subtype") == "Type3":
        return True
    if f.get("Subtype") == "Type0":
        f = pdf.get(pdf.get(f["DescendantFonts"])[0])
    d = pdf.get(f.get("FontDescriptor")) or {}
    return any(k in d for k in ("FontFile", "FontFile2", "FontFile3"))


class Unmeasured(Exception):
    """The page uses something whose printed position this script does not work out."""


def codes(token):
    """The bytes of a PDF string token."""
    kind, raw = token
    if kind == "hex":
        raw = re.sub(rb"\s", b"", raw)
        return bytes.fromhex((raw + b"0" * (len(raw) % 2)).decode("ascii"))
    plain = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"\n": b"", b"\r": b"", b"\r\n": b""}
    return re.sub(rb"\\([0-7]{1,3}|\r\n|.)", lambda m: bytes([int(m[1], 8) & 255]) if m[1][:1].isdigit() and m[1][0] < 56
                  else plain.get(m[1], m[1]), raw, flags=re.S)


def meanings(pdf, f):
    """{code: the character it stands for}, as far as the font says. Some programs number the letters of a font 1, 2, 3, so 32 can be a letter."""
    found, encoding, n = {} if f.get("Subtype") == "Type0" else {c: chr(c) for c in range(32, 127)}, pdf.get(f.get("Encoding")), 0
    for v in pdf.get(encoding.get("Differences")) or [] if isinstance(encoding, dict) else []:
        if isinstance(v, str):
            found[n] = " " if v in ("space", "nbspace", "uni0020", "uni00A0") else v if len(v) == 1 else ""  # other names are not looked up
            n += 1
        else:
            n = pdf.get(v)
    tounicode = f.get("ToUnicode")
    cmap = pdf.decode(int(tounicode)) if isinstance(tounicode, Ref) else b""

    def text(number):
        return " " if number == 0xA0 else chr(number) if number < 0x10000 else ""

    for block in re.findall(rb"beginbfchar(.*?)endbfchar", cmap, re.S):
        found.update((int(c, 16), text(int(u, 16))) for c, u in re.findall(rb"<(\w+)>\s*<(\w+)>", block))
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", cmap, re.S):
        for lo, hi, to in re.findall(rb"<(\w+)>\s*<(\w+)>\s*(<\w+>|\[[^\]]*\])", block):
            lo, to = int(lo, 16), [int(u, 16) for u in re.findall(rb"<(\w+)>", to)] if to[:1] == b"[" else int(to[1:-1], 16)
            for k in range(min(int(hi, 16) - lo, 65535) + 1):
                found[lo + k] = text(to + k) if type(to) is int else text(to[k]) if k < len(to) else ""
    return found


class Outlines:
    """The box around each drawn letter of a TrueType font, in text space units. A slanted letter can reach outside its width."""

    def __init__(self, data):
        self.d, self.tables = data, {}
        for i in range(self.u16(4)):
            at = 12 + 16 * i
            self.tables[data[at:at + 4]] = self.u32(at + 8)
        self.scale = 1 / self.u16(self.tables[b"head"] + 18)
        self.long, self.count = self.u16(self.tables[b"head"] + 50), self.u16(self.tables[b"maxp"] + 4)
        self.glyf, self.loca, self.maps = self.tables[b"glyf"], self.tables[b"loca"], {}
        if start := self.tables.get(b"cmap"):
            for i in range(self.u16(start + 2)):
                at = start + 4 + 8 * i
                self.maps[self.u16(at), self.u16(at + 2)] = start + self.u32(at + 4)

    def u16(self, at):
        return int.from_bytes(self.d[at:at + 2], "big")

    def u32(self, at):
        return int.from_bytes(self.d[at:at + 4], "big")

    def glyph(self, table, code):
        """The number of the letter that a character map gives for a code; 0 if it has none."""
        kind = self.u16(table)
        if kind == 0:
            return self.d[table + 6 + code] if code < 256 else 0
        if kind == 6:
            first, count = self.u16(table + 6), self.u16(table + 8)
            return self.u16(table + 10 + 2 * (code - first)) if first <= code < first + count else 0
        if kind != 4:
            return 0
        n = self.u16(table + 6)  # twice the number of segments
        for i in range(0, n, 2):
            if code <= self.u16(table + 14 + i):
                first, delta, offset = (self.u16(table + 16 + i + k * n) for k in (1, 2, 3))
                if code < first:
                    return 0
                if not offset:
                    return (code + delta) % 65536
                found = self.u16(table + 16 + i + 3 * n + offset + 2 * (code - first))
                return (found + delta) % 65536 if found else 0
        return 0

    def simple(self, code, encoding, names):
        """The number of the letter for a one-byte code, or None if that is not certain. names: codes that stand for another letter."""
        if code in names:
            name = names[code]
            letter = ord(name) if len(name) == 1 else int(name[3:], 16) if re.fullmatch("uni[0-9A-F]{4}", name) else 0
            return self.glyph(self.maps[3, 1], letter) or None if letter and (3, 1) in self.maps else None
        codec = {"WinAnsiEncoding": "cp1252", "MacRomanEncoding": "mac_roman"}.get(encoding)
        if codec and (3, 1) in self.maps:
            return self.glyph(self.maps[3, 1], ord(bytes([code]).decode(codec, "replace"))) or None
        if (3, 0) in self.maps:
            return self.glyph(self.maps[3, 0], 0xF000 + code) or self.glyph(self.maps[3, 0], code) or None
        return self.glyph(self.maps[1, 0], code) or None if (1, 0) in self.maps else None

    def box(self, glyph):
        """(x0, y0, x1, y1), or () for a letter without ink."""
        if not 0 <= glyph < self.count:
            return None
        at, after = (self.u32(self.loca + 4 * g) if self.long else 2 * self.u16(self.loca + 2 * g) for g in (glyph, glyph + 1))
        if at == after:
            return ()
        if at > after or self.glyf + at + 10 > len(self.d):  # a damaged font
            return None
        return tuple(int.from_bytes(self.d[self.glyf + at + k:self.glyf + at + k + 2], "big", signed=True) * self.scale for k in (2, 4, 6, 8))


LEVEL = frozenset("0123456789ABCDEFGHIKLMNOPRSTUVWXYZabcdehiklmnorstuvwxz.:!?'\"*+-=%&#")  # characters that stay on the line, in usual fonts


class Font:
    """Advance widths, height and characters of one font, in text space units, and the box of each letter where the font tells."""

    def __init__(self, pdf, ref):
        f = pdf.get(ref)
        self.two = f.get("Subtype") == "Type0"
        scale = (pdf.get(f.get("FontMatrix")) or [.001])[0]
        self.widths, self.meant, self.boxes, self.outlines, self.guessed = {}, meanings(pdf, f), {}, None, set()
        self.encoding, self.names, n = pdf.get(f.get("Encoding")), {}, 0
        if isinstance(self.encoding, dict):
            for v in pdf.get(self.encoding.get("Differences")) or []:
                if isinstance(v, str):
                    self.names[n] = v
                    n += 1
                else:
                    n = pdf.get(v)
            self.encoding = pdf.get(self.encoding.get("BaseEncoding"))
        if self.two:
            if pdf.get(f.get("Encoding")) != "Identity-H":
                raise Unmeasured("a font with an unusual encoding")
            f = pdf.get(pdf.get(f["DescendantFonts"])[0])
            self.default, w, i = pdf.get(f.get("DW", 1000)) * scale, pdf.get(f.get("W")) or [], 0
            while i < len(w):
                first, second = pdf.get(w[i]), pdf.get(w[i + 1])
                if isinstance(second, list):
                    self.widths.update({first + n: pdf.get(v) * scale for n, v in enumerate(second)})
                else:
                    self.widths.update(dict.fromkeys(range(max(first, 0), min(second, 65535) + 1), pdf.get(w[i + 2]) * scale))
                i += 2 if isinstance(second, list) else 3
        else:
            if not isinstance(pdf.get(f.get("Widths")), list):
                raise Unmeasured("a font without widths")
            self.widths = {pdf.get(f.get("FirstChar", 0)) + n: pdf.get(v) * scale for n, v in enumerate(pdf.get(f["Widths"]))}
        d = pdf.get(f.get("FontDescriptor")) or {}
        if not self.two:
            self.default = pdf.get(d.get("MissingWidth", 0)) * scale
        self.low = min(0, pdf.get(d.get("Descent", 0))) * .001
        high, ascent = pdf.get(d.get("CapHeight", 0)), pdf.get(d.get("Ascent", 0))
        # Some programs write a cap height that is far too small, or the height of a whole line. 760 is for tall small letters such as l.
        self.high = max(high if high < ascent else min(high, 800), 760) * .001
        if f.get("Subtype") == "Type3":  # these fonts have their own scale, and the descriptor may not follow it
            y = [pdf.get(v) * pdf.get(pdf.get(f["FontMatrix"])[3]) for v in pdf.get(f["FontBBox"])[1::2]]
            self.low, self.high = min(y), max(y)
            if self.low == self.high:
                raise Unmeasured("a font without a height")
        # Without outlines a letter is as wide as its step, and a slanted one may take some room on both sides.
        slanted = pdf.get(d.get("ItalicAngle", 0)) or re.search("italic|oblique", str(pdf.get(f.get("BaseFont"))), re.I)
        self.lean = .15 if slanted else 0
        self.numbers = f.get("CIDToGIDMap") if self.two else None
        if isinstance(d.get("FontFile2"), Ref):
            try:
                self.numbers = pdf.decode(int(self.numbers)) if isinstance(self.numbers, Ref) and int(self.numbers) in pdf.streams else None
                self.outlines = Outlines(pdf.decode(int(d["FontFile2"])))
            except (PdfError, KeyError, ArithmeticError, zlib.error):
                pass  # a damaged font
            # Where a letter is not found in the font, assume a tall one.
            self.high = max(self.high, pdf.get(d.get("Ascent", 0)) * .001)

    def box(self, code):
        """The ink of one letter as (x0, y0, x1, y1), or () if it has none."""
        if code not in self.boxes:
            if not self.outlines:
                glyph = None
            elif self.two:
                glyph = code if self.numbers is None else int.from_bytes(self.numbers[2 * code:2 * code + 2], "big")
            else:
                glyph = self.outlines.simple(code, self.encoding, self.names)
            found = self.outlines.box(glyph) if glyph is not None else None
            if found is None:
                letter = self.meant.get(code)
                low = max(self.low, -.03) if letter and letter in LEVEL else self.low
                found = () if letter == " " else (0, low, self.widths.get(code, self.default), self.high)
                self.guessed.add(code)
            self.boxes[code] = found
        return self.boxes[code]

    def split(self, raw):
        return [raw[i] * 256 + raw[i + 1] for i in range(0, len(raw) - 1, 2)] if self.two else raw


def at(m, x, y):
    return x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]


def bezier(p, t):
    """The point of a Bezier curve at t, and its direction there."""
    s = 1 - t
    return (tuple(s ** 3 * a + 3 * t * s * s * b + 3 * t * t * s * c + t ** 3 * d for a, b, c, d in zip(*p)),
            tuple(s * s * (b - a) + 2 * t * s * (c - b) + t * t * (d - c) for a, b, c, d in zip(*p)))


def turns(p0, p1, p2, p3):
    """Where a Bezier curve turns back to the left, right, top or bottom. It lies between its ends and these points."""
    out = []
    for i in (0, 1):
        low, high = min(p0[i], p3[i]), max(p0[i], p3[i])
        if low <= p1[i] <= high and low <= p2[i] <= high:
            continue  # it does not turn outside its ends
        a, b, c = p3[i] - 3 * p2[i] + 3 * p1[i] - p0[i], 2 * (p2[i] - 2 * p1[i] + p0[i]), p1[i] - p0[i]
        root = max(b * b - 4 * a * c, 0) ** .5
        for t in ([(-b + root) / (2 * a), (-b - root) / (2 * a)] if abs(a) > 1e-9 else [-c / b] if b else []):
            if 0 < t < 1:
                out.append(t)
    return out


def pointed(sub, closed, half, limit, square):
    """Points that bound the straight parts of a line drawn with half its width given: the two sides of each segment,
    the tips of the pointed joins, and the square ends."""
    def unit(a, b):
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        return ((b[0] - a[0]) / d, (b[1] - a[1]) / d) if d else None

    runs = [r for seg in sub if (r := [p for i, p in enumerate(seg) if not i or p != seg[i - 1]])[1:]]
    if closed and runs and runs[-1][-1] != runs[0][0]:
        runs.append([runs[-1][-1], runs[0][0]])
    out = []
    for i, run in enumerate(runs):
        ends = [(run[0], unit(*run[:2]), 0), (run[-1], unit(*run[-2:]), 0)]
        if square and not closed:
            ends += [(run[0], unit(*run[:2]), -half)] * (i == 0) + [(run[-1], unit(*run[-2:]), half)] * (i == len(runs) - 1)
        for (x, y), (ux, uy), on in ends:
            out += [(x + ux * on - uy * half, y + uy * on + ux * half), (x + ux * on + uy * half, y + uy * on - ux * half)]
        after = runs[(i + 1) % len(runs)] if closed or i + 1 < len(runs) else None
        if after:
            u, v = unit(*run[-2:]), unit(*after[:2])
            tip = (u[0] - v[0], u[1] - v[1])  # as long as twice the cosine of half the angle between the lines
            half_sine = max(1 - (tip[0] ** 2 + tip[1] ** 2) / 4, 0) ** .5
            if half_sine * limit >= 1 and (length := math.hypot(*tip)):
                out.append((run[-1][0] + tip[0] / length * half / half_sine, run[-1][1] + tip[1] / length * half / half_sine))
    return out


def white(pdf, op, args, space):
    """True if a color leaves no ink on the paper: plain white, or a spot color at 0%."""
    if op in (b"sc", b"scn", b"SC", b"SCN"):
        s = pdf.get(space)
        kind = pdf.get(s[0]) if isinstance(s, list) and s else s
        if kind in ("Separation", "DeviceN"):
            return bool(args) and all(a == 0 for a in args)
        if kind == "ICCBased" and pdf.get(pdf.get(s[1]).get("N")) not in (1, 3, 4) or kind not in (
                "ICCBased", "CalGray", "CalRGB", "DeviceGray", "DeviceRGB", "DeviceCMYK"):
            return False
    return bool(args) and all(not isinstance(a, str) and (a <= .005 if len(args) == 4 else a >= .995) for a in args)  # some programs write .99999


def printed(pdf, content, resources, ctm, clip, state=None, depth=0):
    """Yield (kind, box) for everything painted on a page: "text" or "art", and x0, y0, x1, y1 cut to the clipping area.
    The kind is "cut" if the clipping area is not an upright rectangle, because then only part of the box may be visible. "guess" is text
    measured by usual letters, "white" is white text, which shows only on top of art, and "room" is text with
    the room that slanted letters, and the pointed corners of outlined ones, may take. "white guess" is both."""
    res = pdf.get(resources) or {}
    table = {k: pdf.get(res.get(k)) or {} for k in ("XObject", "Font", "ExtGState", "ColorSpace")}
    # Graphics state: line width, join, cap and miter limit; white fill, white stroke, opacity of fills and strokes, color spaces, font, size; the text
    # settings Tc Tw Tz TL Ts Tr; matrix and clip box. A form starts with the state of the page that draws it.
    g = {"w": 1, "j": 0, "J": 0, "M": 10, "f": False, "s": False, "ca": 1, "CA": 1, "cs": "DeviceGray", "CS": "DeviceGray", "font": None, "size": 0,
         "Tc": 0, "Tw": 0, "Tz": 100, "TL": 0, "Ts": 0, "Tr": 0, "shaped": False, "seen": {}, **(state or {}), "m": ctm, "clip": clip}
    # The path is a list of [segments, closed]; a segment is the 2 points of a line or the 4 of a curve, before the matrix.
    stack, args, path, now, clipping = [], [], [], (0, 0), False
    tm = line = (1, 0, 0, 1, 0, 0)
    cut = []

    def box(points):
        xs, ys = zip(*points)
        c = g["clip"]
        b = max(min(xs), c[0]), max(min(ys), c[1]), min(max(xs), c[2]), min(max(ys), c[3])
        # A flat box counts when the line itself is flat, not when a shape only touches the clip box from outside.
        return b if all(b[i] < b[i + 2] or b[i] == b[i + 2] and max(v) == min(v) for i, v in ((0, xs), (1, ys))) else None

    def found(kind, points):
        if b := box(points):
            kind = "cut" if g["shaped"] and not kind.startswith("white") else kind
            a = g["seen"].get(kind, b)
            g["seen"][kind] = min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
            yield kind, b

    def inside():
        """The corners around the path if it lies, with room for its line, within what was already found: measuring it closely changes nothing."""
        seen, points = g["seen"].get("cut" if g["shaped"] else "art"), [p for sub, _ in path for seg in sub for p in seg]
        if not seen or not points:
            return []
        xs, ys = zip(*points)
        pad = abs(g["w"]) * max(abs(g["M"]), 2)
        wide, tight = ([at(g["m"], x, y) for x in (min(xs) - p, max(xs) + p) for y in (min(ys) - p, max(ys) + p)] for p in (pad, 0))
        return tight if all(seen[0] <= x <= seen[2] and seen[1] <= y <= seen[3] for x, y in wide) else []

    def upright():
        """True if the path is one rectangle with level sides on the page."""
        subs = [sub for sub, _ in path if sub]
        if len(subs) != 1 or any(len(seg) != 2 for seg in subs[0]):
            return False
        p = [at(g["m"], *seg[0]) for seg in subs[0]] + [at(g["m"], *subs[0][-1][1])]
        level = all(abs(a[0] - b[0]) < .01 or abs(a[1] - b[1]) < .01 for a, b in zip(p, p[1:] + p[:1]))
        ends = [(min(v), max(v)) for v in zip(*p)]
        return level and all(min(abs(v - e) for e in ends[i]) < .01 for q in p for i, v in enumerate(q))

    def hidden(kind):
        """True if a fill or a stroke leaves nothing to see: white, or fully transparent."""
        return g[kind] or not g["ca" if kind == "f" else "CA"]

    def grow(points, reach=1):
        """The same points, each widened by half the line width on every side, or by more for the tips of pointed corners."""
        m, pen = g["m"], g["w"] / 2 * reach
        dx, dy = pen * math.hypot(m[0], m[2]), pen * math.hypot(m[1], m[3])
        return [(x + i * dx, y + i * dy) for x, y in points for i in (-1, 1)]

    def outline():
        for sub, _ in path:
            for seg in sub:
                yield at(g["m"], *seg[0])
                yield at(g["m"], *seg[-1])
                if len(seg) == 4:
                    p = [at(g["m"], *c) for c in seg]
                    yield from (bezier(p, t)[0] for t in turns(*p))

    def stroked():
        for sub, closed in path:
            yield from (at(g["m"], *t) for t in pointed(sub, closed, g["w"] / 2, g["M"] if g["j"] == 0 else 0, g["J"] == 2))
            for i, seg in enumerate(sub):
                if len(seg) == 4:
                    # Both sides of the line, where it turns and at steps between, closer near the ends: a thick line can reach out where its middle does not turn.
                    for t in turns(*(at(g["m"], *p) for p in seg)) + STEPS:
                        (x, y), (dx, dy) = bezier(seg, t)
                        if d := math.hypot(dx, dy):
                            yield from (at(g["m"], x - dy / d * pen, y + dx / d * pen) for pen in (-g["w"] / 2, g["w"] / 2))
                if g["J"] == 2 and len(sub) == 1 and len(set(seg)) == 1:  # a dot: a square end without a line
                    yield from grow([at(g["m"], *seg[0])])
                if g["j"] == 1 or g["J"] == 1:  # round joins, and round ends of an open line
                    ends = [p for p, end in ((seg[0], i == 0), (seg[-1], i == len(sub) - 1)) if (g["J"] if end and not closed else g["j"]) == 1]
                    yield from grow([at(g["m"], *p) for p in ends])

    for tok in pdf.read(content):
        if not isinstance(tok, bytes):
            args.append(tok)
            continue
        if tok == b"q":
            stack.append(dict(g))
        elif tok == b"Q" and stack:
            g = stack.pop()
        elif tok == b"cm":
            g["m"] = mul(args[-6:], g["m"])
        elif tok in (b"w", b"j", b"J", b"M"):
            g[tok.decode()] = args[-1]
        elif tok == b"gs":
            for key, v in (pdf.get(table["ExtGState"].get(args[-1])) or {}).items():
                if key in ("LW", "LC", "LJ", "ML"):
                    g[{"LW": "w", "LC": "J", "LJ": "j", "ML": "M"}[key]] = pdf.get(v)
                elif key in ("ca", "CA"):
                    g[key] = pdf.get(v)
                elif key == "Font":
                    g["font"], g["size"] = pdf.get(v)[0], pdf.get(pdf.get(v)[1])
        elif tok in (b"cs", b"CS"):
            g[tok.decode()] = table["ColorSpace"].get(args[-1], args[-1])
            g["f" if tok == b"cs" else "s"] = False
        elif tok in (b"g", b"rg", b"k", b"sc", b"scn"):
            g["f"] = white(pdf, tok, args, g["cs"])
            g["cs"] = g["cs"] if tok in (b"sc", b"scn") else "DeviceGray"  # only its kind matters
        elif tok in (b"G", b"RG", b"K", b"SC", b"SCN"):
            g["s"] = white(pdf, tok, args, g["CS"])
            g["CS"] = g["CS"] if tok in (b"SC", b"SCN") else "DeviceGray"
        elif tok == b"m":
            now = tuple(args[-2:])
            path.append([[], False])
        elif tok in (b"l", b"c", b"v", b"y"):
            p = [tuple(args[i:i + 2]) for i in range(0, len(args) - 1, 2)]
            if path[-1][1]:  # drawing goes on from the start of a closed shape
                path.append([[], False])
            path[-1][0].append([now, p[-1]] if tok == b"l" else [now, *p] if tok == b"c" else [now, now, *p] if tok == b"v" else [now, *p, p[-1]])
            now = p[-1]
        elif tok == b"h" and path and path[-1][0]:
            path[-1][1], now = True, path[-1][0][0][0]
        elif tok == b"re":
            x, y, w, h = args[-4:]
            c = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
            path.append([[c[i:i + 2] for i in range(4)], True])
            now = c[0]
        elif tok in (b"W", b"W*"):
            clipping = True
        elif tok in (b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"):
            stroke, fill = tok in b"S s B B* b b*".split() and not hidden("s"), tok in b"f F f* B B* b b*".split() and not hidden("f")
            known = inside() if not clipping and (stroke or fill) else []
            points = [] if known or not clipping and not stroke and not fill else list(outline())
            if known:
                yield from found("art", known)
            elif points and (stroke or fill):
                if stroke:
                    path[-1][1] |= tok in (b"s", b"b", b"b*")  # these close the last shape first
                yield from found("art", points + (list(stroked()) if stroke else []))
            if clipping and points:  # renderers ignore a cut without a path
                g["shaped"] = g["shaped"] or not upright()
                g["clip"] = box(points) or (0, 0, -1, -1)
            path, clipping = [], False
        elif tok == b"sh" and g["ca"]:
            yield from found("art", [g["clip"][:2], g["clip"][2:]])
        elif tok == b"BI":
            raise Unmeasured("an inline image")
        elif tok == b"Do" and args[-1] in table["XObject"]:
            ref = table["XObject"][args[-1]]
            x = pdf.get(ref)
            if x.get("Subtype") == "Image" and g["ca"] and not (g["f"] and pdf.get(x.get("ImageMask")) == b"true"):
                yield from found("art", [at(g["m"], *c) for c in ((0, 0), (1, 0), (0, 1), (1, 1))])
            elif x.get("Subtype") == "Form":
                if depth >= 8:
                    raise Unmeasured("deeply nested forms")
                m = mul(pdf.get(x.get("Matrix")) or (1, 0, 0, 1, 0, 0), g["m"])
                x0, y0, x1, y1 = [pdf.get(v) for v in pdf.get(x["BBox"])]
                inner = box([at(m, *c) for c in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))])
                group = {**g, "ca": 1, "CA": 1} if "Group" in x else g  # a group is made on its own first, then drawn with the opacity of the page
                if inner and (group is g or g["ca"]):
                    yield from printed(pdf, pdf.decode(int(ref)), x.get("Resources", resources), m, inner, {**group, "shaped": g["shaped"] or not (m[1] == m[2] == 0 or m[0] == m[3] == 0)}, depth + 1)
        elif tok == b"BT":
            tm = line = (1, 0, 0, 1, 0, 0)
            cut = []
        elif tok == b"ET" and cut:  # letters used as a clip
            g["clip"], g["shaped"], cut = box(cut) or (0, 0, -1, -1), True, []
        elif tok == b"Tf":
            g["font"], g["size"] = table["Font"].get(args[-2]), args[-1]
        elif tok in (b"Tc", b"Tw", b"Tz", b"TL", b"Ts", b"Tr"):
            g[tok.decode()] = args[-1]
        elif tok == b"Tm":
            tm = line = tuple(args[-6:])
        elif tok in (b"Td", b"TD"):
            tm = line = mul((1, 0, 0, 1, *args[-2:]), line)
            g["TL"] = -args[-1] if tok == b"TD" else g["TL"]
        elif tok in (b"T*", b"'", b'"'):
            tm = line = mul((1, 0, 0, 1, 0, -g["TL"]), line)
            if tok == b'"':
                g["Tw"], g["Tc"] = args[-3:-1]
        if tok in (b"Tj", b"TJ", b"'", b'"'):
            font, size, wide = pdf.font(g["font"]), g["size"], g["Tz"] / 100
            for part in args[-1] if tok == b"TJ" else args[-1:]:
                if not isinstance(part, tuple):
                    tm = mul((1, 0, 0, 1, -part / 1000 * size * wide, 0), tm)
                    continue
                x, ink, room = 0, [], []
                for c in font.split(codes(part)):
                    if b := font.box(c):
                        ink += [(x + b[0] * size * wide, b[1] * size + g["Ts"]), (x + b[2] * size * wide, b[3] * size + g["Ts"])]
                        room.append(font.lean * size * wide if c in font.guessed else 0)
                    x += (font.widths.get(c, font.default) * size + g["Tc"] + (g["Tw"] if c == 32 and not font.two else 0)) * wide
                fill, stroke = g["Tr"] in (0, 2, 4, 6) and not hidden("f"), g["Tr"] in (1, 2, 5, 6) and not hidden("s")
                m, guessed = mul(tm, g["m"]), not font.guessed.isdisjoint(font.split(codes(part)))
                tips = min(g["M"], 6) if stroke and g["j"] == 0 else 1  # sharper corners than this are rare in letters
                for kind in (("text", "room") if any(room) or tips > 1 else ("text",)) if ink and size else ():
                    if kind == "room":
                        ink = [(p[0] + (room[i // 2] if i % 2 else -room[i // 2]), p[1]) for i, p in enumerate(ink)]
                    (x0, y0), (x1, y1) = map(min, zip(*ink)), map(max, zip(*ink))
                    if m[0] and m[1]:  # on a slant, the corners of the whole line reach further than its letters
                        points = [at(m, x, y) for a, b in zip(ink[::2], ink[1::2]) for x in (a[0], b[0]) for y in (a[1], b[1])]
                    else:
                        points = [at(m, *c) for c in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
                    if fill or stroke:
                        kind = "guess" if kind == "text" and guessed else kind
                        yield from found(kind, grow(points, tips if kind == "room" else 1) if stroke else points)
                    elif kind == "text" and g["Tr"] in (0, 2, 4, 6) and g["ca"]:
                        yield from found("white guess" if guessed else "white", points)
                    if g["Tr"] >= 4:
                        cut += points
                tm = mul((1, 0, 0, 1, x, 0), tm)
        args = []


def gutter(pages):
    return next((inches for limit, inches in GUTTER if pages <= limit), GUTTER[-1][1])


def too_close(boxes, page, limits, right_hand):
    """[(space, side, limit)] for each side of the page where these boxes come closer than the limits, in inches."""
    if not boxes:
        return []
    x0, y0, x1, y1 = page
    left, bottom = min(b[0] for b in boxes) - x0, min(b[1] for b in boxes) - y0
    right, top = x1 - max(b[2] for b in boxes), y1 - max(b[3] for b in boxes)
    spaces = (left, right, top, bottom) if right_hand else (right, left, top, bottom)  # a right-hand page is bound on its left
    return [(space / 72, side, limit) for space, side, limit in zip(spaces, ("inside", "outside", "top", "bottom"), limits) if space / 72 < limit - 1e-6]


def near_edges(pdf, page, content, number, pages, bleed):
    """Return ([(space, side, limit, estimated)], gaps): each side where print comes closer than KDP allows, in inches from the edge of the page,
    and why a person has to look at the page, if the script cannot tell."""
    try:
        media, crop = ([float(pdf.get(v)) for v in pdf.get(page[k])] if pdf.get(page.get(k)) not in (None, b"null") else None for k in ("MediaBox", "CropBox"))
    except (PdfError, ValueError, TypeError):
        return [], ["a page with a damaged page box"]
    for special, name in ((pdf.get(page.get("Rotate")) not in (None, b"null", 0, 360, -360), "a rotated page"),
                          (crop and any(abs(a - b) > .1 for a, b in zip(media, crop)), "a page with a crop box"),
                          (pdf.get(page.get("UserUnit")) not in (None, b"null", 1), "a page with its own unit of length")):
        if special:  # a distance would be wrong
            return [], [name]
    gaps, found = [], {"text": [], "guess": [], "art": [], "cut": [], "room": []}
    try:
        for kind, b in printed(pdf, content, page.get("Resources"), (1, 0, 0, 1, 0, 0), tuple(media)):
            if not kind.startswith("white"):
                found[kind].append(b)
            elif bleed:  # without bleed, the art under it is held to the margins too
                for a in found["art"] + found["cut"]:  # what is under it so far
                    if (x0 := max(a[0], b[0])) < (x1 := min(a[2], b[2])) and (y0 := max(a[1], b[1])) < (y1 := min(a[3], b[3])):
                        found["guess" if kind == "white guess" else "text"].append((x0, y0, x1, y1))
        notes = [pdf.get(a) for a in pdf.get(page.get("Annots")) or []]
        if any(isinstance(a, dict) and "AP" in a and pdf.get(a.get("Subtype")) not in ("Link", "Popup") for a in notes):
            gaps.append("comments or form fields")
    except Unmeasured as e:
        gaps.append(str(e))
    except (PdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError, RecursionError, zlib.error):
        gaps.append("drawing commands it could not follow")
    limits = (gutter(pages), *[OUTSIDE_BLEED if bleed else OUTSIDE] * 3)
    if too_close(found["cut"], media, limits, number % 2):
        gaps.append("print cut to a shape near an edge")
    if bleed and too_close(found["art"], media, limits, number % 2):
        gaps.append("art near an edge, which may have letters or numbers drawn in it")
    sure = found["text"] + ([] if bleed else found["art"])
    near, known = (too_close(boxes, media, limits, number % 2) for boxes in (sure + found["guess"], sure))
    near = [(*n, n not in known) for n in near]  # the nearest print on this side was measured by usual letters
    if {side for _, side, _ in too_close(found["room"], media, limits, number % 2)} - {n[1] for n in near}:
        gaps.append("slanted or outlined letters that may reach over a margin")
    return near, gaps


def listed(pages):
    """1, 2, 3, 5 as '1-3, 5'."""
    runs = []
    for p in pages:
        if runs and runs[-1][1] == p - 1:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    return ", ".join(f"{a}-{b}" if b > a else str(a) for a, b in runs)


def check(data, trim=(8.5, 11.0), min_dpi=300, bleed=False):
    pdf = Pdf(data)
    pages = pdf.pages()
    n = len(pages)
    out = []

    def add(level, rule, message, where=(), **more):
        out.append({"level": level, "rule": rule, "message": message, "pages": list(where), **more})

    if not PAGES[0] <= n <= PAGES[1]:
        add("fail", "page-count", f"{n} pages; a paperback needs {PAGES[0]} to {PAGES[1]}")
    if n % 2:
        add("warn", "page-count", f"{n} pages is odd; the printer will add a blank page")
    wrong, blank, bad_fonts, low, close, barely, unmeasured = [], [], set(), {}, {}, {}, {}
    for i, p in enumerate(pages, 1):
        x0, y0, x1, y1 = [float(pdf.get(v)) for v in pdf.get(p["MediaBox"])]
        if abs((x1 - x0) / 72 - trim[0]) > .01 or abs((y1 - y0) / 72 - trim[1]) > .01:
            wrong.append(i)
        parts = pdf.get(p.get("Contents")) if isinstance(pdf.get(p.get("Contents")), list) else [p.get("Contents")]
        content = b"\n".join(pdf.decode(int(r)) for r in parts if isinstance(r, Ref))
        fonts, images = [], []
        pdf.words.clear()
        if not inspect(pdf, content, p.get("Resources"), (1, 0, 0, 1, 0, 0), fonts, images):
            blank.append(i)
        for f in fonts:
            if not embedded(pdf, f):
                bad_fonts.add(str(pdf.get(f).get("BaseFont")))
        poor = [m for m in images if m[0] < min_dpi - .5]
        if poor:
            low[i] = poor
        near, gaps = near_edges(pdf, p, content, i, n, bleed)
        if near:
            (close if any(space < limit - CLOSE for space, _, limit, _ in near) else barely)[i] = near
        if gaps:
            unmeasured[i] = gaps
    if wrong:
        add("fail", "trim-size", f"{len(wrong)} page(s) are not {trim[0]} x {trim[1]} in", wrong)
    if bad_fonts:
        add("fail", "fonts", "fonts not embedded: " + ", ".join(sorted(bad_fonts)))
    if low:
        every = [m for v in low.values() for m in v]
        dpi, w, h = min(every)
        big = max(every, key=lambda m: m[1] * m[2])
        add("warn", "resolution", f"{len(every)} image(s) below {min_dpi} DPI on {len(low)} page(s); lowest {dpi:.0f} DPI at "
            f"{w:.1f} x {h:.1f} in, largest {big[1]:.1f} x {big[2]:.1f} in at {big[0]:.0f} DPI", low)
    # Every page with every side that is too close, for whoever repairs the file.
    sides = lambda pages: [{"page": i, "side": side, "distance": round(space, 3), "needed": limit, "estimated": guess} for i, v in pages.items() for space, side, limit, guess in v]  # noqa: E731
    if close:
        space, side, page = min((s, side, i) for i, v in close.items() for s, side, _, _ in v)
        add("warn", "margins", f"{'text' if bleed else 'print'} is too close to an edge on {len(close)} page(s); a {n}-page book needs {gutter(n)} in inside and "
            f"{OUTSIDE_BLEED if bleed else OUTSIDE} in on the other sides; closest {space:.2f} in from the {side} edge on page {page}", close, sides=sides(close))
    if barely:
        add("note", "margins", f"{len(barely)} page(s) are less than {CLOSE} in under a margin, about as much as the script can be wrong; check them by eye", barely, sides=sides(barely))
    if unmeasured:
        for gap in sorted({g for v in unmeasured.values() for g in v}):
            where = [i for i, v in unmeasured.items() if gap in v]
            add("note", "margins", f"check the margins of {len(where)} page(s) by eye; the script cannot fully measure {gap}", where)
    runs, run = [], []
    for i in range(1, n + 2):
        if i in blank:
            run.append(i)
        elif run:
            runs.append(run)
            run = []
    for r in runs:
        limit = BLANK_END if r[-1] == n else BLANK_INSIDE
        if len(r) > limit:
            add("fail", "blank-pages", f"{len(r)} blank pages in a row; the limit here is {limit}", r)
    if n < SPINE_TEXT_MIN:
        add("note", "spine", f"{n} pages: leave the spine empty (spine text needs {SPINE_TEXT_MIN} or more)")
    return {"pages": n, "blank_pages": len(blank), "findings": out, "passed": not any(f["level"] == "fail" for f in out)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("--trim", default="8.5x11")
    ap.add_argument("--min-dpi", type=int, default=300)
    ap.add_argument("--bleed", action="store_true", help="art runs off the page; --trim is then the page size with bleed, only text is held to the margins, and art near an edge is mentioned")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        trim = tuple(float(v) for v in a.trim.lower().split("x"))
        if len(trim) != 2:
            raise ValueError("trim must look like 8.5x11")
        with open(a.pdf, "rb") as f:
            r = check(f.read(), trim, a.min_dpi, a.bleed)
    except (OSError, PdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, zlib.error, RecursionError) as e:
        print(f"Could not check the file: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(r, indent=2))
    else:
        print(f"{r['pages']} pages, {r['blank_pages']} blank. {'No failures.' if r['passed'] else 'FAILED.'}")
        for f in r["findings"]:
            print(f"  {f['level'].upper():5} {f['rule']}: {f['message']}" + (f" (pages {listed(f['pages'])})" if f["pages"] else ""))
            for d in f.get("sides", [])[:SHOWN]:
                print(f"          page {d['page']}, {d['side']}: {d['distance']:.3f} in, needs {d['needed']}" + (" (estimated from the usual height and width of letters)" if d["estimated"] else ""))
            if len(f.get("sides", [])) > SHOWN:
                print(f"          ... and {len(f['sides']) - SHOWN} more; --json lists them all")
    return 0 if r["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
