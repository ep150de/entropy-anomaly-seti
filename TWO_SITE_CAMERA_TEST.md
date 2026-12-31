# Two-Site Camera Test — Pre-Registered Decisive Falsification

**Registered:** 2026-12-31 · **Status:** designed, NOT executed (needs two
synchronized cameras at different sites).
**Relation to the hypothesis:** this is the only test in the program that
actually probes the *originating* claim — apparent intelligent pattern
synchronization among stars at interstellar distances. Everything else is
methods calibration or an upper-limit machine.

## Why this is decisive cheaply

A single 2-D camera frame cannot distinguish independent astrophysical sources
from a common-mode local signal. Every star in the frame sits behind one
atmosphere, one sensor, one auto-exposure loop, one encoder. The 2026-11-18
Hawaiian recording showed exactly this: pairwise brightness correlation 0.594,
correlation with whole-frame brightness 0.724, and a ~1 Hz cadence in
frame-difference energy. That is the signature of camera AGC / atmospheric
transparency / H.264 compression, not interstellar coordination
(`notes/video-flicker-negative-result.md`).

Two sites break the degeneracy. A genuinely astrophysical or interstellar
signal must appear **identically at both sites**. Local scintillation, AGC,
and encoder rhythms are independent between sites.

## Pre-registered design (fixed before data)

**Setup**
- Two cameras at spatially separated sites, same sky region, simultaneous
  recording. Record UTC timestamps (e.g. GPS-disciplined clock or NTP-synced
  hosts) so the two series can be aligned on a common absolute-time grid.
- Frame rate ≥ 25 fps; record ≥ 10 minutes per session; ≥ 3 independent
  sessions on different nights.
- **Terrestrial control:** a steady LED or lamp placed in frame at each site.
- **Star-free control:** a patch of sky with no detected point sources.
- Do not change exposure/gain settings mid-session; log the camera model,
  exposure, gain, codec, and whether AGC/auto-exposure is enabled.

**Extraction**
- Extract per-frame brightness for each matched star aperture at each site
  (fixed aperture, same centroid mask applied to both).
- Extract the whole-frame mean, the terrestrial LED series, and the star-free
  patch series at each site.
- Align the two sites on the common UTC grid; record the alignment residual.

**Statistics (fixed)**
- Within-site pairwise correlation among the star light curves.
- Cross-site correlation of the SAME star's light curve between site A and B.
- Correlation of each star series with its own site's whole-frame brightness,
  LED series, and star-free patch series.
- Autocorrelation and frame-difference-energy spectrum to locate any ~1 Hz
  cadence in both star series and star-free/LED controls.

**Decision rule (pre-registered, all conditions required)**

The originating claim is SUPPORTED only if:

1. The same pattern appears in the same stars at BOTH sites with cross-site
   correlation significantly above the within-site common-mode baseline; AND
2. The pattern is ABSENT from the terrestrial LED and star-free patch series
   at both sites; AND
3. The pattern does NOT track either site's whole-frame brightness; AND
4. It replicates across ≥2 independent nights.

If ANY condition fails, the claim is rejected as **common-mode local origin**
(camera AGC, atmospheric transparency, or encoder), and the result is reported
as a null result with the measured upper bound on cross-site pattern
correlation. This is the expected outcome.

**Prohibited in outputs:** detection language, "intelligent", "network packet",
"FTL", "quantum network". A correlation is never interpreted as causation,
signalling, or non-natural origin.

## Cost

Two consumer cameras + a night of observing. No telescope allocation, no
supercomputing, no 639 MB catalog downloads. This is why it ranks as the
cheapest decisive experiment despite being last in the implementation queue.

## Tooling

`pipeline/two_site_camera_test.py` implements the extraction-driven analysis
on two frame-brightness CSVs. Run `--self-test` offline; run `--analyze` once
two synchronized recordings have been reduced to CSV.

## Honest status

No two-site data exists. No outcome has been inspected. This document is a
pre-registration of the design, not a result. The single-site 2026-11-18
recording has already been analysed and is a reproducible negative result
(common-mode), which is why the two-site test is worth doing and why its
expected outcome is another null.
