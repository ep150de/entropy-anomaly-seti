# mesh-v3 Defect Register

Source: adversarial review of the `experiment/mesh-v3` branch executed in an
isolated VM on 2026-12-31 (`RUN-RESULTS-2026-12-31.md`), verified against the
shipped code in this repository. Status as of the v3.1 methods-correction round.

| # | Defect | Severity | Status in v3.1 |
|---|---|---|---|
| 1 | WP3 pairs aligned by array INDEX, not time; cross-source MI meaningless | critical | **FIXED** — `(time, value)` series store, explicit `time_basis`, common absolute-time grid, ≥64 overlapping bins required, disjoint ranges rejected |
| 2 | Pooled shuffle + IAAFT nulls into one ensemble; shuffle is a strawman for autocorrelated series | critical | **FIXED** — separate ensembles; IAAFT primary, shuffle labelled strawman diagnostic; pooled nulls prohibited in protocol |
| 3 | Same surrogate seed reused for every series | major | **FIXED** — `sha256(base_seed:series_id)` per-series deterministic seed |
| 4 | `h1_accepted` driven by within-source statistics, not the pair ensemble (review understated this) | critical | **FIXED** — H1 decided only by pair-level global rejections; within-source rows marked CALIBRATION ONLY |
| 5 | "Upper bound" was `max(observed MI)`; 0.0 placeholder when no pairs | major | **FIXED** — bias-corrected 95% bootstrap CI on excess over common-mode null; "NOT ESTIMABLE" when no pairs |
| 6 | Gaia DR4 ADQL used `has_epoch_astrometry` on `gaiadr4.gaia_source` where it does not exist | critical | **FIXED** — JOIN `gaiadr4.all_source_flags` on `source_id`; correct epoch table names; 503 reported as service failure |
| 7 | First contact with real data manufactures significance from survey selection (CHIME `mi_adjacent` p=0.000999 floor) | critical | **MITIGATED** — pilot designated calibration, not confirmatory; shuffle arm labelled strawman; H1 cannot be reached from within-source statistics |
| 8 | FTL / zero-lag "superluminal" framing | major | **QUARANTINED** — zero-lag retained only as lag-scan contrast; FTL language prohibited in outputs |
| 9 | HD-aware null absent; NANOGrav residuals dominated by Hellings–Downs GWB correlation | major | **GATED** — paired IAAFT common-mode control implemented; HD curve requires pulsar sky positions not present in residual tables, so no excess-over-HD claim may be made. Recorded in every pair row. |
| 10 | ~5 min/series at n=4538; 68 series + 2,278 pairs would be hours | major | **FIXED** — pre-registered time-binning to `max_points_per_series=1024`; paired surrogate count 200/pair |

## Additional findings from code verification

- `gaiadr4.gaia_source` has 124 columns including `ruwe`, `astrometric_excess_noise`,
  `astrometric_gof_al`, but **not** `has_epoch_astrometry`. That flag is column 18
  of `gaiadr4.all_source_flags` (35 columns). Verified against the Gaia@AIP TAP
  tableset on 2026-12-31.
- `gaiadr4.bright_source_epoch_astrometry` carries `scan_pos_angle`, `zeta`,
  `centroid_pos_al`, `parallax_factor_al` — epoch astrometry is **1-D along-scan**,
  not a 2-D sky-position time series. Scan-angle modelling is required.
- `gaiadr4.all_source_astrometry` exists as a table but is **not** an epoch
  time-series table. The epoch tables are `bright_source_epoch_astrometry` (663
  rows) and `crowded_field_epoch_astrometry` (~46 GB).
- Endpoint status is transient: on 2026-12-31 the `/tap/tables` metadata endpoint
  returned 200 while `/tap/sync` with the exact shipped ADQL returned 503. All
  five endpoints (CHIME, Zenodo, Gaia ESA TAP, Gaia@AIP, MAST) returned 200 on a
  plain probe. "Verified reachable" must mean the query works, not just the host.

## Residual honest limits (not defects to hide)

- `pipeline/run_study_v2.py` does not exist; `data/catalog_v2.csv` has never been
  produced. The registered v2 study has no outcome data.
- v3.1 is a **methods-correction round**, not a pristine pre-registration: the
  CHIME pilot outcome was inspected before the amendment. The pilot is explicitly
  excluded from the confirmatory test; NANOGrav and Gaia DR4 are the holdout.
- NANOGrav ingest (639 MB tarball) and Gaia DR4 sync have not succeeded from this
  agent's machine; WP3's confirmatory pair ensemble is therefore still untested.
- Light-travel-compensated lags require distances; FRBs and blank-field rows do
  not have them. Only the zero-lag contrast is active.
- `catalog_v2.csv` validation chain on master remains broken as shipped, pending
  the B70 `--build` run.

## v3.2 round (execution verification of v3.1 @130d960, 2026-12-31)

| # | Confirmed defect | Status in v3.2 |
|---|---|---|
| 11 | `run_study_v2 --run` stub returning 0 past its gates | **FIXED** — real engine on supplied photometry (`data/lightcurves/<tic>_<sector>.csv`); missing catalog/lightcurves RAISE; never silent success |
| 12 | Blend veto ID-joined DR3→DR4; TOP-1000 arbitrary candidates; blank control ids vetoed differentially; GOF/excess cuts code-only | **FIXED** — catalog-driven positional cross-match (2″, tic-keyed, targets+controls), ambiguity flagged, missing cross-match RAISES, cuts registered in protocol v3.2 |
| 13 | Grid anchored at each series' t0; offset series yield zero pairs; double binning | **FIXED** — epoch-anchored bins, integer-index alignment on raw series; offset property test |
| 14 | H1 mathematically unreachable (p floor 0.00498 > Bonferroni ≤0.00333); gate omitted veto/HD/cadence | **FIXED** — global pair-ensemble test (floor 1/201 < α=0.01 at any pair count); all conditions explicit, absent inputs = FALSE |
| 15 | Upper bound = bootstrap mean of zero-truncated excesses | **FIXED** — one-sided 95% upper confidence bound on mean untruncated excess, pair bootstrap ⊕ surrogate spread, dependence caveat stated |
| 16 | Min-max symbolisation vs MAD protocol (mesh + MI + injections renormalisation) | **FIXED** — MAD ±5σ everywhere; symbol sequences pass through |
| 17 | NCD larger-is-extreme, misnamed | **FIXED** — `ncd_halves`, smaller-is-extreme |
| 18 | NANOGrav generic float-token parsing, basename collisions, duplicates, no caps, files[0] assumed | **FIXED** — strict parser, ambiguous tables rejected, content-hash dedupe/ids, size caps, single-tarball selection |
| 19 | No tests/CI/lockfile | **FIXED** — Hypothesis property tests, GitHub Actions CI, requirements + lock |
| 20 | Stale register text (`run_study_v2.py does not exist`) | **FIXED** — this section; residual limits below updated |

Residual limits after v3.2: still zero outcome data; catalog_v2.csv never
produced; Gaia DR4 sync and NANOGrav ingest unproven live from this machine;
HD-aware null, product/cadence controls and pixel vetting remain unimplemented
inputs, so `h1_accepted` cannot become true until they exist; pair bootstrap
understates dependence between pairs sharing a series.
