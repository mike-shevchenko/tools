#!/usr/bin/env python3
r"""Adds to a monospace TrueType font the box-drawing and DOS code page glyphs it lacks.

The glyphs are taken from another monospace TrueType font and scaled to the target's advance
width. Box-drawing and block glyphs are also fitted to the target's line height, so that they join
from line to line. The result gets a new family name, so it can be installed next to the original.

Example:
    font_add_dos_glyphs.py --family "Droid Sans Mono DOS" DroidSansMono.ttf \
        NotoSansMono-Regular.ttf DroidSansMonoDOS.ttf
"""
# Written with the help of Claude Opus 5.5.

import argparse
import sys
from typing import List, Set, Tuple

from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.O_S_2f_2 import intersectUnicodeRanges

# Box Drawing and Block Elements are added in full, beyond what the code pages hold.
WHOLE_RANGES: List[Tuple[int, int]] = [(0x2500, 0x259F)]
# Glyphs that fill the whole character cell, to join with the glyphs around them.
CELL_RANGES: List[Tuple[int, int]] = [(0x2500, 0x259F), (0x2320, 0x2321)]
# Per-glyph caches and the signature, all made stale by adding glyphs.
STALE_TABLES = ("hdmx", "LTSH", "DSIG")
# GDI keeps a face name in LOGFONT.lfFaceName, 32 characters with the terminating null.
MAX_FAMILY_LENGTH = 31


def print_error(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)


def error(message: str) -> None:
    print_error(message)
    sys.exit(1)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Add the box-drawing and DOS code page glyphs a monospace TrueType font lacks,"
            " taking them from another monospace TrueType font.")
    parser.add_argument("target", help="font to add the glyphs to")
    parser.add_argument("donor", help="font to take the glyphs from")
    parser.add_argument("output", help="font file to write")
    parser.add_argument("--family", required=True, help="family name of the resulting font")
    parser.add_argument("--codepages", default="437,866",
        help="comma-separated DOS code pages whose upper halves to cover (default: %(default)s)")
    return parser.parse_args()


def in_ranges(code: int, ranges: List[Tuple[int, int]]) -> bool:
    return any(first <= code <= last for first, last in ranges)


def format_codes(codes: List[int]) -> str:
    """Lists sorted code points, joining runs of consecutive ones into ranges."""
    runs: List[List[int]] = []
    for code in codes:
        if runs and code == runs[-1][1] + 1:
            runs[-1][1] = code
        else:
            runs.append([code, code])
    return " ".join(f"U+{first:04X}" if first == last else f"U+{first:04X}-U+{last:04X}"
        for first, last in runs)


def wanted_codes(codepages: str) -> Set[int]:
    codes: Set[int] = set()
    for first, last in WHOLE_RANGES:
        codes.update(range(first, last + 1))
    for codepage in codepages.split(","):
        try:
            chars = bytes(range(0x80, 0x100)).decode(f"cp{codepage.strip()}", errors="ignore")
        except LookupError:
            error(f"Unknown code page {codepage!r}.")
        codes.update(ord(c) for c in chars)
    return codes


def advance_width(font: TTFont) -> int:
    return font["hmtx"][font.getBestCmap()[ord("0")]][0]


def cell(font: TTFont) -> Tuple[int, int]:
    """Returns the bottom and top of the line box, which GDI and DirectWrite take from these."""
    os2 = font["OS/2"]
    return -os2.usWinDescent, os2.usWinAscent


def donor_cell(donor: TTFont) -> Tuple[int, int]:
    """Returns the bottom and top of the donor's full block, which its cell glyphs are drawn to."""
    full_block = donor.getBestCmap().get(0x2588)
    if full_block is None:
        error("The donor font has no FULL BLOCK (U+2588) to take the cell height from.")
    glyph = donor["glyf"][full_block]
    glyph.recalcBounds(donor["glyf"])
    return glyph.yMin, glyph.yMax


def transformed_glyph(donor: TTFont, name: str, transform: Tuple[float, ...]):
    glyph_set = donor.getGlyphSet()
    recorder = DecomposingRecordingPen(glyph_set)
    glyph_set[name].draw(recorder)
    pen = TTGlyphPen(None)
    recorder.replay(TransformPen(pen, transform))
    return pen.glyph()


def add_glyphs(target: TTFont, donor: TTFont, codes: List[int]) -> None:
    target_advance = advance_width(target)
    scale_x = target_advance / advance_width(donor)
    scale_y = target["head"].unitsPerEm / donor["head"].unitsPerEm
    target_bottom, target_top = cell(target)
    donor_bottom, donor_top = donor_cell(donor)
    cell_scale_y = (target_top - target_bottom) / (donor_top - donor_bottom)
    cell_offset_y = target_bottom - donor_bottom * cell_scale_y

    donor_cmap = donor.getBestCmap()
    glyf = target["glyf"]
    for code in codes:
        name = f"uni{code:04X}"
        if name in target.getGlyphOrder():
            error(f"The target font already has a glyph named {name}.")
        if in_ranges(code, CELL_RANGES):
            transform = (scale_x, 0, 0, cell_scale_y, 0, cell_offset_y)
        else:
            transform = (scale_x, 0, 0, scale_y, 0, 0)
        glyph = transformed_glyph(donor, donor_cmap[code], transform)
        glyph.recalcBounds(glyf)
        # Appends the name to the glyph order, which the glyf table shares with the font.
        glyf[name] = glyph
        target["hmtx"][name] = (target_advance, getattr(glyph, "xMin", 0))
        for table in target["cmap"].tables:
            if table.isUnicode():
                table.cmap[code] = name

    os2 = target["OS/2"]
    os2.setUnicodeRanges(os2.getUnicodeRanges() | intersectUnicodeRanges(codes))
    for tag in STALE_TABLES:
        if tag in target:
            del target[tag]


def rename(font: TTFont, family: str) -> None:
    names = font["name"]
    old_family = names.getDebugName(16) or names.getDebugName(1)
    old_ps_family = old_family.replace(" ", "")
    ps_family = family.replace(" ", "")
    for record in names.names:
        if record.nameID in (1, 3, 4, 16, 18, 21):
            record.string = record.toUnicode().replace(old_family, family)
        elif record.nameID == 6:
            record.string = record.toUnicode().replace(old_ps_family, ps_family)


def main() -> None:
    args = parse_args()
    if len(args.family) > MAX_FAMILY_LENGTH:
        error(f"Family name is longer than {MAX_FAMILY_LENGTH} characters: {args.family!r}.")
    target = TTFont(args.target)
    donor = TTFont(args.donor)
    for font, path in ((target, args.target), (donor, args.donor)):
        if "glyf" not in font:
            error(f"{path} has no TrueType outlines.")

    target_cmap = target.getBestCmap()
    donor_cmap = donor.getBestCmap()
    missing = sorted(c for c in wanted_codes(args.codepages) if c not in target_cmap)
    unavailable = [c for c in missing if c not in donor_cmap]
    codes = [c for c in missing if c in donor_cmap]
    if unavailable:
        print_error(f"The donor font lacks these too: {format_codes(unavailable)}")
    if not codes:
        error("The target font lacks nothing that the donor font has.")

    add_glyphs(target, donor, codes)
    rename(target, args.family)
    target.save(args.output)
    print(f"Added {len(codes)} glyphs: {format_codes(codes)}")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
