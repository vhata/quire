# Quire artwork

The stack represents independent journals. The shell prompt on the cover
is the command interface they share. The README uses the transparent logo
in `quire.png`. Use `social.png` for the GitHub social preview.

Both SVGs are standalone. If you change the logo, copy the outer stroked
group from `quire.svg` into the translated group in `social.svg`, keeping
the translation and scale. The logo uses paths only. The preview uses
URW Bookman Demi, Nimbus Sans Regular and Nimbus Mono PS Bold from the
URW Base 35 fonts. Font substitution can change its spacing.

From the repository root, render both PNGs with librsvg (tested with 2.63.5).

```bash
rsvg-convert docs/artwork/quire.svg -o docs/artwork/quire.png
rsvg-convert docs/artwork/social.svg -o docs/artwork/social.png
```

Check the logo at 96 pixels on light and dark backgrounds. Check the
preview text for overlap and keep the 1280 × 640 PNG under 1 MB.
