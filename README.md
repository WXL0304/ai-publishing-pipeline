# AI publishing pipeline

![Activity book production, with a puzzle page and its answer page](docs/cover.png)

**[Case study](https://wxl0304.github.io/ai-skills-hub/projects/activity-book-production/)** · **[39-second demo](https://wxl0304.github.io/ai-skills-hub/projects/#tour)**

Builds a print-ready puzzle book from one data file, then checks the PDF against Amazon KDP's print rules.

This is a small, independent demo of a private production workflow, built with Claude. It makes a book interior from simple shapes. The AI-drawn art and covers of the private workflow are not in this repository.

## Problem

A puzzle book has dozens of pages where the picture, the checklist and the answer page must agree. When each is made by hand, a late change to one breaks the others, and print errors appear only after upload.

## Quick start

Python 3.10 or later, no packages to install.

```
git clone https://github.com/WXL0304/ai-publishing-pipeline.git
cd ai-publishing-pipeline
python build_book.py examples/book.json out/book.pdf
python check_interior.py out/book.pdf
python -m unittest discover tests
```

The first two commands print:

```
out/book.pdf: 8 puzzles, 146 shapes
26 pages, 9 blank. No failures.
  NOTE  spine: 26 pages: leave the spine empty (spine text needs 80 or more)
```

## How it works

1. `examples/book.json` says how many of each shape a puzzle has.
2. `build_book.py` places the shapes once. The puzzle, its checklist and its answer page are drawn from that one list.
3. Puzzles go on right-hand pages with a blank back, so pens do not show through. Answers follow at the end.
4. `check_interior.py` reads the finished PDF and checks page count, trim size, fonts, image resolution and blank pages. It comes from the [kdp-quality-control skill](https://github.com/WXL0304/ai-skills-hub/tree/main/skills/kdp-quality-control).

## Test results

Measured on 15 December 2026.

| Check | Result |
|---|---|
| Sample book | 26 pages, 8 puzzles, 146 shapes, no print-rule failures |
| Puzzle counts match the data | 8 of 8 |
| Same input gives the same file | Yes, byte for byte |
| Checker on finished 64-page interiors from the private workflow | No failures; it warned about images under 300 DPI |

## Limits

- The demo draws simple shapes. The private workflow uses AI-generated art and a person approves each page.
- It makes the interior only, not a cover, and it does not upload anything.
- Passing these checks does not guarantee that KDP accepts a book. KDP also asks publishers to declare AI-generated content.

## License

[MIT](LICENSE)
