# GRUB Unicode browser font

`grub-unicode.woff2` is a direct conversion of the bitmap glyphs in this
machine's `/usr/share/grub/unicode.pf2`, supplied by `grub2-common 2.14-2ubuntu2`.
The original font identifies itself as **GNU Unifont Regular 16**. The `16`
denotes its native pixel size, not an upstream font release number.

On 2026-12-09, the selected PF2 glyph records were copied without alteration
into `grub-unicode-source.pf2`, then converted into unhinted square outlines.
The browser family is **GRUB Unicode**, with one regular weight (400). No
replacement Unifont release, ligatures, kerning, or invented bold variant is used.
The original ascent of 14 pixels, descent of 2 pixels, glyph offsets, and
per-glyph advances are preserved. Native text is sharpest at 16 CSS pixels or
integer multiples of that size; intermediate sizes scale the pixel shapes.

The web subset contains 3,505 glyphs: Latin, combining marks, Greek, Cyrillic,
punctuation, currencies, arrows, mathematics, box drawing and common symbols.
CJK and GRUB's internal contextual glyph variants are excluded. `manifest.json`
records the exact coverage as contiguous `includedRanges`, original input hash,
committed source hash, output hash, metrics, and validation result. Range endpoints
are inclusive; a single codepoint denotes a one-character range. The original
full PF2 SHA-256 is:

```text
dc6d6a18148cef2a1e2fcba91feed2642f47f85ca9eb0509485265544982d804
```

Rebuild the browser asset from the committed subset, using temporary tooling:

```sh
python3 -m venv /tmp/grub-font-build
/tmp/grub-font-build/bin/python -m pip install \
  'fonttools[woff]==4.61.1' 'freetype-py==2.5.1'
/tmp/grub-font-build/bin/python scripts/build-grub-font.py \
  --input public/fonts/grub-unicode/grub-unicode-source.pf2 \
  --output public/fonts/grub-unicode/grub-unicode.woff2 --verify
```

The committed source produces the same WOFF2 bytes. The converter's docstring
also records how to regenerate the subset and manifest from the complete PF2.
`--ranges` changes the subset, and `--text-file` includes additional characters
required by a UTF-8 file when those glyphs exist in the input PF2.

Validation reloads the saved WOFF2, rasterizes every included glyph with the
independent FreeType renderer at 16 pixels, and compares its pixels, baseline
origin, and horizontal advance with the PF2. All 3,505 glyphs matched exactly;
ascent and descent matched as well. Font shaping of combining sequences remains
subject to the browser's Unicode text engine.

The glyphs remain under GNU GPL version 2 or later with the GNU font embedding
exception. This derivative retains that exception. `COPYRIGHT.txt` preserves
the installed GNU Unifont contributor notices; `LICENSE.txt` preserves upstream
licensing information and the font exception; `GPL-2.txt` contains the GPL text.
No particular upstream glyph release is inferred from the GRUB font's name.
