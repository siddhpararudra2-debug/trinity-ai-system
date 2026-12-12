# Gerber fixture report

Real native output, independent parsing, and a visual check of the three
fabrication fixtures. Nothing in this directory is hand-written Gerber: every
`.gtl/.gbl/.gts/.gbs/.gto/.gko/.drl` under `out/` came from
`Trinity.exe --exec` and is copied verbatim from the engine's pending
artifacts.

- Source requests: `src/a_2layer.json`, `src/b_drills.json`,
  `src/c_pour_rounded.json`
- Export driver: `tools/gerber/generate.py`
- Independent parser: `pcb-tools 0.1.6` (`tools/gerber/validate.py`)
- Renderer: `@tracespace/cli 4.2.8` + `sharp` (`tools/gerber/render.mjs`)
- Repeatable test: `pytest tests/test_native_gerber.py -q`

Commands:

```powershell
python tools/gerber/generate.py
tools/gerber/.venv/Scripts/python.exe tools/gerber/validate.py
node tools/gerber/render.mjs
pytest tests/test_native_gerber.py -q
```

## Summary

| Fixture | Board | Gerbers | Drill holes | Outline bbox error | pcb-tools |
| --- | --- | --- | --- | --- | --- |
| `a_2layer` | 40 x 30 mm, square corners | 6 | 0 (no drill file) | 0.0000 mm | PASS, 0 warnings |
| `b_drills` | 40 x 30 mm, square corners | 6 + drill | 6 (4 x 0.9 mm pads, 2 x 0.4 mm vias) | 0.0000 mm | PASS, 0 warnings |
| `c_pour_rounded` | 50 x 40 mm, 4 mm corner radius | 6 + drill | 2 (0.4 mm vias) | 0.0000 mm | PASS, 0 warnings |

All three sets include non-empty `F_Cu`, `B_Cu`, `F_Mask`, `B_Mask`,
`F_Silkscreen`, and `Edge_Cuts`; every file parses with `metric` units. The
outline dimension/origin error is 0.0000 mm against the source (tolerance
0.05 mm). `a_2layer` correctly has no `.drl` because it has no holes.

## What the images show

### `a_2layer`

- Closed 40 x 30 mm square outline, exactly on the source origin.
- `F.Cu`: R1 and R2 (0603) with four mask openings, three 0.3 mm tracks in a
  continuous U route between them. `B.Cu`: R3, two pads, one short trace
  bridging them.
- Bottom view puts R3 at 10 mm from the left although the file says x = 30 mm:
  the viewer mirrors the bottom, the artwork itself is not mirrored. The drill
  panel (when present) is never mirrored, which makes this distinguishable.
- `F.Mask` shows four openings (R1/R2) and `B.Mask` two (R3), each 1.1 x
  1.1 mm around a 0.9 mm pad; the 0.1 mm expansion appears as the ring around
  the copper.
- Top silk is clipped into two short dashes between each pad pair.

### `b_drills`

- Closed 40 x 30 mm outline; two 2-pin headers with 1.7 mm circular pads and
  0.9 mm holes, plus two 0.8/0.4 mm vias at x = 27 mm.
- Every drill hole is centered in its pad annulus in both board views; via
  dots are centered in their copper.
- Bottom view moves the headers from x = 10 mm to 30 mm from the left and the
  vias from 27 mm to 13 mm, while the drill panel stays at x = 10 / 27 mm.
  That is the expected top/bottom view relationship, not a mirrored file.
- `F.Mask` and `B.Mask` each contain the four through-hole openings (vias are
  mask-covered, so they do not appear). Silk rectangles enclose the pads
  without touching them.
- Drill primitives: `(8.73,10)`, `(11.27,10)`, `(8.73,22)`, `(11.27,22)` at
  0.9 mm and `(27,10)`, `(27,22)` at 0.4 mm.

### `c_pour_rounded`

- Closed 50 x 40 mm outline with four 4 mm radius corners; the Edge_Cuts
  panel shows the full closed stroke, not just a filled silhouette.
- `B.Cu` holds a `G36`/`G37` pour from 1.5..48.5 x 1.5..38.5 mm. The bottom
  view shows the pour with the 1.5 mm border inside the rounded board, and
  both GND vias land inside it.
- Stitching vias at `(25,10)` and `(25,30)` are centered and appear on both
  copper layers; the drill panel has exactly those two 0.4 mm holes.
- R1 (top) and R2 (bottom) each expose two mask openings on their own side;
  R1's silk is reduced to the two clipped dashes.

## Defect found and fixed

The first render showed the 0.12 mm top-silkscreen rectangle running straight
through every 0603 pad (a white stripe over each exposed pad). That is a real
DFM defect: printed silk on a mask opening. `buildTopSilk()` now removes the
portion of each body edge that falls inside a top mask opening grown by half
the silk stroke, using segment/rectangle clipping. The re-render shows only
short dashes between the pads, and `test_pcb_tracks_gerber.cpp` pins the
clipping behavior with exact split coordinates.

## Limitations

- `pcb-tools 0.1.6` parses the files and reports bounds, units, and drill
  primitives, but it is not a DFM engine. It does not check annular rings,
  mask slivers, acid traps, or impedance.
- The tracespace image is a visualization, not a manufacturing simulation.
- The tiny 0603 silk dashes are a consequence of the fixture footprint
  (1.6 x 0.8 mm body with pads at the body edges). The clipping is correct,
  but a production footprint library would move or redraw those lines.
- The 0.05 mm outline stroke is exaggerated to 0.15 mm in the render only so
  it survives rasterization; the exported file keeps 0.05 mm.

manual check still advised: upload one fixture to an online Gerber viewer and a fab's DFM checker
