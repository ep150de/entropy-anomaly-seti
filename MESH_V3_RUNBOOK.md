# Workstation Runbook — v3.2 methods-correction round

**Branch:** `experiment/mesh-v3`
**Protocols:** `config/protocol.json` v2.0.0 (frozen, `fd0c705c…`, UNTOUCHED) and
`config/protocol_v3_2_mesh.json` (`b451577d…`, methods-correction round 2;
v3.1 `14e2331d…` superseded, kept for history).
**Defect register:** `MESH_V3_DEFECTS.md`
**Two-site design:** `TWO_SITE_CAMERA_TEST.md`

Original Phase 1/2 detection claims remain WITHDRAWN and falsified.
v3.2 is a **methods-correction round**, not pristine pre-registration: the
CHIME pilot was inspected before the amendment and is explicitly excluded from
the confirmatory test. NANOGrav + Gaia DR4 are the holdout.

## Order of operations

```
0. sync
1. offline gates
2. B70: build_sample_v2.py --build          -> data/catalog_v2.csv
3. mesh_v3.py --ingest --source all         -> CHIME + NANOGrav + Gaia DR4
4. blend_veto_v2.py --apply                 -> vetoed catalog
5. run_study_v2.py --run                    -> v2 study (needs vetoed catalog +
                                               data/lightcurves/<tic>_<sector>.csv)
6. mesh_v3.py --analyze                     -> v3.2 global pair-ensemble test
7. two_site_camera_test.py --analyze        -> originating-hypothesis test
```

Steps 2/3/5/7 need the workstation (deps, bandwidth, or physical cameras).
Steps 1/4/6 can be checked offline here.

## Step 0 — sync and activate

```bash
cd ~/entropy-anomaly-seti
git fetch origin
git checkout experiment/mesh-v3
git reset --hard origin/experiment/mesh-v3
git log --oneline -1
source venv_workstation/bin/activate
pip install "numpy>=1.24" "scipy>=1.10" "astropy>=5.3" \
    "astroquery>=0.4.7" "lightkurve>=2.0" "tess-point>=0.9"
```

## Step 1 — offline gates (no network)

```bash
python3 pipeline/mesh_v3.py --self-test
python3 pipeline/mesh_v3.py --dry-run
python3 pipeline/blend_veto_v2.py --self-test
python3 pipeline/run_study_v2.py --self-test
python3 pipeline/run_study_v2.py --dry-run
python3 pipeline/two_site_camera_test.py --self-test
python3 pipeline/build_sample_v2.py --self-test
```

All must print `ALL OFFLINE SELF-TESTS PASSED`. The dynamic-range guards are
the important ones: they refuse interpretation if a statistic is saturated.

## Step 2 — canonical v2 sample (master protocol)

```bash
python3 pipeline/build_sample_v2.py --dry-run
python3 pipeline/build_sample_v2.py --build
python3 pipeline/build_sample_v2.py --validate-only --input data/catalog_v2.csv
python3 pipeline/verify_expanded_sample.py \
  --catalog data/catalog_v2.csv --probe data/catalog_local_probe.csv
```
`--build` requires Gaia DR3 TAP (ESA TAP preferred; Gaia@AIP mirror also
reachable as of 2026-12-31), MAST, and tess-point. It RAISES rather than
fabricating; every row carries provenance + frozen hash.

## Step 3 — mesh-v3 ingest

```bash
python3 pipeline/mesh_v3.py --ingest --source chime       # 4 MB, ~seconds
python3 pipeline/mesh_v3.py --ingest --source nanograv    # 639 MB, MD5-verified
python3 pipeline/mesh_v3.py --ingest --source gaia_dr4    # TAP sync JOIN
```

Gaia DR4 notes: the ADQL JOINs `gaiadr4.all_source_flags` on `source_id`
(the `has_epoch_astrometry` flag is NOT in `gaiadr4.gaia_source`). Epoch
astrometry is 1-D along-scan; DR4 source_ids do not carry over from DR3.
A 503 from `/tap/sync` is a SERVICE FAILURE, reported, never an empty result.

CHIME is the **pilot/calibration** dataset, explicitly excluded from the
confirmatory test.

## Step 4 — WP1 blend veto

```bash
python3 pipeline/blend_veto_v2.py --apply \
  --catalog data/catalog_v2.csv \
  --veto data/mesh_v3/gaia_dr4_epoch_candidates.csv
```
Applied IDENTICALLY to targets and controls. Writes an audit CSV with a reason
per row. Missing epoch data vetoes rather than silently keeping.

## Step 5 — v2 study engine

```bash
python3 pipeline/run_study_v2.py --injections   # calibration only, offline
python3 pipeline/run_study_v2.py --run          # full study, needs deps
```
`--run` fails closed with exact instructions if the vetoed catalog or
scientific deps are missing. Implements LZ76/permutation entropy, fixed
per-star symbolization, time-based windows, event-level counting, IAAFT
nulls, negative-binomial rate test, BH FDR, and the injection grid.

## Step 6 — v3.2 global pair-ensemble test

```bash
python3 pipeline/mesh_v3.py --analyze
python3 pipeline/mesh_v3.py --validate-only
```
Outputs: `results/mesh_v3_analysis.csv` (CALIBRATION ONLY),
`results/mesh_v3_xcorr.csv` (time-aligned pair matrix),
`results/mesh_v3_summary.json` (verdict + bias-corrected upper bound).

WP3 requires ≥2 series with `time_basis=absolute_mjd` and ≥64 overlapping
time bins. H1 is decided ONLY by the pair-level ensemble.

## Step 7 — two-site camera test

See `TWO_SITE_CAMERA_TEST.md`. Cheapest decisive test and the only one that
probes the originating hypothesis. Needs two synchronized cameras, a
terrestrial LED, and a star-free patch. Reduce each site to a CSV with
columns `t, star_1..star_N, whole_frame, led, star_free`, then:

```bash
python3 pipeline/two_site_camera_test.py --analyze \
  --site-a siteA.csv --site-b siteB.csv
```

## What to send back

Paste: all `--self-test` outputs, the `--build` and `--validate-only` lines,
ingest counts, `blend_veto` stats, `run_study_v2 --run` output,
`results/mesh_v3_summary.json`, and any two-site result JSON. On failure paste
the full traceback.

## Honest limits

- `data/catalog_v2.csv` has never been produced; the registered v2 study has
  no outcome data.
- NANOGrav ingest and Gaia DR4 sync have not succeeded from the agent's
  machine; WP3's confirmatory pair ensemble is untested.
- HD-aware null needs pulsar sky positions (not in residual tables) — the
  HD arm is GATED, no excess-over-HD claim may be made.
- Light-travel-compensated lags need distances; only the zero-lag contrast is
  active. FTL framing is QUARANTINED.
- `tess_mesh_scanner.py` from the Gemini proposal does not exist in this repo.
- H0 standing => bias-corrected upper limit, never a detection.
