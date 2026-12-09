#!/usr/bin/env python3
"""Make a browser font from the actual, uncompressed glyph bitmaps in a GRUB PF2.

Build tools live outside the project; there are no website runtime dependencies:

    python3 -m venv /tmp/grub-font-build
    /tmp/grub-font-build/bin/python -m pip install \
        'fonttools[woff]==4.61.1' 'freetype-py==2.5.1'
    /tmp/grub-font-build/bin/python scripts/build-grub-font.py \
        --input /usr/share/grub/unicode.pf2 \
        --output public/fonts/grub-unicode/grub-unicode.woff2 \
        --subset-source public/fonts/grub-unicode/grub-unicode-source.pf2 \
        --manifest public/fonts/grub-unicode/manifest.json \
        --source-package 'grub2-common 2.14-2ubuntu2' --verify

Each lit source pixel becomes an unhinted square outline. At the source 16 px
size, the bitmap, baseline and advance are preserved; CSS can scale the outlines.
The default web subset includes Latin, combining marks, Greek, Cyrillic,
punctuation, currencies, arrows, mathematics, box drawing and common symbols.
CJK is deliberately excluded. --ranges overrides the subset; --text-file adds
characters needed by a UTF-8 file. No ligatures, kerning, invented weights, or
substituted Unifont release are introduced.

--verify independently rasterizes every saved glyph with FreeType at its source
pixel size and compares pixels, origin and horizontal advance with the PF2.
The PF2 format is documented by the GNU GRUB Developers Manual:
https://www.gnu.org/software/grub/manual/grub-dev/html_node/PFF2-Font-File-Format.html
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
from pathlib import Path
import struct
import sys

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont


DEFAULT_RANGES = (
    "0020-024F,0300-052F,1E00-1EFF,2000-206F,2070-209F,20A0-20CF,"
    "2100-214F,2190-23FF,2400-243F,2500-27BF,27C0-27EF,27F0-27FF,"
    "2900-297F,2B00-2BFF,FFFD"
)
UNITS_PER_PIXEL = 64
FONT_TIMESTAMP = 2082844800  # 1970-01-01, expressed in the OpenType epoch.


@dataclass(frozen=True)
class Bitmap:
    width: int
    height: int
    x_offset: int
    y_offset: int
    advance: int
    data: bytes

    def lit(self, column: int, row: int) -> bool:
        bit = row * self.width + column
        return bool(self.data[bit // 8] & (0x80 >> (bit % 8)))


class PF2:
    def __init__(self, path: Path):
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        self.sections: dict[bytes, bytes] = {}
        position = 0
        while position + 8 <= len(self.data):
            tag, size = struct.unpack_from(">4sI", self.data, position)
            position += 8
            if tag == b"DATA":
                break
            if position + size > len(self.data):
                raise ValueError(f"Truncated PF2 section: {tag!r}")
            self.sections[tag] = self.data[position : position + size]
            position += size
        if self.sections.get(b"FILE") != b"PFF2":
            raise ValueError("Input is not a GRUB PFF2 font")
        index = self.sections[b"CHIX"]
        if len(index) % 9:
            raise ValueError("Invalid PF2 character-index length")
        self.index = {}
        for codepoint, flags, offset in struct.iter_unpack(">IBI", index):
            # GRUB also stores internal contextual variants above Unicode's range.
            if codepoint <= 0x10FFFF:
                self.index[codepoint] = (flags, offset)

    def text(self, tag: bytes) -> str:
        return self.sections[tag].rstrip(b"\0").decode("ascii")

    def metric(self, tag: bytes) -> int:
        return struct.unpack(">H", self.sections[tag])[0]

    def glyph(self, codepoint: int) -> Bitmap:
        flags, offset = self.index[codepoint]
        if flags & 7:
            raise ValueError(f"Compressed PF2 glyph U+{codepoint:04X} is unsupported")
        width, height, x_offset, y_offset, advance = struct.unpack_from(
            ">HHhhh", self.data, offset
        )
        end = offset + 10 + (width * height + 7) // 8
        if end > len(self.data):
            raise ValueError(f"Truncated PF2 glyph U+{codepoint:04X}")
        return Bitmap(
            width, height, x_offset, y_offset, advance, self.data[offset + 10 : end]
        )

    def save_subset(self, codepoints: list[int], output: Path) -> None:
        """Keep source header and selected bitmap records byte-for-byte intact."""
        header = b"".join(
            struct.pack(">4sI", tag, len(data)) + data
            for tag, data in self.sections.items()
            if tag != b"CHIX"
        )
        selected = sorted(set(codepoints) | {missing_codepoint(self, codepoints)})
        data_offset = len(header) + 8 + len(selected) * 9 + 8
        index = bytearray()
        records = bytearray()
        for point in selected:
            bitmap = self.glyph(point)
            _, offset = self.index[point]
            record = self.data[offset : offset + 10 + len(bitmap.data)]
            index.extend(struct.pack(">IBI", point, 0, data_offset + len(records)))
            records.extend(record)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(
            header + struct.pack(">4sI", b"CHIX", len(index)) + index
            + struct.pack(">4sI", b"DATA", 0xFFFFFFFF) + records
        )


def missing_codepoint(source: PF2, codepoints: list[int]) -> int:
    return next((point for point in (0xFFFD, 0x3F) if point in source.index), codepoints[0])


def parse_ranges(value: str) -> set[int]:
    result = set()
    for part in value.split(","):
        ends = part.strip().upper().removeprefix("U+").split("-")
        first = int(ends[0], 16)
        last = int(ends[-1].removeprefix("U+"), 16)
        if not 0 <= first <= last <= 0x10FFFF:
            raise ValueError(f"Invalid Unicode range: {part}")
        result.update(range(first, last + 1))
    return result


def compact_ranges(codepoints: list[int]) -> list[str]:
    ranges = []
    first = last = codepoints[0]
    for point in codepoints[1:]:
        if point == last + 1:
            last = point
            continue
        ranges.append(f"U+{first:04X}" if first == last else f"U+{first:04X}-U+{last:04X}")
        first = last = point
    ranges.append(f"U+{first:04X}" if first == last else f"U+{first:04X}-U+{last:04X}")
    return ranges


def outline(bitmap: Bitmap):
    pen = TTGlyphPen(None)
    # Horizontal runs limit contour count without changing a single pixel.
    for row in range(bitmap.height):
        column = 0
        while column < bitmap.width:
            if not bitmap.lit(column, row):
                column += 1
                continue
            start = column
            while column < bitmap.width and bitmap.lit(column, row):
                column += 1
            x0 = (bitmap.x_offset + start) * UNITS_PER_PIXEL
            x1 = (bitmap.x_offset + column) * UNITS_PER_PIXEL
            y0 = (bitmap.y_offset + bitmap.height - row - 1) * UNITS_PER_PIXEL
            y1 = y0 + UNITS_PER_PIXEL
            pen.moveTo((x0, y0))
            pen.lineTo((x0, y1))
            pen.lineTo((x1, y1))
            pen.lineTo((x1, y0))
            pen.closePath()
    return pen.glyph()


def build(source: PF2, codepoints: list[int], output: Path) -> None:
    size = source.metric(b"PTSZ")
    ascent = source.metric(b"ASCE") * UNITS_PER_PIXEL
    descent = -source.metric(b"DESC") * UNITS_PER_PIXEL
    builder = FontBuilder(size * UNITS_PER_PIXEL, isTTF=True)
    names = {point: f"uni{point:04X}" for point in codepoints}
    builder.setupGlyphOrder([".notdef", *names.values()])
    builder.setupCharacterMap(names)
    missing = source.glyph(missing_codepoint(source, codepoints))
    bitmaps = {".notdef": missing}
    bitmaps.update({name: source.glyph(point) for point, name in names.items()})
    glyphs = {name: outline(bitmap) for name, bitmap in bitmaps.items()}
    builder.setupGlyf(glyphs)
    # LSB must agree with the contour's actual xMin: leading empty source columns
    # must not be discarded, and empty glyphs still retain their PF2 advance.
    metrics = {
        name: (
            bitmap.advance * UNITS_PER_PIXEL,
            getattr(glyphs[name], "xMin", bitmap.x_offset * UNITS_PER_PIXEL),
        )
        for name, bitmap in bitmaps.items()
    }
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=ascent, descent=descent, lineGap=0)
    builder.setupNameTable(
        {
            "copyright": (
                "GNU Unifont glyphs: copyright their respective contributors; "
                "see accompanying copyright notices. "
                "Webfont conversion from GRUB unicode.pf2."
            ),
            "familyName": "GRUB Unicode",
            "styleName": "Regular",
            "uniqueFontIdentifier": f"GRUB-Unicode-PF2-{source.sha256}",
            "fullName": "GRUB Unicode Regular",
            "psName": "GRUBUnicode-Regular",
            "version": "Version 1.000",
            "description": (
                f"Exact pixel-outline conversion of {source.text(b'NAME')}; "
                f"source PF2 SHA-256: {source.sha256}. "
                f"Native size {size}px, ascent {source.metric(b'ASCE')}px, "
                f"descent {source.metric(b'DESC')}px. Web subset."
            ),
            "licenseDescription": (
                "GNU GPL version 2 or later with the GNU font embedding exception; "
                "this derivative retains that exception. See LICENSE.txt."
            ),
            "licenseInfoURL": "https://unifoundry.com/LICENSE.txt",
        }
    )
    builder.setupOS2(
        version=4,
        sTypoAscender=ascent,
        sTypoDescender=descent,
        sTypoLineGap=0,
        usWinAscent=ascent,
        usWinDescent=-descent,
        sxHeight=8 * UNITS_PER_PIXEL,
        sCapHeight=10 * UNITS_PER_PIXEL,
        usWeightClass=400,
        usWidthClass=5,
        fsSelection=0xC0,  # Regular; use the preserved typographic metrics.
        panose={
            "bFamilyType": 2,
            "bSerifStyle": 0,
            "bWeight": 5,
            "bProportion": 9,
            "bContrast": 0,
            "bStrokeVariation": 0,
            "bArmStyle": 0,
            "bLetterForm": 0,
            "bMidline": 0,
            "bXHeight": 0,
        },
    )
    builder.setupPost(isFixedPitch=1)
    builder.setupMaxp()
    builder.font["head"].created = FONT_TIMESTAMP
    builder.font["head"].modified = FONT_TIMESTAMP
    builder.font.recalcTimestamp = False
    builder.font.flavor = "woff2"
    output.parent.mkdir(parents=True, exist_ok=True)
    builder.save(output)


def verify(source: PF2, codepoints: list[int], output: Path) -> None:
    try:
        import freetype
    except ImportError as error:
        raise RuntimeError("--verify requires freetype-py==2.5.1") from error

    # Read the saved WOFF2, rather than the in-memory builder, to catch storage
    # and browser-facing table errors as well as mistakes in the conversion.
    saved = TTFont(output, recalcTimestamp=False)
    saved.flavor = None
    sfnt = BytesIO()
    saved.save(sfnt)
    sfnt.seek(0)
    face = freetype.Face(sfnt)
    face.set_pixel_sizes(0, source.metric(b"PTSZ"))
    if face.size.ascender != source.metric(b"ASCE") * 64:
        raise AssertionError("FreeType ascent does not match the PF2")
    if face.size.descender != -source.metric(b"DESC") * 64:
        raise AssertionError("FreeType descent does not match the PF2")
    for point in codepoints:
        original = source.glyph(point)
        # Independent byte/bit decoding of the original PF2 bitmap, expressed as
        # absolute pixel positions relative to the baseline and glyph origin.
        bits = "".join(f"{value:08b}" for value in original.data)
        expected = {
            (
                original.x_offset + index % original.width,
                original.y_offset + original.height - index // original.width - 1,
            )
            for index, bit in enumerate(bits[: original.width * original.height])
            if bit == "1"
        }
        face.load_char(
            chr(point),
            freetype.FT_LOAD_NO_HINTING
            | freetype.FT_LOAD_NO_AUTOHINT
            | freetype.FT_LOAD_RENDER,
        )
        rendered = face.glyph.bitmap
        buffer = rendered.buffer
        actual = set()
        for row in range(rendered.rows):
            for column in range(rendered.width):
                coverage = buffer[row * rendered.pitch + column]
                if coverage not in (0, 255):
                    raise AssertionError(f"U+{point:04X}: antialiasing at native pixel size")
                if coverage:
                    actual.add(
                        (
                            face.glyph.bitmap_left + column,
                            face.glyph.bitmap_top - row - 1,
                        )
                    )
        if actual != expected:
            raise AssertionError(f"U+{point:04X}: saved outline differs from PF2 pixels")
        if face.glyph.advance.x != original.advance * 64:
            raise AssertionError(f"U+{point:04X}: advance differs from PF2")
    print(f"Verified {len(codepoints):,} glyphs: exact PF2 pixels, origin, advance; matching ascent/descent.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True, help="Actual GRUB unicode.pf2 source")
    parser.add_argument("--output", type=Path, required=True, help="Destination .woff2 file")
    parser.add_argument("--subset-source", type=Path, help="Save the exact selected PF2 bitmap records and build from this smaller source")
    parser.add_argument("--manifest", type=Path, help="Write hashes, source metrics and the exact included Unicode ranges as JSON")
    parser.add_argument("--source-package", default=None, help="Optional original package/version for provenance")
    parser.add_argument("--ranges", default=DEFAULT_RANGES, help="Comma-separated hexadecimal Unicode ranges")
    parser.add_argument("--text-file", type=Path, action="append", default=[], help="Include every printable character in this UTF-8 file")
    parser.add_argument("--verify", action="store_true", help="Compare every saved glyph with the PF2 using FreeType")
    args = parser.parse_args()
    source = PF2(args.input)
    input_sha256 = source.sha256
    requested = parse_ranges(args.ranges)
    for path in args.text_file:
        required = {ord(character) for character in path.read_text() if character.isprintable()}
        missing = required - source.index.keys()
        if missing:
            raise ValueError(f"{path}: source PF2 lacks " + ", ".join(f"U+{point:04X}" for point in sorted(missing)))
        requested.update(required)
    codepoints = sorted(requested & source.index.keys())
    if not codepoints:
        raise ValueError("Subset contains no source glyphs")
    if args.subset_source:
        if args.subset_source.resolve() == args.input.resolve():
            raise ValueError("--subset-source must not overwrite the input PF2")
        original_bitmaps = {point: source.glyph(point) for point in codepoints}
        source.save_subset(codepoints, args.subset_source)
        source = PF2(args.subset_source)
        if any(source.glyph(point) != bitmap for point, bitmap in original_bitmaps.items()):
            raise AssertionError("Subset source changed a PF2 glyph record")
    build(source, codepoints, args.output)
    print(f"Source: {source.text(b'NAME')}, {source.sha256}")
    print(f"Saved {args.output}: {len(codepoints):,} Unicode glyphs, {args.output.stat().st_size:,} bytes")
    if args.verify:
        verify(source, codepoints, args.output)
    if args.manifest:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(json.dumps({
            "originalInput": str(args.input),
            "originalInputSHA256": input_sha256,
            "sourcePackage": args.source_package,
            "subsetSource": str(args.subset_source or args.input),
            "subsetSourceSHA256": source.sha256,
            "originalFontName": source.text(b"NAME"),
            "originalFontFamily": source.text(b"FAMI"),
            "browserFontFamily": "GRUB Unicode",
            "conversion": "Exact unhinted square outlines of each lit PF2 bitmap pixel; no substituted font",
            "nativePixelSize": source.metric(b"PTSZ"),
            "ascentPixels": source.metric(b"ASCE"),
            "descentPixels": source.metric(b"DESC"),
            "fontWeight": 400,
            "unicodeGlyphCount": len(codepoints),
            "requestedRanges": args.ranges,
            "includedRanges": compact_ranges(codepoints),
            "webfont": str(args.output),
            "webfontSHA256": hashlib.sha256(args.output.read_bytes()).hexdigest(),
            "webfontBytes": args.output.stat().st_size,
            "verifiedWithFreeType": args.verify,
        }, indent=2) + "\n")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
