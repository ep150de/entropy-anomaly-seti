# Negative Result: Ground-Based Video Flicker Is Common-Mode, Not Interstellar Signalling

**Date:** 2026-11-18
**Status:** reproducible negative result — supports referee finding M13b; not a detection.

## Claim tested

A 44.8 s live camera recording from a Hawaiian observatory was described as showing
"intelligent network packet information exchange and pattern synchronization at
interstellar distances" among stars.

## Data

- H.264 video, 478×850, 30 fps, 1343 frames
- Extracted to raw grayscale at 239×425 for quantitative analysis
- Reproduce with:
  ```bash
  ffmpeg -i VIDEO -vf "scale=239:425,format=gray" \
         -f rawvideo -pix_fmt gray frames.raw
  python3 pipeline/analyze_video_flicker.py --frames frames.raw
  ```

## Measurements (executed, not inferred)

| Quantity | Value | Interpretation |
|---|---|---|
| Point sources tracked | 24 | — |
| Mean pairwise brightness correlation | **0.594** (range −0.537…0.996) | mostly common-mode |
| Mean corr(source, whole-frame brightness) | **0.724** | sources track camera exposure/AGC |
| Global frame mean drift | 73.68 → 84.56 (range 10.88, σ 2.99) | whole-frame brightness changing |
| Aggregate ACF strongest lag | 5 frames (0.17 s), r=0.953 | temporal smoothness, not a packet clock |
| Diff-energy ACF at 30 frames (1 Hz) | **+0.304** | encoder GOP / auto-exposure rhythm |

## Conclusion

The "synchronization" is real in the pixels but is **common-mode**: the point
sources brighten and dim together, and correlate at 0.724 with the brightness of
the *entire frame*. That is the signature of camera auto-gain/exposure,
atmospheric transparency and video compression. Independent signals arriving
from interstellar distances would not correlate with the camera's own exposure
level.

The ~1 Hz cadence in frame-difference energy is consistent with an encoder or
AGC rhythm, not a repeating interstellar clock.

A single 2-D camera frame provides no distance baseline: every star lies behind
one atmosphere, one sensor, one encoder. It cannot establish interstellar
distances or show propagation between stars.

This is exactly referee finding **M13b**. The archived
`observational-network-switch-report.md` was quarantined for the same reason.
Nothing in the pre-registered study design is changed by this result.

## Decisive follow-up tests (not yet run — require new observations)

1. Place a steady terrestrial LED in frame: if it shows the same pattern, the
   origin is local (camera/atmosphere).
2. Observe the same stars from two sites simultaneously: an interstellar signal
   must appear identically in both; scintillation and AGC are local and will
   not correlate.
3. Check whether the ~1 Hz cadence appears in a star-free patch of sky: if yes,
   it is the encoder.

Any one of these is decisive. If the pattern survives all three, that would be
genuinely interesting and worth writing up — but this recording does not support
the claim.
