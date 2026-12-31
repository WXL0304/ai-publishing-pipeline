"""Pre-upload checks for a paperback interior PDF (Python standard library only, read-only).

Usage: python check_interior.py interior.pdf [--trim 8.5x11] [--min-dpi 300] [--bleed] [--json]
Exit code: 0 no failures, 1 at least one failure, 2 the file could not be read.

Limits come from KDP help pages read on 2026-12-15 (see SKILL.md); the margin limits come from a copy saved on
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
OUTSIDE, OUTSIDE_BLEED = .25, .375  # in, from the edge of the page; a bleed page is 0.125 in larger on these sides
WS = b"\x00\t\n\x0c\r "
DELIM = b"()<>[]{}/%"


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
        if re.fullmatch(rb"[+-]?\d+", tok):
            return int(tok)
        if re.fullmatch(rb"[+-]?(\d+\.\d*|\.\d+)", tok):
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
        self.objs, self.streams, self.fonts = {}, {}, {}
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
            elif f in ("ASCII85Decode", "A85"):
                raw = base64.a85decode(raw.strip().removesuffix(b"~>"))
            else:
                raise PdfError(f"unsupported filter {f}")
        return raw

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
            inherited = {**inherited, **{k: node[k] for k in ("MediaBox", "Resources", "Rotate") if k in node}}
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
    lx, stack, args, painted = Lexer(content), [], [], False
    while True:
        tok = lx.next()
        if tok is None:
            return painted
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


def space_codes(pdf, f):
    """The codes a font draws as an empty space. Some programs number the letters of a font 1, 2, 3, so 32 can be a letter."""
    spaces, encoding, n = set() if f.get("Subtype") == "Type0" else {32}, pdf.get(f.get("Encoding")), 0
    for v in pdf.get(encoding.get("Differences")) or [] if isinstance(encoding, dict) else []:
        if isinstance(v, str):
            (spaces.add if v in ("space", "nbspace", "uni0020", "uni00A0") else spaces.discard)(n)
            n += 1
        else:
            n = pdf.get(v)
    tounicode = f.get("ToUnicode")
    cmap = pdf.decode(int(tounicode)) if isinstance(tounicode, Ref) else b""
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", cmap, re.S):
        for c, u in re.findall(rb"<(\w+)>\s*<(\w+)>", block):
            (spaces.add if u.lower() in (b"0020", b"00a0") else spaces.discard)(int(c, 16))
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", cmap, re.S):
        for lo, hi, to in re.findall(rb"<(\w+)>\s*<(\w+)>\s*(<\w+>|\[[^\]]*\])", block):
            lo, hi, to = int(lo, 16), int(hi, 16), [int(u, 16) for u in re.findall(rb"<(\w+)>", to)] if to[:1] == b"[" else int(to[1:-1], 16)
            spaces -= {c for c in spaces if lo <= c <= hi}
            for u in (0x20, 0xA0):
                k = u - to if type(to) is int else to.index(u) if u in to else -1
                spaces.update([lo + k] if 0 <= k <= hi - lo else [])
    return spaces


class Font:
    """Advance widths, height and space codes of one font, in text space units."""

    def __init__(self, pdf, ref):
        f = pdf.get(ref)
        self.two = f.get("Subtype") == "Type0"
        scale = (pdf.get(f.get("FontMatrix")) or [.001])[0]
        self.widths, self.spaces = {}, space_codes(pdf, f)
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
        self.high = max(pdf.get(d.get("CapHeight", 0)), 760) * .001  # tall small letters such as l; some programs also write a cap height that is far too small
        if f.get("Subtype") == "Type3":  # these fonts have their own scale, and the descriptor may not follow it
            y = [pdf.get(v) * pdf.get(pdf.get(f["FontMatrix"])[3]) for v in pdf.get(f["FontBBox"])[1::2]]
            self.low, self.high = min(y), max(y)
            if self.low == self.high:
                raise Unmeasured("a font without a height")

    def split(self, raw):
        return [raw[i] * 256 + raw[i + 1] for i in range(0, len(raw) - 1, 2)] if self.two else raw


def at(m, x, y):
    return x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]


def curve(p0, p1, p2, p3):
    """Points that bound a Bezier curve: its end and its turning points, not its control points."""
    out = [p3]
    for i in (0, 1):
        low, high = min(p0[i], p3[i]), max(p0[i], p3[i])
        if low <= p1[i] <= high and low <= p2[i] <= high:
            continue  # it does not turn outside its ends
        a, b, c = p3[i] - 3 * p2[i] + 3 * p1[i] - p0[i], 2 * (p2[i] - 2 * p1[i] + p0[i]), p1[i] - p0[i]
        root = max(b * b - 4 * a * c, 0) ** .5
        for t in ([(-b + root) / (2 * a), (-b - root) / (2 * a)] if abs(a) > 1e-9 else [-c / b] if b else []):
            if 0 < t < 1:
                out.append(tuple((1 - t) ** 3 * p0[k] + 3 * t * (1 - t) ** 2 * p1[k] + 3 * t * t * (1 - t) * p2[k] + t ** 3 * p3[k] for k in (0, 1)))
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


def printed(pdf, content, resources, ctm, clip, text_only, state=None, depth=0):
    """Yield the box (x0, y0, x1, y1) of everything painted on a page, cut to the clipping area."""
    res = pdf.get(resources) or {}
    table = {k: pdf.get(res.get(k)) or {} for k in ("XObject", "Font", "ExtGState", "ColorSpace")}
    # Graphics state: line width, join, cap and miter limit; white fill, white stroke, opacity of fills and strokes, color spaces, font, size; the text
    # settings Tc Tw Tz TL Ts Tr; matrix and clip box. A form starts with the state of the page that draws it.
    g = {"w": 1, "j": 0, "J": 0, "M": 10, "f": False, "s": False, "ca": 1, "CA": 1, "cs": "DeviceGray", "CS": "DeviceGray", "font": None, "size": 0,
         "Tc": 0, "Tw": 0, "Tz": 100, "TL": 0, "Ts": 0, "Tr": 0, **(state or {}), "m": ctm, "clip": clip}
    # The path is a list of [segments, closed]; a segment is the 2 points of a line or the 4 of a curve, before the matrix.
    lx, stack, args, path, now, clipping = Lexer(content), [], [], [], (0, 0), False
    tm = line = (1, 0, 0, 1, 0, 0)
    cut = []

    def box(points):
        xs, ys = zip(*points)
        c = g["clip"]
        b = max(min(xs), c[0]), max(min(ys), c[1]), min(max(xs), c[2]), min(max(ys), c[3])
        # A flat box counts when the line itself is flat, not when a shape only touches the clip box from outside.
        return b if all(b[i] < b[i + 2] or b[i] == b[i + 2] and max(v) == min(v) for i, v in ((0, xs), (1, ys))) else None

    def hidden(kind):
        """True if a fill or a stroke leaves nothing to see: white, or fully transparent."""
        return g[kind] or not g["ca" if kind == "f" else "CA"]

    def grow(points):
        """The same points, each widened by half the line width on every side."""
        m, pen = g["m"], g["w"] / 2
        dx, dy = pen * math.hypot(m[0], m[2]), pen * math.hypot(m[1], m[3])
        return [(x + i * dx, y + i * dy) for x, y in points for i in (-1, 1)]

    def outline():
        for sub, _ in path:
            for seg in sub:
                yield at(g["m"], *seg[0])
                yield from curve(*(at(g["m"], *p) for p in seg)) if len(seg) == 4 else [at(g["m"], *seg[1])]

    def stroked():
        for sub, closed in path:
            yield from (at(g["m"], *t) for t in pointed(sub, closed, g["w"] / 2, g["M"] if g["j"] == 0 else 0, g["J"] == 2))
            for i, seg in enumerate(sub):
                if len(seg) == 4:
                    yield from grow(curve(*(at(g["m"], *p) for p in seg)))
                if g["j"] == 1 or g["J"] == 1:  # round joins, and round ends of an open line
                    ends = [p for p, end in ((seg[0], i == 0), (seg[-1], i == len(sub) - 1)) if (g["J"] if end and not closed else g["j"]) == 1]
                    yield from grow([at(g["m"], *p) for p in ends])

    while (tok := lx.next()) is not None:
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
            points = list(outline())
            if points and not text_only and (stroke or fill):
                if stroke:
                    path[-1][1] |= tok in (b"s", b"b", b"b*")  # these close the last shape first
                yield box(points + (list(stroked()) if stroke else []))
            if clipping:
                g["clip"] = (box(points) if points else None) or (0, 0, -1, -1)
            path, clipping = [], False
        elif tok == b"sh" and not text_only and g["ca"]:
            yield box([g["clip"][:2], g["clip"][2:]])
        elif tok == b"BI":
            raise Unmeasured("an inline image")
        elif tok == b"Do" and args[-1] in table["XObject"]:
            ref = table["XObject"][args[-1]]
            x = pdf.get(ref)
            if x.get("Subtype") == "Image" and not text_only and g["ca"] and not (g["f"] and pdf.get(x.get("ImageMask")) == b"true"):
                yield box([at(g["m"], *c) for c in ((0, 0), (1, 0), (0, 1), (1, 1))])
            elif x.get("Subtype") == "Form":
                if depth >= 8:
                    raise Unmeasured("deeply nested forms")
                m = mul(pdf.get(x.get("Matrix")) or (1, 0, 0, 1, 0, 0), g["m"])
                x0, y0, x1, y1 = [pdf.get(v) for v in pdf.get(x["BBox"])]
                inner = box([at(m, *c) for c in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))])
                group = {**g, "ca": 1, "CA": 1} if "Group" in x else g  # a group is made on its own first, then drawn with the opacity of the page
                if inner and (group is g or g["ca"]):
                    yield from printed(pdf, pdf.decode(int(ref)), x.get("Resources", resources), m, inner, text_only, group, depth + 1)
        elif tok == b"BT":
            tm = line = (1, 0, 0, 1, 0, 0)
            cut = []
        elif tok == b"ET" and cut:  # letters used as a clip
            g["clip"], cut = box(cut) or (0, 0, -1, -1), []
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
                x, ink = 0, []
                for c in font.split(codes(part)):
                    w = font.widths.get(c, font.default) * size * wide
                    if c not in font.spaces:
                        ink += [x, x + w]
                    x += w + (g["Tc"] + (g["Tw"] if c == 32 and not font.two else 0)) * wide
                fill, stroke = g["Tr"] in (0, 2, 4, 6) and g["ca"], g["Tr"] in (1, 2, 5, 6) and g["CA"]
                if g["Tr"] >= 4:
                    m = mul(tm, g["m"])
                    cut += [at(m, *c) for c in ((min(ink, default=0), font.low * size + g["Ts"]), (max(ink, default=0), font.high * size + g["Ts"]))]
                if ink and size and (text_only and (fill or stroke) or fill and not hidden("f") or stroke and not hidden("s")):
                    m, low, high = mul(tm, g["m"]), font.low * size + g["Ts"], font.high * size + g["Ts"]
                    points = [at(m, *c) for c in ((min(ink), low), (max(ink), low), (min(ink), high), (max(ink), high))]
                    yield box(grow(points) if stroke else points)
                tm = mul((1, 0, 0, 1, x, 0), tm)
        args = []


def gutter(pages):
    return next((inches for limit, inches in GUTTER if pages <= limit), GUTTER[-1][1])


def near_edges(pdf, page, content, number, pages, bleed):
    """Return ([(space, side)], gap): each side where print comes closer than KDP allows, in inches from the edge of the page,
    and what stopped the measuring before the end of the page, if anything."""
    turn = pdf.get(page.get("Rotate")) or 0
    if not isinstance(turn, (int, float)) and turn != b"null" or turn != b"null" and turn % 360:
        return [], "a rotated page"
    x0, y0, x1, y1 = [float(pdf.get(v)) for v in pdf.get(page["MediaBox"])]
    boxes, gap = [], None
    try:
        for b in printed(pdf, content, page.get("Resources"), (1, 0, 0, 1, 0, 0), (x0, y0, x1, y1), bleed):
            boxes += [b] if b else []
        notes = [pdf.get(a) for a in pdf.get(page.get("Annots")) or []]
        if any(isinstance(a, dict) and "AP" in a and pdf.get(a.get("Subtype")) not in ("Link", "Popup") for a in notes):
            gap = "comments or form fields"
    except Unmeasured as e:
        gap = str(e)
    except (PdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError, RecursionError, zlib.error):
        gap = "drawing commands it could not follow"
    if not boxes:
        return [], gap
    left, bottom, right, top = min(b[0] for b in boxes) - x0, min(b[1] for b in boxes) - y0, x1 - max(b[2] for b in boxes), y1 - max(b[3] for b in boxes)
    inside, outside = (left, right) if number % 2 else (right, left)  # page 1 is a right-hand page, bound on its left
    least = OUTSIDE_BLEED if bleed else OUTSIDE
    sides = ((inside, "inside", gutter(pages)), (outside, "outside", least), (top, "top", least), (bottom, "bottom", least))
    return [(space / 72, side) for space, side, limit in sides if space / 72 < limit - .01], gap


def check(data, trim=(8.5, 11.0), min_dpi=300, bleed=False):
    pdf = Pdf(data)
    pages = pdf.pages()
    n = len(pages)
    out = []

    def add(level, rule, message, where=()):
        out.append({"level": level, "rule": rule, "message": message, "pages": list(where)[:20]})

    if not PAGES[0] <= n <= PAGES[1]:
        add("fail", "page-count", f"{n} pages; a paperback needs {PAGES[0]} to {PAGES[1]}")
    if n % 2:
        add("warn", "page-count", f"{n} pages is odd; the printer will add a blank page")
    wrong, blank, bad_fonts, low, close, unmeasured = [], [], set(), {}, {}, {}
    for i, p in enumerate(pages, 1):
        x0, y0, x1, y1 = [float(pdf.get(v)) for v in pdf.get(p["MediaBox"])]
        if abs((x1 - x0) / 72 - trim[0]) > .01 or abs((y1 - y0) / 72 - trim[1]) > .01:
            wrong.append(i)
        parts = pdf.get(p.get("Contents")) if isinstance(pdf.get(p.get("Contents")), list) else [p.get("Contents")]
        content = b"\n".join(pdf.decode(int(r)) for r in parts if isinstance(r, Ref))
        fonts, images = [], []
        if not inspect(pdf, content, p.get("Resources"), (1, 0, 0, 1, 0, 0), fonts, images):
            blank.append(i)
        for f in fonts:
            if not embedded(pdf, f):
                bad_fonts.add(str(pdf.get(f).get("BaseFont")))
        poor = [m for m in images if m[0] < min_dpi - .5]
        if poor:
            low[i] = poor
        near, gap = near_edges(pdf, p, content, i, n, bleed)
        if near:
            close[i] = near
        if gap:
            unmeasured[i] = gap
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
    if close:
        space, side, page = min((s, side, i) for i, v in close.items() for s, side in v)
        add("warn", "margins", f"{'text' if bleed else 'print'} is too close to an edge on {len(close)} page(s); a {n}-page book needs {gutter(n)} in inside and "
            f"{OUTSIDE_BLEED if bleed else OUTSIDE} in on the other sides; closest {space:.2f} in from the {side} edge on page {page}", close)
    if unmeasured:
        add("note", "margins", f"check the margins of {len(unmeasured)} page(s) by eye; the script cannot fully measure: {', '.join(sorted(set(unmeasured.values())))}", unmeasured)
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
    ap.add_argument("--bleed", action="store_true", help="art runs off the page; --trim is then the page size with bleed, and only text is held to the margins")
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
            print(f"  {f['level'].upper():5} {f['rule']}: {f['message']}" + (f" (pages {', '.join(map(str, f['pages']))})" if f["pages"] else ""))
    return 0 if r["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
