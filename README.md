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
4. `check_interior.py` reads the finished PDF and checks page count, trim size, margins, fonts, image resolution and blank pages. It started as a copy of the [kdp-quality-control skill](https://github.com/WXL0304/ai-skills-hub/tree/main/skills/kdp-quality-control); the margin check is only here so far.

### Margins

KDP wants 0.375 to 0.875 in on the bound side, more as the book gets thicker, and 0.25 in on the other three ([KDP Help](https://kdp.amazon.com/en_US/help/topic/GVBQ3CMEQW3W2VL6), copy saved on 27 October 2026). The checker works out where every shape, picture and line of text lands and names the pages that come closer. This is its answer when every frame in the sample book is moved 0.36 in to the left:

```
  WARN  margins: print is too close to an edge on 17 page(s); a 26-page book needs 0.375 in inside and 0.25 in on the other sides; closest 0.11 in from the inside edge on page 1 (pages 1, 3, 5, 7, 9, 11, 13, 15, 17, 19-26)
          page 1, inside: 0.112 in, needs 0.375
          page 3, inside: 0.126 in, needs 0.375
          page 5, inside: 0.126 in, needs 0.375
          ...
```

It names every page and prints up to 20 sides like that; `--json` has every page and side, with the distance and what is needed. The result is a warning, not a failure, because this is a measurement of the drawing commands and not of the printed page:

| How sure | What | What you see |
|---|---|---|
| Measured closely | Shapes, lines, letters of TrueType fonts (by their outlines), pictures as a whole. A slanted shape that is cut by a frame counts as the box around it | A warning with page, side and distance |
| Estimated | Letters of other fonts, and single letters that the script cannot find in a TrueType font, by their width and usual height, without the accent on a capital. Also text on a slant, by the corners of the box around each letter, which is too strict: by about 0.06 in at 36 points in the samples tried, by up to 0.19 in for single letters there, and it can be more | The same warning, marked as estimated |
| Too close to call | Anything measured less than 0.01 in under a limit. That is the gap to the limit and not how exact the script is: print can be closer, above all where a distance is estimated. Also letters without outlines, whose ends can reach past their width (an f a little, a slanted or written letter more), and letters drawn with a line around them, that may reach over it, or further over it than was measured | A note |
| Not measured | Rotated pages, pages with a crop box or their own unit of length (these get no distances at all), comments and form fields, fonts without widths or with unusual encodings, inline images, deeply nested forms, print cut to a shape other than an upright rectangle near an edge | A note that names the page, for a person to look at |
| Counted although you may not see it | The white or transparent border of a picture, white from an indexed or Lab color space, print covered by something else, print behind a soft mask or on a hidden layer. A book of full-page pictures gets a warning on every page | A warning |

White or fully transparent print is left out. For a book with art that runs off the page, pass the page size with bleed and add `--bleed`, such as `--trim 8.625x11.25 --bleed`. Then text is checked against 0.375 in on the outer sides, and so is white text on top of art. The script cannot tell whether art has letters or numbers in it, as this program draws its own, so it names every page with art near an edge for you to look at. KDP does not say where the 0.375 in is measured from; the script measures from the edge of the larger page.

The checker expects a book that is bound on the left. In a book that reads from right to left, inside and outside are the other way around.

The idea of turning PDF drawing commands into boxes comes from [pdfplumber](https://github.com/jsvine/pdfplumber) and [pdfminer.six](https://github.com/pdfminer/pdfminer.six). No code was copied.

## Test results

Measured on 15 December 2026.

| Check | Result |
|---|---|
| Sample book | 26 pages, 8 puzzles, 146 shapes, no print-rule failures |
| Puzzle counts match the data | 8 of 8 |
| Same input gives the same file | Yes, byte for byte |
| Checker on finished 64-page interiors from the private workflow | No failures; it warned about images under 300 DPI |

<!-- self-check:start -->
## Project evaluation

**On track. Performance 90, delivery 92, pass line 90** (each out of 100, evaluated 2026-12-22, next 2027-01-22).

Goal: Produce a print-ready picture-puzzle book whose art, checklists and answers all match.

The book's own production rules: 8 weighted criteria for each illustration, a line of 90, and faults that stop a book whatever its score.

| Measure | Weight | Target | Measured | Points | Result | Evidence |
|---|---:|---|---|---:|---|---|
| Lowest score among the 24 illustrations. Criteria: style 20, characters 15, composition 15, puzzle accuracy 15, lines and coloring 10, story 10, hand-drawn feel 10, print 5 | 100 | At least 90 on every page | 90 (pages range from 90 to 94) | 90.0 | Met | Page-by-page quality report, 6 December 2026. The AI that made the art also scored it, so this is not an independent review. |

Gates, which no score can replace:

- Met: Every object to find is in the picture, once, and can be recognized. 144 of 144 objects located in the final art.
- Met: Answers match the art. Icons and answer circles are cut from the same final picture.
- Met: The interior follows the print rules. The 64-page interior of Little Bear's Sweet Surprise passed.
- Met: A person approved the final version. On sale on Amazon on 16 December 2026.

| Gap | Cause | Corrective action | Done when | Status |
|---|---|---|---|---|
| Some pages only just reach the line | Busy backgrounds and small objects | Redraw the pages that scored 90 when the book is next revised | Every redrawn page scores above 90 in a review by someone who did not make it | Open |
| 12 images print below 300 DPI | The image tool's largest picture is smaller than the print size | Replace or redraw the 12 images | The print check flags no image | Open |

Delivery, 92 of 100:

| Area | Score | Reason |
|---|---:|---|
| Documentation | 15/15 | The README names the problem, gives four commands with their expected output, explains the method in four steps and lists three limits. A new reader can run it without asking. |
| Reproducibility | 20/20 | It needs only Python 3.10, with nothing to install. A sample book file is included, and the same input gives the same PDF, byte for byte. |
| Testing | 20/20 | 5 of 5 automated tests passed on 22 December 2026. They cover the print rules, the shape counts, overlapping shapes, repeat builds and bad input. GitHub runs them after every change to the main version. |
| Business value | 12/20 | The work was used for a real product: Little Bear's Sweet Surprise is on sale on Amazon. That earns the 12 points for real use and a finished result. The benefit has not been measured, and no reader feedback has been collected. |
| Security | 15/15 | The privacy check of 22 December 2026 found nothing. The license and the way to report a problem are stated, and the automatic tests can only read the files. |
| Maintainability | 10/10 | Version 1.0.0 is released with a changelog. The contributing notes say which tests to run, and generated files stay out of the repository. |

Where points were lost, and how to win them back:

| Area | Points | Why | Improvement | Done when |
|---|---:|---|---|---|
| Business value | -4 | The time and cost of one book were not recorded | For the next book, log the hours for design, art, layout and checks. Compare them with one puzzle page and answer made by hand. | The time for each stage and the comparison are on this page |
| Business value | -4 | No feedback from readers has been collected | Ask at least 3 families to try the book. Record which objects were hard to find and whether pens showed through the paper. | A dated summary of the feedback and the changes made |

[How projects are evaluated](https://wxl0304.github.io/projects/#self-check)
<!-- self-check:end -->

## Limits

- The demo draws simple shapes. The private workflow uses AI-generated art and a person approves each page.
- `build_book.py` always leaves about 0.47 in on the inside. That is enough for up to 150 pages; the print check warns about longer books.
- It makes the interior only, not a cover, and it does not upload anything.
- Passing these checks does not guarantee that KDP accepts a book. KDP also asks publishers to declare AI-generated content.

## License

[MIT](LICENSE)
