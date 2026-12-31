# mesh-v3 — B70 Workstation Runbook

**Branch:** `experiment/mesh-v3`
**Protocol:** `config/protocol_v3_mesh.json` (v3.0.0-mesh, sha256 `25009b3a…`)
**Status:** new, pre-registered, independent experiment. Does **not** reinstate
the withdrawn Phase 1/2 detection claims. `config/protocol.json` (v2.0.0) is
frozen and untouched.

## What this experiment tests

A narrower, falsifiable hypothesis on datasets **not** used in the falsified
analysis:

- **WP1** — wider TESS/Kepler baseline + Gaia DR4 epoch-astrometry blend veto
- **WP2** — CHIME/FRB Catalog 2 + NANOGrav 15yr residuals vs ≥1000 surrogates
  per source, with NCD / LZ76 / mutual information
- **WP3** — cross-source cross-correlation ("mesh") matrix, zero-lag contrast,
  upper bound if null

**H0 stands ⇒ report an upper limit.** Detection language, "quantum network",
"FTL" and "intelligent" framing are prohibited in outputs.

## Verified data sources (checked 2026-12-10)

| Source | Endpoint | Verified |
|---|---|---|
| CHIME/FRB Catalog 2 | `assets.chime-frb.ca/catalogs/catalog2/releases/20251231/data/chimefrbcat2.csv` | 4 MB, 4539 events |
| NANOGrav 15yr v2.1.0 | `zenodo.org/api/records/16051178` (DOI 10.5281/zenodo.16051178) | 639 MB tar.gz, 68 MSPs |
| Gaia DR4 | `gaia.aip.de/tap/` — `gaiadr4.gaia_source`, `gaiadr4.all_source_astrometry` | released 2026-12-02 |

Gaia ESA TAP (`gea.esac.esa.int`) times out from the Chromebook; **Gaia@AIP is
reachable**, so WP1 can run from either machine. Gaia DR4 `epoch_astrometry` is
a ~62 TB DataLink product — retrieval is **targeted per source_id only**, never
bulk.

## Step 0 — get on the branch

```bash
cd ~/entropy-anomaly-seti
git fetch origin
git checkout experiment/mesh-v3
git reset --hard origin/experiment/mesh-v3
git log --oneline -1
source venv_workstation/bin/activate
pip install "numpy>=1.24" "scipy>=1.10"
```

## Step 1 — offline gates (no network)

```bash
python3 pipeline/mesh_v3.py --self-test     # must print ALL OFFLINE SELF-TESTS PASSED
python3 pipeline/mesh_v3.py --dry-run       # protocol, hash, endpoints
```

The self-test is the important one. It checks the **dynamic-range guard**: if
NCD / LZ76 / MI cannot distinguish a structured window from noise, the method is
invalid and `--analyze` will refuse to interpret. That guard is what was missing
from the falsified analysis.

## Step 2 — ingest

```bash
python3 pipeline/mesh_v3.py --ingest --source chime
python3 pipeline/mesh_v3.py --ingest --source nanograv     # 639 MB download, MD5-verified
python3 pipeline/mesh_v3.py --ingest --source gaia_dr4
# or all three:
python3 pipeline/mesh_v3.py --ingest --source all
```

Network failures **RAISE**; nothing is fabricated or imputed. Every series row
carries `provenance`, `protocol_sha256`, `query_utc`, `dataset_version`.

NANOGrav is the long step (639 MB). Its MD5 is checked against the Zenodo record
before any extraction; residual ASCII tables with ≥16 values are written to
`data/mesh_v3/`.

## Step 3 — analyze

```bash
python3 pipeline/mesh_v3.py --analyze
python3 pipeline/mesh_v3.py --validate-only
```

Outputs:
- `results/mesh_v3_analysis.csv` — per-series, per-statistic empirical p
- `results/mesh_v3_xcorr.csv` — full pair matrix (not a selected maximum)
- `results/mesh_v3_summary.json` — trials factor, BH + global rejections, verdict

`empirical_p = (1+k)/(1+N)`, lower-bounded, never zero. `h1_accepted` requires
**every** pre-registered condition: global trials-corrected rejection **AND** WP3
mesh actually tested (≥1 pair) **AND** ≥1000 surrogates everywhere. With only one
series the summary reports `mesh_wp3_tested: false` and H0 stands.

## Step 4 — send me the output

Paste `--self-test`, `--ingest`, `--analyze` and `--validate-only` output, plus
`results/mesh_v3_summary.json`. On failure, paste the full traceback.

## Known limits (honest)

- `tess_mesh_scanner.py` from the proposal does **not** exist in this repo; this
  rev is built on the actual pipeline files.
- Light-travel-time-compensated lags require distances, which are unavailable for
  FRBs and for blank-field entries. WP3 currently runs the **zero-lag contrast
  only**, with that limitation recorded in every pair row. It is a lag-scan
  contrast, not a claim about superluminal coordination.
- WP1's TESS/Kepler photometry widening is represented by the Gaia DR4 veto
  table; the lightkurve baseline widening itself is the next implementation step.
- Dynamic spectra for CHIME are ingested only where publicly released; the CSV
  provides the time series used here.

## Files

- `config/protocol_v3_mesh.json` — new frozen pre-registration
- `pipeline/mesh_v3.py` — entry point (`--self-test`, `--dry-run`, `--ingest`,
  `--analyze`, `--validate-only`)
- `MESH_V3_RUNBOOK.md` — this file
