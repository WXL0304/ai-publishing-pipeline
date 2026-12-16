"""Build a printable counting-puzzle book from one JSON file (standard library only).

  python build_book.py examples/book.json out/book.pdf

Every puzzle, its checklist and its answer page are drawn from the same list of shapes, so they cannot disagree.
"""
import json
import math
import random
import sys
from pathlib import Path

W, H = 612, 792  # 8.5 x 11 in
INSIDE, OUTSIDE = 36, 27  # 0.5 in and 0.375 in
SHAPES = ("circle", "square", "triangle", "star", "diamond", "heart")
SEGMENTS = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg"}


def points(kind, x, y, r):
    if kind == "square":
        return [(x - r * .8, y - r * .8), (x + r * .8, y - r * .8), (x + r * .8, y + r * .8), (x - r * .8, y + r * .8)]
    if kind == "triangle":
        return [(x + r * math.cos(a), y + r * math.sin(a)) for a in (math.pi / 2, math.pi * 7 / 6, math.pi * 11 / 6)]
    if kind == "diamond":
        return [(x, y + r), (x + r * .7, y), (x, y - r), (x - r * .7, y)]
    if kind == "star":
        return [(x + (r if i % 2 == 0 else r * .45) * math.cos(math.pi / 2 + i * math.pi / 5),
                 y + (r if i % 2 == 0 else r * .45) * math.sin(math.pi / 2 + i * math.pi / 5)) for i in range(10)]
    raise ValueError(f"unknown shape {kind}")


def shape(kind, x, y, r):
    """PDF drawing operators for one outlined shape."""
    if kind == "circle":
        k = r * .5523
        return (f"{x + r:.1f} {y:.1f} m {x + r:.1f} {y + k:.1f} {x + k:.1f} {y + r:.1f} {x:.1f} {y + r:.1f} c "
                f"{x - k:.1f} {y + r:.1f} {x - r:.1f} {y + k:.1f} {x - r:.1f} {y:.1f} c {x - r:.1f} {y - k:.1f} {x - k:.1f} {y - r:.1f} {x:.1f} {y - r:.1f} c "
                f"{x + k:.1f} {y - r:.1f} {x + r:.1f} {y - k:.1f} {x + r:.1f} {y:.1f} c s")
    if kind == "heart":
        return (f"{x:.1f} {y - r:.1f} m {x - r * 1.6:.1f} {y + r * .3:.1f} {x - r * .6:.1f} {y + r * 1.3:.1f} {x:.1f} {y + r * .4:.1f} c "
                f"{x + r * .6:.1f} {y + r * 1.3:.1f} {x + r * 1.6:.1f} {y + r * .3:.1f} {x:.1f} {y - r:.1f} c s")
    p = points(kind, x, y, r)
    return " ".join(f"{a:.1f} {b:.1f} {'l' if i else 'm'}" for i, (a, b) in enumerate(p)) + " s"


def number(value, x, y, size):
    """Digits drawn as lines, so the file needs no font."""
    out, w = [], size * .5
    for i, d in enumerate(str(value)):
        ox = x + i * size * .75
        ends = {"a": (0, 2, 1, 2), "b": (1, 2, 1, 1), "c": (1, 1, 1, 0), "d": (0, 0, 1, 0), "e": (0, 1, 0, 0), "f": (0, 2, 0, 1), "g": (0, 1, 1, 1)}
        for s in SEGMENTS[d]:
            x1, y1, x2, y2 = ends[s]
            out.append(f"{ox + x1 * w:.1f} {y + y1 * size / 2:.1f} m {ox + x2 * w:.1f} {y + y2 * size / 2:.1f} l S")
    return " ".join(out)


def puzzle(spec, seed):
    """Place shapes on a jittered grid, so they never overlap. Returns [(kind, x, y, r)]."""
    rng = random.Random(seed)
    kinds = [k for k, n in spec["count"].items() for _ in range(n)]
    cols, rows = 6, 7
    if len(kinds) > cols * rows:
        raise ValueError(f"a page holds at most {cols * rows} shapes")
    if unknown := set(spec["count"]) - set(SHAPES):
        raise ValueError(f"unknown shape: {', '.join(sorted(unknown))}")
    cells = rng.sample(range(cols * rows), len(kinds))
    cw, ch = (W - 2 * INSIDE - 20) / cols, 520 / rows
    return [(k, INSIDE + 10 + (c % cols + .5) * cw + rng.uniform(-10, 10), 200 + (c // cols + .5) * ch + rng.uniform(-6, 6), rng.uniform(16, 24))
            for k, c in zip(kinds, cells)]


def puzzle_page(no, items, answers):
    ops = ["2 w 1 J 1 j", number(no, INSIDE + 10, 735, 22), f"{INSIDE} 190 {W - 2 * INSIDE} 535 re S"]
    ops += [shape(*i) for i in items]
    kinds = sorted({i[0] for i in items}, key=SHAPES.index)
    for n, k in enumerate(kinds):
        x = INSIDE + 40 + n * 88
        ops.append(shape(k, x, 130, 18))
        ops.append(f"{x - 22:.1f} 55 44 44 re S")
        if answers:
            ops.append(number(sum(i[0] == k for i in items), x - 12, 66, 22))
    return "\n".join(ops)


def make_pdf(pages):
    objs = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Count {len(pages)}/Kids[{' '.join(f'{3 + 2 * i} 0 R' for i in range(len(pages)))}]>>"]
    for i, ops in enumerate(pages):
        objs.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 {W} {H}]/Resources<<>>/Contents {4 + 2 * i} 0 R>>")
        objs.append(f"<</Length {len(ops)}>>\nstream\n{ops}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    return (out + f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF\n").encode("ascii")


def build(book):
    """Cover page and a blank back, then puzzles on right-hand pages, then one answer page per puzzle."""
    layouts = [puzzle(p, f"{book['seed']}-{i}") for i, p in enumerate(book["puzzles"], 1)]
    border = f"4 w {INSIDE} {OUTSIDE} {W - 2 * INSIDE} {H - 2 * OUTSIDE} re S"
    pages = [border + "\n3 w " + " ".join(shape(k, 130 + (i % 3) * 176, 520 - (i // 3) * 200, 60) for i, k in enumerate(SHAPES)), ""]
    for i, items in enumerate(layouts, 1):
        pages += [puzzle_page(i, items, False), ""]
    pages += [puzzle_page(i, items, True) for i, items in enumerate(layouts, 1)]
    if len(pages) % 2:
        pages.append("")
    return make_pdf(pages), layouts


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        pdf, layouts = build(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"Could not build the book: {e}")
    out = Path(sys.argv[2])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pdf)
    print(f"{out}: {len(layouts)} puzzles, {sum(map(len, layouts))} shapes")


if __name__ == "__main__":
    main()
