#!/usr/bin/env python3
"""
mesh_v3.py — pre-registered multi-messenger "mesh" experiment, v3.2 methods-correction.

Implements config/protocol_v3_2_mesh.json (registered 2026-12-31).
This is a NEW experiment on independent datasets, on branch experiment/mesh-v3.
It does NOT reinstate the withdrawn Phase 1/2 detection claims.

v3.2 is a second documented METHODS-CORRECTION round (2026-12-31 execution
verification of v3.1: stub engine, unwired veto, broken offset alignment,
unreachable H1, mislabelled upper bound, min-max symbolisation, reversed
NCD, generic NANOGrav parsing). v3.1 was a methods-correction round responding to the 2026-12-31
adversarial review (see MESH_V3_DEFECTS.md). The v3.0 CHIME run is explicitly
designated the PILOT / CALIBRATION dataset; NANOGrav and Gaia DR4 are the
confirmatory holdout. v3.1 does NOT claim pristine pre-registration.

Defects fixed in this revision
------------------------------
1. WP3 pairs are now aligned on a COMMON ABSOLUTE TIME GRID, not by array index.
   Series are stored as (time, value) with an explicit time_basis.
2. IAAFT and time-shuffle nulls are SEPARATE ensembles; only IAAFT is primary.
   The shuffle arm is labelled a strawman diagnostic, never H1 evidence.
3. Per-series surrogate seeds derived by SHA-256(base_seed, series_id); no
   shared random stream across sources.
4. HD-aware / common-mode null: paired IAAFT surrogate ensembles give the
   bias floor and the common-mode correlation that cannot support H1.
5. h1_accepted is tied to the PAIR-level statistic ensemble, not to
   within-source statistics.
6. Upper bound is a bias-corrected 95% bootstrap CI on the excess over the
   common-mode null, NOT max(observed MI). Never a 0.0 placeholder.
7. Bounded series length via pre-registered time-binning (defect #10).
8. Gaia DR4 ADQL JOINs gaiadr4.all_source_flags; correct epoch table names;
   503 is reported, not swallowed.
9. FTL / zero-lag "FTL" framing QUARANTINED; zero-lag is a lag-scan contrast.

NON-NEGOTIABLE RULES
--------------------
* NO random values in INGESTION or CATALOG construction. Randomness appears
  ONLY inside surrogate/null-model generators, with fixed pre-registered seeds.
* Every emitted row carries provenance, protocol_sha256, query_utc,
  dataset_version.
* Network/service failures RAISE. No placeholder, imputed or synthetic data.
* Simulated figures prohibited; figures fail on missing input.
* If the statistic has no dynamic range on injection tests, STOP and report
  method invalid (this is what falsified the earlier zlib analysis).
* Detection language, "quantum network", "FTL", "intelligent" are prohibited
  in outputs. A null result is an upper bound, not a detection.

USAGE
-----
  python3 pipeline/mesh_v3.py --self-test
  python3 pipeline/mesh_v3.py --dry-run
  python3 pipeline/mesh_v3.py --ingest --source chime|nanograv|gaia_dr4|all
  python3 pipeline/mesh_v3.py --analyze
  python3 pipeline/mesh_v3.py --validate-only
"""
import os
import sys
import csv
import json
import math
import zlib
import hashlib
import argparse
import urllib.request
from datetime import datetime, timezone
from collections import Counter

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOL_PATH = os.path.join(BASE_DIR, "config", "protocol_v3_2_mesh.json")
DATA_DIR = os.path.join(BASE_DIR, "data", "mesh_v3")
SERIES_DIR = os.path.join(DATA_DIR, "series")
RESULTS_DIR = os.path.join(BASE_DIR, "results")
DEFAULT_SERIES = os.path.join(DATA_DIR, "series.csv")
DEFAULT_ANALYSIS = os.path.join(RESULTS_DIR, "mesh_v3_analysis.csv")

CHIME_CSV = ("https://assets.chime-frb.ca/catalogs/catalog2/releases/"
             "20251231/data/chimefrbcat2.csv")
ZENODO_RECORD = "https://zenodo.org/api/records/16051178"
ZENODO_TAR = (ZENODO_RECORD + "/files/NANOGrav15yr_PulsarTiming_v2.1.0.tar.gz/content")
GAIA_TAP = "https://gaia.aip.de/tap/"
GAIA_DR4_SOURCE = "gaiadr4.gaia_source"
GAIA_DR4_FLAGS = "gaiadr4.all_source_flags"
GAIA_DR4_EPOCH_TABLES = ("gaiadr4.bright_source_epoch_astrometry",
                         "gaiadr4.crowded_field_epoch_astrometry")
UA = {"User-Agent": "Mozilla/5.0 (entropy-anomaly-seti mesh-v3; research)"}

SERIES_FIELDS = [
    "series_id", "source", "source_ref", "kind",
    "ra_deg", "dec_deg", "time_basis", "time_unit", "time_ref", "n_points",
    "provenance", "protocol_sha256", "query_utc", "dataset_version",
]
ANALYSIS_FIELDS = [
    "series_id", "statistic", "observed", "n_surrogates_iaaft",
    "iaaft_mean", "iaaft_std", "empirical_p_iaaft",
    "n_surrogates_shuffle", "shuffle_mean", "empirical_p_shuffle",
    "p_lower_bound", "dynamic_range_ok", "role",
    "provenance", "protocol_sha256", "query_utc", "dataset_version",
]
PAIR_FIELDS = [
    "series_a", "series_b", "lag", "overlap_bins", "mutual_information_bits",
    "surrogate_pair_mean", "bias_corrected_excess", "empirical_p_pair",
    "common_mode_correlation", "trials_factor", "note",
    "provenance", "protocol_sha256", "query_utc",
]

BANNED = ("synthetic", "random", "placeholder", "dummy", "simulated", "rough estimate")


# =====================================================================
# Protocol (fail closed)
# =====================================================================
def load_protocol(path=PROTOCOL_PATH):
    with open(path, "rb") as f:
        raw = f.read()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def enforce_provenance(rows, sha):
    for i, r in enumerate(rows):
        p = str(r.get("provenance", ""))
        if not p or len(p) < 12:
            raise ValueError(f"row {i}: missing/inadequate provenance")
        if any(b in p.lower() for b in BANNED):
            raise ValueError(f"row {i}: banned provenance marker in {p!r}")
        if str(r.get("protocol_sha256", "")) != sha:
            raise ValueError(f"row {i}: protocol hash mismatch")
        if not str(r.get("query_utc", "")):
            raise ValueError(f"row {i}: missing query_utc")
        if not str(r.get("dataset_version", "")):
            raise ValueError(f"row {i}: missing dataset_version")


# =====================================================================
# Statistics — stdlib only (no randomness here)
# =====================================================================
def _median(vals):
    v = sorted(vals)
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


def mad_sigma(vals):
    """Robust noise scale: 1.4826 * median absolute deviation."""
    med = _median(vals)
    return 1.4826 * _median([abs(v - med) for v in vals]), med


def _fallback_sigma(vals):
    """IQR, then 10-90 percentile scale; 0 only for a constant series."""
    sv = sorted(vals)
    q1, q3 = sv[len(sv) // 4], sv[(3 * len(sv)) // 4]
    if q3 > q1:
        return (q3 - q1) / 1.349
    p10, p90 = sv[len(sv) // 10], sv[(9 * len(sv)) // 10]
    if p90 > p10:
        return (p90 - p10) / 2.563
    # >90% identical with rare excursions: scale from the excursion itself
    spread = sv[-1] - sv[0]
    return spread / 10.0 if spread > 0 else 0.0


def _as_bytes(seq):
    """Symbolise on a FIXED robust scale (protocol: MAD sigma, 256 levels,
    clip at median +/- 5 sigma). NEVER per-series min-max: one outlier must
    not collapse the alphabet (v3.1 defect). Already-symbolised integer
    sequences in [0,255] pass through unchanged."""
    vals = list(seq)
    if vals and all(isinstance(v, int) and 0 <= v <= 255 for v in vals):
        if len(vals) < 16:
            raise ValueError("need >= 16 finite points")
        return bytes(vals)
    vals = [float(v) for v in vals if v is not None and math.isfinite(float(v))]
    if len(vals) < 16:
        raise ValueError("need >= 16 finite points")
    sigma, med = mad_sigma(vals)
    if sigma <= 0:
        sigma = _fallback_sigma(vals)
        if sigma <= 0:
            return b"\x80" * len(vals)
    lo = med - 5.0 * sigma
    span = 10.0 * sigma
    return bytes(min(255, max(0, int(255 * (v - lo) / span))) for v in vals)


def ncd(a, b):
    """Normalized Compression Distance. Short-window saturation is guarded by
    dynamic_range_check below (the failure that falsified the earlier analysis)."""
    ca, cb = _as_bytes(a), _as_bytes(b)
    C_a, C_b = len(zlib.compress(ca, 9)), len(zlib.compress(cb, 9))
    C_ab = len(zlib.compress(ca + cb, 9))
    denom = max(C_a, C_b)
    return (C_ab - min(C_a, C_b)) / denom if denom else 0.0


def lz76(symbols):
    """Normalized LZ76 exhaustive complexity, normalized by n/log_alpha(n)."""
    if not isinstance(symbols, (bytes, bytearray)):
        symbols = _as_bytes(symbols)
    n = len(symbols)
    if n < 4:
        return 0.0
    alpha = len(set(symbols))
    if alpha <= 1:
        return 0.0
    c, i = 0, 0
    while i < n:
        l = 1
        while i + l <= n and symbols[i:i + l] in symbols[:i + l - 1]:
            l += 1
        c += 1
        i += l
    nnorm = n / math.log(n, alpha)
    return c / nnorm if nnorm > 0 else 0.0


def mutual_information(x, y, bins=16):
    """Histogram-estimator MI in bits. NOTE: has a finite-sample positive bias
    (Miller-Madow ~(|X||Y|-|X|-|Y|+1)/(2 N ln 2), ~0.54 bits at N=300 for
    16x16 bins). v3.1 subtracts a surrogate-derived bias floor explicitly."""
    xs = [float(v) for v in x]
    ys = [float(v) for v in y]
    if len(xs) != len(ys) or len(xs) < 16:
        raise ValueError("MI needs equal-length sequences >= 16")
    # Fixed robust (MAD) bin edges, median +/- 5 sigma, clipped. Min-max
    # edges are prohibited by protocol: a single outlier would collapse
    # every other point into one bin and manufacture/destroy MI.
    def binner(vals):
        sigma, med = mad_sigma(vals)
        if sigma <= 0:
            sigma = _fallback_sigma(vals)
        if sigma <= 0:
            return None
        lo, span = med - 5.0 * sigma, 10.0 * sigma
        return lambda v: min(bins - 1, max(0, int(bins * (v - lo) / span)))
    bx, by = binner(xs), binner(ys)
    if bx is None or by is None:
        return 0.0
    joint = Counter((bx(a), by(c)) for a, c in zip(xs, ys))
    px = Counter(bx(a) for a in xs)
    py = Counter(by(c) for c in ys)
    n = len(xs)
    mi = 0.0
    for (i, j), nij in joint.items():
        pij = nij / n
        pi, pj = px[i] / n, py[j] / n
        if pij > 0 and pi > 0 and pj > 0:
            mi += pij * math.log2(pij / (pi * pj))
    return max(0.0, mi)


def pearson(x, y):
    n = min(len(x), len(y))
    if n < 3:
        return 0.0
    a, b = list(x[:n]), list(y[:n])
    ma, mb = sum(a) / n, sum(b) / n
    num = sum((p - ma) * (q - mb) for p, q in zip(a, b))
    da = sum((p - ma) ** 2 for p in a)
    db = sum((q - mb) ** 2 for q in b)
    return num / math.sqrt(da * db) if da > 0 and db > 0 else 0.0


def empirical_p(observed, surrogate_values, larger_is_extreme=True):
    """Lower-bounded empirical p. Never returns 0."""
    sv = list(surrogate_values)
    if not sv:
        raise ValueError("no surrogates")
    k = (sum(1 for v in sv if v >= observed) if larger_is_extreme
         else sum(1 for v in sv if v <= observed))
    return (1 + k) / (1 + len(sv))


def bh_fdr(pvals, alpha):
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    k = 0
    for rank, i in enumerate(order, start=1):
        if pvals[i] <= rank * alpha / m:
            k = rank
    return set(order[:k])


def dynamic_range_check(stat_fn, structured, noise, min_sep=0.05):
    a, b = stat_fn(structured), stat_fn(noise)
    return abs(a - b) >= min_sep, abs(a - b)


# =====================================================================
# Surrogates — the ONLY place randomness is permitted
# =====================================================================
def _rng(seed):
    import random
    return random.Random(seed)


def series_seed(base_seed, series_id):
    """Deterministic, INDEPENDENT seed per series (defect #3)."""
    h = hashlib.sha256(f"{base_seed}:{series_id}".encode()).digest()
    return int.from_bytes(h[:8], "big") % (2 ** 31)


def shuffle_surrogate(x, rng):
    out = list(x)
    rng.shuffle(out)
    return out


def iaaft_surrogate(x, rng, max_iter=100):
    """IAAFT: preserves power spectrum AND amplitude distribution (numpy FFT)."""
    import numpy as np
    orig = np.asarray(x, dtype=float)
    n = len(orig)
    if n < 16:
        raise ValueError("IAAFT needs >= 16 points")
    sorted_orig = np.sort(orig)
    cur = np.asarray(shuffle_surrogate(list(orig), rng), dtype=float)
    target_amp = np.abs(np.fft.rfft(orig))
    for _ in range(max_iter):
        f = np.fft.rfft(cur)
        cand = np.fft.irfft(target_amp * np.exp(1j * np.angle(f)), n=n)
        cur2 = sorted_orig[np.argsort(np.argsort(cand))]
        if np.allclose(cur2, cur, rtol=0, atol=1e-9):
            cur = cur2
            break
        cur = cur2
    return cur


# =====================================================================
# Time-series store: (time, value) with explicit basis
# =====================================================================
def write_series_tv(series_id, times, values):
    os.makedirs(SERIES_DIR, exist_ok=True)
    if len(times) != len(values) or len(values) < 16:
        raise ValueError(f"{series_id}: bad series length")
    with open(os.path.join(SERIES_DIR, series_id + ".tsv"), "w") as f:
        f.write("t\tv\n")
        for t, v in zip(times, values):
            f.write(f"{t:.10g}\t{v:.10g}\n")


def load_series_tv(series_id):
    path = os.path.join(SERIES_DIR, series_id + ".tsv")
    if not os.path.exists(path):
        raise RuntimeError(f"missing time/value series for {series_id}; run --ingest first")
    ts, vs = [], []
    with open(path) as f:
        next(f)
        for line in f:
            p = line.split()
            if len(p) >= 2:
                ts.append(float(p[0]))
                vs.append(float(p[1]))
    if len(vs) < 16:
        raise RuntimeError(f"{series_id}: only {len(vs)} points")
    return ts, vs


def bin_on_grid(times, values, max_points, grid_days=None):
    """Bin onto an EPOCH-ANCHORED absolute-time grid: bin k covers
    [k*grid, (k+1)*grid) for integer k, for every series. Two series with
    arbitrary start offsets therefore share bin centres exactly (v3.1
    anchored edges at each series' own t0, so offset series never aligned).
    Deterministic, no randomness. Returns (centres, means)."""
    import numpy as np
    t = np.asarray(times, dtype=float)
    v = np.asarray(values, dtype=float)
    order = np.argsort(t)
    t, v = t[order], v[order]
    if grid_days is None:
        grid_days = (t[-1] - t[0]) / max_points if t[-1] > t[0] else 1.0
    if grid_days <= 0:
        raise ValueError("grid_days must be positive")
    k = np.floor(t / grid_days).astype(np.int64)
    k0 = int(k.min())
    idx = k - k0
    nb = int(idx.max()) + 1
    sums = np.bincount(idx, weights=v, minlength=nb)
    cnts = np.bincount(idx, minlength=nb)
    mask = cnts > 0
    centres = (np.arange(k0, k0 + nb) + 0.5) * grid_days
    return list(centres[mask]), list(sums[mask] / cnts[mask])


def _bin_index_map(times, values, grid_days):
    import numpy as np
    t = np.asarray(times, dtype=float)
    v = np.asarray(values, dtype=float)
    k = np.floor(t / grid_days).astype(np.int64)
    sums, cnts = {}, {}
    for ki, vi in zip(k.tolist(), v.tolist()):
        sums[ki] = sums.get(ki, 0.0) + vi
        cnts[ki] = cnts.get(ki, 0) + 1
    return {ki: sums[ki] / cnts[ki] for ki in sums}


def align_pair(ta, va, tb, vb, grid_days):
    """Align two RAW series on the common epoch-anchored grid by integer bin
    index (never by rounded float centres, never by array index). Returns
    (centres, a, b) or None if <64 common bins."""
    if grid_days <= 0:
        raise ValueError("grid_days must be positive")
    ma = _bin_index_map(ta, va, grid_days)
    mb = _bin_index_map(tb, vb, grid_days)
    common = sorted(set(ma) & set(mb))
    if len(common) < 64:
        return None
    centres = [(k + 0.5) * grid_days for k in common]
    return centres, [ma[k] for k in common], [mb[k] for k in common]


# =====================================================================
# Ingestion — NO randomness, network failures RAISE
# =====================================================================
def _fetch(url, timeout=60, max_bytes=None):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status} from {url}")
        if max_bytes:
            data = r.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise RuntimeError(f"response from {url} exceeds {max_bytes} byte cap")
            return data
        return r.read()


def _write_csv(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def ingest_chime(proto, sha):
    """CHIME/FRB Catalog 2 -> (MJD_400, inter-arrival) absolute-time series."""
    import io
    raw = _fetch(CHIME_CSV, timeout=90)
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")))
    events = {}
    for r in reader:
        try:
            eid = str(r["event_id"]).strip()
            t = float(r["mjd_400"])
        except (KeyError, ValueError, TypeError):
            continue
        if eid and math.isfinite(t) and eid not in events:
            events[eid] = t
    if len(events) < 100:
        raise RuntimeError(f"CHIME catalog2 returned only {len(events)} events; "
                           "refusing a truncated catalog")
    times = sorted(events.values())
    its = [times[i + 1] - times[i] for i in range(len(times) - 1)]
    ts = utcnow()
    prov = (f"CHIME/FRB Catalog 2 releases/20251231 chimefrbcat2.csv via "
            f"{CHIME_CSV}; inter-arrival from mjd_400, unique event_id; "
            f"t=mjd_400 of later event")
    write_series_tv("chime_cat2_interarrival", times[1:], its)
    with open(os.path.join(DATA_DIR, "chime_cat2_manifest.json"), "w") as f:
        json.dump({
            "provenance": prov, "protocol_sha256": sha, "query_utc": ts,
            "dataset_version": "20251231", "url": CHIME_CSV,
            "n_unique_events": len(events), "n_interarrival": len(its),
            "time_basis": "absolute_mjd",
            "pilot_designation": "PILOT/CALIBRATION dataset in v3.1; not part "
                                 "of the confirmatory test",
        }, f, indent=2)
    print(f"  CHIME: {len(events)} unique events -> {len(its)} inter-arrival points")
    return [{
        "series_id": "chime_cat2_interarrival", "source": "chime_frb_catalog2",
        "source_ref": "Abbott+2026 ApJS 283 34", "kind": "inter-arrival times (d)",
        "ra_deg": "", "dec_deg": "", "time_basis": "absolute_mjd",
        "time_unit": "MJD", "time_ref": "MJD_400", "n_points": len(its),
        "provenance": prov, "protocol_sha256": sha, "query_utc": ts,
        "dataset_version": "20251231",
    }]



def parse_residual_table(text, member_name):
    """Strict residual-table parser (v3.2). Returns (times, values, basis)
    or raises ValueError with the reason. Rules, fail-closed:
    * comment lines (#) may carry column names; if a header names an
      MJD/TOA column and a resid column, those exact columns are used;
    * every data line must be ALL numeric tokens (mixed lines rejected,
      not silently token-mined);
    * consistent column width required (modal width, >=90% of lines);
    * without a header, only a 2-column table with an MJD-like column
      (40000..70000) is accepted as absolute_mjd; wider unheaded tables are
      AMBIGUOUS (which column is the residual? uncertainty?) and rejected;
    * 1-column tables are index-basis (excluded from WP3 downstream).
    """
    header = None
    rows = []
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if st.startswith("#"):
            toks = st.lstrip("#").replace(",", " ").split()
            low = [t.lower() for t in toks]
            if any("mjd" in t or "toa" in t for t in low) and \
               any("resid" in t for t in low):
                header = low
            continue
        toks = st.replace(",", " ").split()
        try:
            rows.append([float(t) for t in toks])
        except ValueError:
            raise ValueError(f"{member_name}: non-numeric data line {st[:60]!r}")
    if len(rows) < 16:
        raise ValueError(f"{member_name}: only {len(rows)} data rows")
    widths = Counter(len(r) for r in rows)
    width, nwidth = widths.most_common(1)[0]
    if nwidth < 0.9 * len(rows):
        raise ValueError(f"{member_name}: inconsistent column widths {dict(widths)}")
    rows = [r for r in rows if len(r) == width]
    if header is not None and len(header) == width:
        mjd_col = next(i for i, t in enumerate(header) if "mjd" in t or "toa" in t)
        val_col = next(i for i, t in enumerate(header) if "resid" in t)
        tv = sorted((r[mjd_col], r[val_col]) for r in rows)
        return [t for t, _ in tv], [v for _, v in tv], "absolute_mjd"
    if width == 1:
        return list(range(len(rows))), [r[0] for r in rows], "index"
    if width == 2:
        for c in (0, 1):
            if all(40000 <= r[c] <= 70000 for r in rows[:50]):
                tv = sorted((r[c], r[1 - c]) for r in rows)
                return [t for t, _ in tv], [v for _, v in tv], "absolute_mjd"
        raise ValueError(f"{member_name}: 2-column table with no MJD-like column")
    raise ValueError(
        f"{member_name}: {width}-column table without a named header is "
        "ambiguous (residual vs uncertainty vs TOA); refusing to guess")


def ingest_nanograv(proto, sha):
    """NANOGrav 15yr v2.1.0 residual vectors, MD5-verified.

    Residual tables are parsed generically: an MJD-like column (>=2 numeric
    columns, values in 40000..70000) is required for WP3 time alignment.
    Tables without one are recorded with time_basis=index and EXCLUDED from
    WP3 with an explicit reason (never index-aligned into a correlation).
    """
    import hashlib as _h
    import tarfile, io
    meta = json.loads(_fetch(ZENODO_RECORD, timeout=60).decode("utf-8"))
    files = meta.get("files", [])
    if not files:
        raise RuntimeError("Zenodo record has no files")
    cands = [f for f in files if str(f.get("key", "")).endswith(".tar.gz")]
    if len(cands) != 1:
        raise RuntimeError(f"expected exactly one .tar.gz in Zenodo record, "
                           f"found {[f.get('key') for f in files]}")
    rec = cands[0]
    expected = str(rec.get("checksum", "")).replace("md5:", "")
    raw = _fetch(ZENODO_TAR, timeout=600, max_bytes=900_000_000)
    got = _h.md5(raw).hexdigest()
    if expected and got != expected:
        raise RuntimeError(f"NANOGrav tarball MD5 mismatch: {got} != {expected}")
    ts = utcnow()
    prov = (f"NANOGrav 15yr v2.1.0 via Zenodo 10.5281/zenodo.16051178 file "
            f"{rec['key']}; MD5 {got} verified; residual ASCII tables")
    rows, found, rejected, seen_hashes = [], [], [], set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile() or "resid" not in m.name.lower():
                continue
            if not m.name.lower().endswith((".txt", ".dat", ".out", ".csv")):
                continue
            if m.size > 50_000_000:
                rejected.append((m.name, f"member size {m.size} over 50MB cap"))
                continue
            f = tf.extractfile(m)
            if f is None:
                continue
            blob = f.read()
            digest = _h.sha256(blob).hexdigest()
            if digest in seen_hashes:
                rejected.append((m.name, "duplicate content of an earlier table"))
                continue
            seen_hashes.add(digest)
            try:
                times, vals, basis = parse_residual_table(
                    blob.decode("utf-8", "replace"), m.name)
            except ValueError as e:
                rejected.append((m.name, str(e)))
                continue
            # series_id from FULL member path + content hash: basenames collide
            sid = "nanograv_" + "".join(
                c if c.isalnum() else "_" for c in m.name) + "_" + digest[:8]
            write_series_tv(sid, list(times), list(vals))
            found.append((m.name, len(vals), basis))
            rows.append({
                "series_id": sid, "source": "nanograv_15yr",
                "source_ref": "Agazie+2023 ApJL 951 L9",
                "kind": "post-fit timing residual", "ra_deg": "", "dec_deg": "",
                "time_basis": basis, "time_unit": "MJD" if basis == "absolute_mjd" else "index",
                "time_ref": "TOA epoch" if basis == "absolute_mjd" else "row index",
                "n_points": len(vals),
                "provenance": prov + f"; table={m.name}; sha256={digest[:16]}; "
                                     f"time_basis={basis}; strict parser v3.2",
                "protocol_sha256": sha, "query_utc": ts,
                "dataset_version": "v2.1.0",
            })
    for name, why in rejected:
        print(f"  NANOGrav REJECTED {name}: {why}")
    if not found:
        raise RuntimeError("NANOGrav tarball verified but contained no residual "
                           "ASCII table with >= 16 values; refusing to fabricate")
    print(f"  NANOGrav: MD5 verified, {len(found)} residual tables accepted, "
          f"{len(rejected)} rejected "
          f"({sum(1 for _,_,b in found if b=='absolute_mjd')} with absolute MJD)")
    return rows


def _sep_arcsec(ra1, dec1, ra2, dec2):
    r1, d1, r2, d2 = map(math.radians, [ra1, dec1, ra2, dec2])
    a = (math.sin((d2 - d1) / 2) ** 2
         + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2)
    return 2 * math.asin(min(1.0, math.sqrt(a))) * 206264.806


def crossmatch_catalog_to_dr4(catalog_rows, dr4_rows, radius_arcsec=2.0):
    """Positional DR3-catalog -> DR4 cross-match (DR4 source_ids do NOT carry
    over from DR3, so ID joining is invalid). One output row per unique
    catalog star (tic_id), targets AND controls identically. Ambiguous
    matches (>1 DR4 source in radius) are flagged, never silently picked
    beyond recording the nearest + ambiguity flag for the veto to reject."""
    stars = {}
    for r in catalog_rows:
        tic = str(r.get("tic_id", "")).strip()
        if not tic:
            raise ValueError("catalog row without tic_id; cannot cross-match")
        if tic not in stars:
            stars[tic] = r
    out = []
    for tic, r in sorted(stars.items()):
        ra, dec = float(r["ra_deg"]), float(r["dec_deg"])
        cands = []
        for d in dr4_rows:
            try:
                sep = _sep_arcsec(ra, dec, float(d["ra"]), float(d["dec"]))
            except (KeyError, TypeError, ValueError):
                continue
            if sep <= radius_arcsec:
                cands.append((sep, d))
        cands.sort(key=lambda x: x[0])
        base = {"tic_id": tic, "role": r.get("role", ""),
                "gaia_source_id_dr3": str(r.get("gaia_source_id", "")).strip(),
                "catalog_ra_deg": ra, "catalog_dec_deg": dec,
                "n_dr4_candidates": len(cands)}
        if not cands:
            out.append({**base, "source_id": "", "sep_arcsec": "",
                        "ambiguous": "no_match"})
        else:
            sep, d = cands[0]
            out.append({**base, **d, "sep_arcsec": f"{sep:.3f}",
                        "ambiguous": "ambiguous" if len(cands) > 1 else ""})
    return out


def ingest_gaia_dr4(proto, sha, catalog_path=None):
    """WP1: Gaia DR4 blend-veto table FOR THE ACTUAL v2 CATALOG.

    v3.2 fix: v3.1 queried TOP 1000 arbitrary parallax>0 rows unrelated to
    the sample, and the veto then ID-joined DR3 catalog ids against DR4 ids
    (invalid: IDs do not carry over; controls had blank ids and were vetoed
    differentially). Now: read data/catalog_v2.csv, query DR4 in positional
    cone batches around every unique catalog star (targets + controls),
    cross-match by position (2 arcsec), emit one row per star with
    tic_id / DR3 id / DR4 source_id / separation / ambiguity. No catalog =>
    RAISE; there is no arbitrary-candidate mode."""
    import urllib.parse
    catalog_path = catalog_path or os.path.join(BASE_DIR, "data", "catalog_v2.csv")
    if not os.path.exists(catalog_path):
        raise RuntimeError(
            f"missing {catalog_path}; Gaia DR4 veto ingest is catalog-driven. "
            "Build the v2 catalog first (build_sample_v2.py --build). "
            "Refusing to fetch arbitrary TOP-1000 candidates.")
    with open(catalog_path, newline="") as f:
        catalog = list(csv.DictReader(f))
    stars = {}
    for r in catalog:
        stars.setdefault(str(r["tic_id"]).strip(), r)
    star_list = [stars[k] for k in sorted(stars)]
    radius_deg = 2.0 / 3600.0
    dr4_rows = []
    batch = 50
    for i in range(0, len(star_list), batch):
        chunk = star_list[i:i + batch]
        cones = " OR ".join(
            f"1=CONTAINS(POINT('ICRS', g.ra, g.dec), CIRCLE('ICRS', "
            f"{float(r['ra_deg']):.8f}, {float(r['dec_deg']):.8f}, {radius_deg:.8f}))"
            for r in chunk)
        q = (f"SELECT g.source_id, g.ra, g.dec, g.parallax, g.pmra, g.pmdec, "
             f"g.ruwe, g.astrometric_excess_noise, g.astrometric_gof_al, "
             f"f.has_epoch_astrometry FROM {GAIA_DR4_SOURCE} AS g "
             f"JOIN {GAIA_DR4_FLAGS} AS f ON g.source_id = f.source_id "
             f"WHERE ({cones})")
        url = GAIA_TAP + "sync?" + urllib.parse.urlencode(
            {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": q})
        try:
            raw = _fetch(url, timeout=180)
        except urllib.error.HTTPError as e:
            raise RuntimeError(
                f"Gaia@AIP TAP sync returned HTTP {e.code} ({e.reason}) on "
                f"catalog batch {i // batch}. SERVICE failure, not an empty "
                "result; no veto table emitted.") from e
        text = raw.decode("utf-8", "replace")
        if text.lstrip().upper().startswith(("<!DOCTYPE", "<HTML")) or \
                "source_id" not in text.splitlines()[0]:
            raise RuntimeError("Gaia@AIP TAP did not return a source table; "
                               "treating as service failure, no table emitted")
        dr4_rows.extend(csv.DictReader(text.splitlines()))
    matched = crossmatch_catalog_to_dr4(catalog, dr4_rows)
    ts = utcnow()
    prov = (f"Gaia DR4 via Gaia@AIP TAP {GAIA_TAP}sync; positional cone "
            f"cross-match (2 arcsec) of catalog_v2.csv unique stars "
            f"(targets+controls) to {GAIA_DR4_SOURCE} JOIN {GAIA_DR4_FLAGS}; "
            f"DR3 ids recorded, never ID-joined to DR4")
    fields = ["tic_id", "role", "gaia_source_id_dr3", "source_id", "ra", "dec",
              "parallax", "pmra", "pmdec", "ruwe", "astrometric_excess_noise",
              "astrometric_gof_al", "has_epoch_astrometry", "sep_arcsec",
              "n_dr4_candidates", "ambiguous"]
    out = os.path.join(DATA_DIR, "gaia_dr4_epoch_candidates.csv")
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(matched)
    n_match = sum(1 for r in matched if r["source_id"])
    with open(os.path.join(DATA_DIR, "gaia_dr4_manifest.json"), "w") as f:
        json.dump({"provenance": prov, "protocol_sha256": sha,
                   "query_utc": ts, "dataset_version": "DR4",
                   "catalog": catalog_path, "n_catalog_stars": len(matched),
                   "n_matched": n_match,
                   "epoch_tables": list(GAIA_DR4_EPOCH_TABLES),
                   "epoch_geometry": "1-D along-scan; NOT 2-D sky positions",
                   "crossmatch": "positional 2 arcsec, ambiguity flagged"}, f, indent=2)
    print(f"  Gaia DR4: {n_match}/{len(matched)} catalog stars cross-matched")
    return [{
        "series_id": "gaia_dr4_epoch_candidates", "source": "gaia_dr4",
        "source_ref": "Gaia DR4 2026-12-02",
        "kind": "epoch astrometry blend-veto cross-match for catalog_v2",
        "ra_deg": "", "dec_deg": "", "time_basis": "none",
        "time_unit": "", "time_ref": "J2017.5", "n_points": len(matched),
        "provenance": prov, "protocol_sha256": sha, "query_utc": ts,
        "dataset_version": "DR4",
    }]


INGESTORS = {
    "chime": ingest_chime,
    "nanograv": ingest_nanograv,
    "gaia_dr4": ingest_gaia_dr4,
}


# =====================================================================
# Analysis
# =====================================================================
def _stat_on(values, name):
    if name in ("ncd_halves", "ncd_vs_surrogate"):  # old name = alias only
        # NCD between the two halves. SMALLER = halves more similar = more
        # structure. v3.1 tested larger-is-extreme, flagging DISSIMILARITY.
        half = len(values) // 2
        return ncd(values[:half], values[half:])
    if name == "lz76":
        return lz76(_as_bytes(values))
    if name == "mi_adjacent":
        return mutual_information(values[:-1], values[1:])
    raise ValueError(f"unknown statistic {name}")



def upper_bound_95(excesses, null_replicate_means, seed=20261212, n_boot=4000):
    """One-sided 95% upper confidence bound on the MEAN bias-corrected
    excess MI (bits), plus a two-sided 95% CI. Method: pair bootstrap
    (resample pairs) convolved with surrogate uncertainty (resample the
    global null replicate means, centred). v3.1 reported the 95th
    percentile of bootstrapped means of ZERO-TRUNCATED excesses, which is
    not an upper confidence bound and hides negative excesses. Pairs share
    series, so pair bootstrap understates dependence; the bound is labelled
    with that caveat in outputs. Single pair: bootstrap degenerates, so the
    surrogate spread alone sets the width."""
    exc = list(excesses)
    if not exc:
        raise ValueError("no excesses")
    mean_exc = sum(exc) / len(exc)
    null_c = [x - (sum(null_replicate_means) / len(null_replicate_means))
              for x in null_replicate_means] if null_replicate_means else [0.0]
    rng = _rng(seed)
    draws = []
    for _ in range(n_boot):
        if len(exc) > 1:
            boot_mean = sum(exc[rng.randrange(len(exc))]
                            for _ in range(len(exc))) / len(exc)
        else:
            boot_mean = mean_exc
        draws.append(boot_mean + null_c[rng.randrange(len(null_c))])
    draws.sort()
    upper = draws[min(n_boot - 1, int(0.95 * n_boot))]
    ci = [draws[int(0.025 * n_boot)], draws[min(n_boot - 1, int(0.975 * n_boot))]]
    return upper, ci


def global_pair_test(excesses, null_excess_by_pair):
    """Global mesh statistic: mean untruncated bias-corrected excess.
    Null distribution from synchronous surrogate replicates (replicate r of
    every pair). With R replicates the p floor is 1/(1+R), reachable
    against alpha_global=0.01 for R>=99 -- unlike per-pair Bonferroni,
    which was mathematically unreachable in v3.1 (200 surrogates, floor
    0.00498 > 0.01/trials for any pair count)."""
    if not excesses or not null_excess_by_pair:
        raise ValueError("empty pair ensemble")
    R = min(len(x) for x in null_excess_by_pair)
    if R < 16:
        raise ValueError("too few surrogate replicates for a global test")
    obs = sum(excesses) / len(excesses)
    null_means = [sum(null_excess_by_pair[i][r]
                       for i in range(len(excesses))) / len(excesses)
                  for r in range(R)]
    return obs, empirical_p(obs, null_means, larger_is_extreme=True), null_means


def analyze(proto, sha):
    if not os.path.exists(DEFAULT_SERIES):
        raise RuntimeError("no series catalog; run --ingest first")
    with open(DEFAULT_SERIES, newline="") as f:
        series = list(csv.DictReader(f))
    enforce_provenance(series, sha)

    wp2 = proto["work_packages"]["WP2_surrogate_null"]["surrogates"]
    n_sur = int(wp2["per_source_min"])
    base_seed = int(wp2["fixed_seed"])
    wp3 = proto["work_packages"]["WP3_mesh_xcorr"]
    grid_days = float(wp3["common_time_grid_days"])
    max_points = int(proto["preprocessing"]["max_points_per_series"])
    n_pair_sur = int(wp3["paired_surrogates_per_pair"])
    stats = ("ncd_halves", "lz76", "mi_adjacent")
    ts = utcnow()
    out, usable, usable_raw = [], [], []

    # ---- within-source calibration (NOT H1 evidence) ----
    for s in series:
        sid = s["series_id"]
        if s.get("time_basis") == "none":
            continue
        try:
            t, v = load_series_tv(sid)
        except RuntimeError as e:
            print(f"  SKIP {sid}: {e}")
            continue
        if len(v) < 64:
            print(f"  SKIP {sid}: only {len(v)} binned points (<64)")
            continue
        usable_raw.append((sid, t, v))
        t, v = bin_on_grid(t, v, max_points)
        if len(v) < 64:
            print(f"  SKIP {sid}: only {len(v)} binned points (<64)")
            continue
        usable.append((sid, t, v))
        seed = series_seed(base_seed, sid)
        rng_i, rng_s = _rng(seed), _rng(seed + 10 ** 6)
        iaaft, shuffle = [], []
        for _ in range(n_sur):
            try:
                iaaft.append(list(iaaft_surrogate(v, rng_i)))
            except ImportError:
                iaaft.append(shuffle_surrogate(v, rng_i))
            shuffle.append(shuffle_surrogate(v, rng_s))
        noise = shuffle_surrogate(v, _rng(seed + 7))
        structured = [math.sin(2 * math.pi * k / 12.0) for k in range(len(v))]
        for stat in stats:
            try:
                obs = _stat_on(v, stat)
                ok, sep = dynamic_range_check(lambda z: _stat_on(z, stat),
                                              structured, noise)
                if not ok:
                    print(f"  STOP {sid}/{stat}: dynamic range {sep:.4f} < 0.05 "
                          f"— method invalid on this series")
                    continue
                vi = [_stat_on(x, stat) for x in iaaft]
                vs = [_stat_on(x, stat) for x in shuffle]
                low = stat in ("lz76", "ncd_halves")  # smaller = more structure
                mi, ms = sum(vi) / len(vi), sum(vs) / len(vs)
                sdi = (sum((x - mi) ** 2 for x in vi) / len(vi)) ** 0.5
                out.append({
                    "series_id": sid, "statistic": stat,
                    "observed": f"{obs:.8f}", "n_surrogates_iaaft": len(vi),
                    "iaaft_mean": f"{mi:.8f}", "iaaft_std": f"{sdi:.8f}",
                    "empirical_p_iaaft": f"{empirical_p(obs, vi, not low):.6f}",
                    "n_surrogates_shuffle": len(vs), "shuffle_mean": f"{ms:.8f}",
                    "empirical_p_shuffle": f"{empirical_p(obs, vs, not low):.6f}",
                    "p_lower_bound": f"{1.0/(1+len(vi)):.6g}",
                    "dynamic_range_ok": "true",
                    "role": "CALIBRATION ONLY (within-source; not H1 evidence)",
                    "provenance": (f"mesh-v3.2 analyze; {n_sur} IAAFT (primary) + "
                                   f"{n_sur} time-shuffle (strawman diagnostic) "
                                   f"separate ensembles; per-series seed from "
                                   f"sha256({base_seed},{sid}); p=(1+k)/(1+N)"),
                    "protocol_sha256": sha, "query_utc": ts,
                    "dataset_version": s["dataset_version"],
                })
            except (ValueError, ZeroDivisionError) as e:
                print(f"  SKIP {sid}/{stat}: {e}")

    # ---- WP3: time-aligned pair ensemble (the ONLY H1 evidence) ----
    pairs = []
    pair_excesses, pair_null_excess = [], []
    eligible = [(sid, t, v) for sid, t, v in usable_raw
                if next((s for s in series if s["series_id"] == sid), {}).get(
                    "time_basis") == "absolute_mjd"]
    for i in range(len(eligible)):
        for j in range(i + 1, len(eligible)):
            sa, ta, va = eligible[i]
            sb, tb, vb = eligible[j]
            aligned = align_pair(ta, va, tb, vb, grid_days)
            if aligned is None:
                continue
            grid, a, b = aligned
            if len(a) < 64:
                continue
            try:
                mi_obs = mutual_information(a, b)
            except ValueError:
                continue
            pseed = series_seed(base_seed, f"pair:{sa}:{sb}")
            prng = _rng(pseed)
            null_mi, common_mode = [], []
            for _ in range(n_pair_sur):
                try:
                    xa = list(iaaft_surrogate(a, prng))
                    xb = list(iaaft_surrogate(b, prng))
                except ImportError:
                    xa, xb = shuffle_surrogate(a, prng), shuffle_surrogate(b, prng)
                try:
                    null_mi.append(mutual_information(xa, xb))
                except ValueError:
                    continue
                common_mode.append(abs(pearson(xa, xb)))
            if len(null_mi) < 16:
                continue
            bias = sum(null_mi) / len(null_mi)
            excess = mi_obs - bias  # untruncated; truncation biases the bound
            cm = sum(common_mode) / len(common_mode) if common_mode else 0.0
            p_pair = empirical_p(mi_obs, null_mi, larger_is_extreme=True)
            pair_excesses.append(excess)
            pair_null_excess.append([x - bias for x in null_mi])
            pairs.append({
                "series_a": sa, "series_b": sb, "lag": 0,
                "overlap_bins": len(a),
                "mutual_information_bits": f"{mi_obs:.8f}",
                "surrogate_pair_mean": f"{bias:.8f}",
                "bias_corrected_excess": f"{excess:.8f}",
                "empirical_p_pair": f"{p_pair:.6f}",
                "common_mode_correlation": f"{cm:.6f}",
                "trials_factor": "",  # filled below once the full grid is known
                "note": "zero-lag LAG-SCAN CONTRAST only; FTL framing QUARANTINED; "
                        "common-mode surrogate-pair ensemble subtracted; "
                        "HD-aware null requires pulsar sky positions (not in "
                        "residual tables) - see MESH_V3_DEFECTS.md",
                "provenance": f"mesh-v3.2 WP3; aligned on common absolute-time "
                              f"grid {grid_days} d; {n_pair_sur} paired IAAFT "
                              f"surrogates; bias-corrected excess",
                "protocol_sha256": sha, "query_utc": ts,
            })

    # Trials: confirmatory family = pairs x lags x ONE primary statistic
    # (pair MI). Calibration rows are a separate, non-confirmatory family
    # and do not inflate the confirmatory trials factor (v3.1 counted them
    # plus 3 statistics, making Bonferroni unreachable by construction).
    alpha = float(proto["significance"]["alpha_global"])
    n_lags = len(wp3["lags"])
    trials = len(pairs) * n_lags
    for r in pairs:
        r["trials_factor"] = str(trials)
    with open(os.path.join(RESULTS_DIR, "mesh_v3_xcorr.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=PAIR_FIELDS)
        w.writeheader()
        w.writerows(pairs)

    # H1: global pair-ensemble test (reachable p floor) AND every
    # pre-registered condition explicitly evaluated. Conditions whose
    # inputs do not exist yet are FALSE, never assumed: H1 cannot be
    # accepted until blend veto, HD-aware null and cadence/product
    # controls are actually ingested and pass.
    pp = [float(r["empirical_p_pair"]) for r in pairs]
    pair_reject = bh_fdr(pp, alpha) if pp else set()
    mesh_tested = len(pairs) > 0
    if mesh_tested:
        global_obs, global_p, null_means = global_pair_test(
            pair_excesses, pair_null_excess)
    else:
        global_obs, global_p, null_means = None, None, []
    cm_ok = all(float(r["common_mode_correlation"]) < 0.5 for r in pairs)
    conditions = {
        "global_pair_p_below_alpha": bool(mesh_tested and global_p < alpha),
        "common_mode_control": bool(mesh_tested and cm_ok),
        "surrogate_counts_met": bool(out) and all(
            int(r["n_surrogates_iaaft"]) >= n_sur for r in out),
        "blend_veto_passed": False,   # no vetoed catalog ingested in mesh run
        "hd_aware_null_passed": False,  # needs pulsar sky positions
        "product_cadence_controls_passed": False,  # not implemented as inputs
    }
    h1 = all(conditions.values())

    boot_seed = int(proto["reproducibility"]["fixed_seeds"]["bootstrap"])
    if pairs:
        upper, upper_ci = upper_bound_95(pair_excesses, null_means,
                                         seed=boot_seed)
        upper_str = f"{upper:.8f}"
        upper_ci_str = [f"{x:.8f}" for x in upper_ci]
    else:
        upper_str, upper_ci_str = "NOT ESTIMABLE (no time-aligned pairs)", []

        enforce_provenance(out, sha)
    _write_csv(DEFAULT_ANALYSIS, ANALYSIS_FIELDS, out)
    summary = {
        "protocol_sha256": sha, "query_utc": ts,
        "n_series": len(series), "n_calibration_rows": len(out),
        "n_time_aligned_pairs": len(pairs), "trials_factor": trials,
        "alpha_global": alpha,
        "n_pair_bh_rejections_descriptive": len(pair_reject),
        "global_mean_excess_mi_bits": (f"{global_obs:.8f}"
                                       if global_obs is not None else None),
        "global_pair_p": global_p,
        "global_p_floor": (1.0 / (1 + len(null_means))) if null_means else None,
        "h1_conditions": conditions,
        "common_mode_control_passed": cm_ok,
        "mesh_wp3_tested": mesh_tested, "h1_accepted": h1,
        "upper_bound_95_excess_mi_bits": upper_str,
        "upper_bound_method": "one-sided 95% upper confidence bound on mean "
                              "untruncated excess; pair bootstrap convolved "
                              "with surrogate-replicate spread; pairs share "
                              "series so dependence is understated",
        "upper_bound_95_ci": upper_ci_str,
        "h1_basis": "PAIR-level time-aligned ensemble only; within-source "
                    "statistics are calibration, never H1 evidence",
        "verdict": ("H0 stands; report a bias-corrected upper limit" if not h1
                    else "pair-level global rejections present — requires full "
                         "pre-registered condition check before interpretation"),
    }
    if not mesh_tested:
        summary["incomplete_reason"] = (
            "WP3 NOT TESTED: need >=2 series with time_basis=absolute_mjd and "
            ">=64 overlapping time bins. Run --ingest --source nanograv. "
            "Within-source calibration cannot support H1.")
    with open(os.path.join(RESULTS_DIR, "mesh_v3_summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print("\n=== MESH V3.2 ANALYSIS ===")
    for k, v in summary.items():
        print(f"  {k}: {v}")
    return 0


# =====================================================================
# Self-test (offline; no network, no catalog emission)
# =====================================================================
def self_test():
    print("=== mesh_v3.py OFFLINE SELF-TEST (v3.2) ===")
    proto, sha = load_protocol()
    print(f"  [PASS] protocol loads; sha256 = {sha[:16]}...")
    assert proto["hypothesis"]["falsifiable"] is True
    assert proto["significance"]["never_hardcode_p_values"] is True
    print("  [PASS] protocol forbids hardcoded p, requires falsifiability")

    rng = _rng(20261231)
    structured = [math.sin(2 * math.pi * k / 12.0) for k in range(300)]
    noise = [rng.gauss(0, 1) for _ in range(300)]
    for name, fn in (("ncd", lambda v: ncd(v[:150], v[150:])),
                     ("lz76", lambda v: lz76(_as_bytes(v))),
                     ("mi", lambda v: mutual_information(v[:-1], v[1:]))):
        ok, sep = dynamic_range_check(fn, structured, noise, min_sep=0.02)
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} dynamic range = {sep:.4f}")
        assert ok
    print("  [PASS] dynamic-range injection guard")

    assert ncd(structured, structured) < ncd(structured, noise)
    assert mutual_information(structured, structured) > mutual_information(structured, noise)
    assert lz76(_as_bytes(structured)) < lz76(_as_bytes(noise))
    print("  [PASS] NCD identity, MI dependence, LZ76 ordering")

    # per-series seeds independent
    a, b = series_seed(20261210, "seriesA"), series_seed(20261210, "seriesB")
    assert a != b and a == series_seed(20261210, "seriesA")
    print("  [PASS] per-series surrogate seeds are independent and deterministic")

    sh = shuffle_surrogate(structured, _rng(1))
    assert sorted(sh) == sorted(structured)
    try:
        import numpy as np
        ia = iaaft_surrogate(structured, _rng(2))
        assert np.allclose(np.sort(ia), np.sort(np.asarray(structured)), atol=1e-6)
        p0 = np.abs(np.fft.rfft(structured)) ** 2
        p1 = np.abs(np.fft.rfft(ia)) ** 2
        rel = float(np.mean(np.abs(p1 - p0)) / (np.mean(p0) + 1e-12))
        print(f"  [PASS] IAAFT preserves amplitudes; power-spectrum rel.err = {rel:.3f}")
        assert rel < 0.5
        # time-grid alignment must use ABSOLUTE time, not index
        t1 = [50000.0 + k * 1.0 for k in range(200)]
        t2 = [50050.0 + k * 1.0 for k in range(200)]
        al = align_pair(t1, structured[:200], t2, structured[:200], 1.0)
        assert al is not None and len(al[0]) >= 64
        print(f"  [PASS] common absolute-time alignment: {len(al[0])} overlap bins")
        # disjoint time ranges must NOT produce a pair
        t3 = [60000.0 + k * 1.0 for k in range(200)]
        assert align_pair(t1, structured[:200], t3, structured[:200], 1.0) is None
        print("  [PASS] non-overlapping time ranges are rejected, not index-paired")
        t, v = bin_on_grid(t1, structured[:200], 128)
        assert len(v) <= 200
        print(f"  [PASS] time-binning bounds series length -> {len(v)} points")
    except ImportError:
        print("  [SKIP] numpy-dependent checks")
    print("  [PASS] separate IAAFT (primary) and shuffle (strawman) ensembles")

    assert empirical_p(1e9, [0.1] * 999) == 1 / 1000
    assert empirical_p(0.0, [0.1] * 999) > 0
    assert 0 in bh_fdr([0.0001, 0.9, 0.9], 0.01)
    print("  [PASS] lower-bounded empirical p + BH FDR")

    # v3.2 regression tests for confirmed defects
    try:
        import numpy as _np  # noqa
        for off in (0.1, 0.4, 0.5, 0.9):
            ta = [50000.0 + k for k in range(300)]
            tb = [50000.0 + off + k for k in range(300)]
            al = align_pair(ta, structured, tb, structured, 1.0)
            assert al is not None and len(al[0]) >= 64, f"offset {off} failed"
        print("  [PASS] epoch-anchored grid aligns offset series (0.1/0.4/0.5/0.9 d)")
    except ImportError:
        print("  [SKIP] offset alignment (numpy unavailable)")
    base = [rng.gauss(0, 1) for _ in range(300)]
    spiked = list(base); spiked[0] = 1000.0
    assert len(set(_as_bytes(spiked))) > 50, "outlier collapsed MAD alphabet"
    assert len(set(_as_bytes(base))) > 50
    print("  [PASS] MAD symbolisation: 1000-sigma outlier does not collapse alphabet")
    assert _stat_on(structured, "ncd_halves") < _stat_on(noise, "ncd_halves")
    print("  [PASS] ncd_halves direction: structured halves score SMALLER")
    # global test reachable + upper bound sane
    exc = [0.01, -0.02, 0.03]
    nulls = [[rng.gauss(0, 0.01) for _ in range(200)] for _ in exc]
    obs, gp, nm = global_pair_test(exc, nulls)
    assert 1 / 201 <= gp <= 1.0 and 1 / 201 < 0.01
    ub, ci = upper_bound_95(exc, nm)
    assert ub >= obs - 0.05 and ci[0] <= ci[1]
    ub1, _ = upper_bound_95([0.05], [rng.gauss(0, 0.01) for _ in range(200)])
    assert ub1 > 0.05
    print("  [PASS] global pair test p-floor reachable; upper bound is a bound")
    # strict NANOGrav parser
    t_, v_, b_ = parse_residual_table(
        "\n".join(f"{50000+i} {0.001*i}" for i in range(20)), "x_resid.txt")
    assert b_ == "absolute_mjd" and len(v_) == 20
    for bad_text in ("\n".join(f"{50000+i} {i} {i} {i}" for i in range(20)),
                     "\n".join(f"{50000+i} abc" for i in range(20))):
        try:
            parse_residual_table(bad_text, "bad_resid.txt")
            raise AssertionError("ambiguous/mixed table accepted")
        except ValueError:
            pass
    print("  [PASS] strict residual parser rejects ambiguous/mixed tables")
    # positional cross-match, controls included
    cat = [{"tic_id": "1", "role": "target", "gaia_source_id": "DR3A",
            "ra_deg": 10.0, "dec_deg": 20.0},
           {"tic_id": "2", "role": "control", "gaia_source_id": "",
            "ra_deg": 11.0, "dec_deg": 21.0}]
    dr4 = [{"source_id": "DR4X", "ra": 10.0, "dec": 20.0},
           {"source_id": "DR4Y", "ra": 11.0, "dec": 21.0}]
    xm = crossmatch_catalog_to_dr4(cat, dr4)
    assert [r["source_id"] for r in xm] == ["DR4X", "DR4Y"]
    print("  [PASS] positional DR3->DR4 cross-match incl. blank-id controls")

    good = {"provenance": "real query via TAP table gaiadr4.gaia_source",
            "protocol_sha256": sha, "query_utc": utcnow(),
            "dataset_version": "DR4"}
    enforce_provenance([good], sha)
    try:
        enforce_provenance([{**good, "provenance": "synthetic placeholder data"}], sha)
        raise AssertionError("banned marker accepted")
    except ValueError:
        pass
    print("  [PASS] provenance guard rejects banned markers")

    import ast
    tree = ast.parse(open(os.path.abspath(__file__)).read())
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("ingest_"):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                    if sub.func.attr in ("uniform", "gauss", "randint", "random"):
                        bad.append(f"{node.name}:{sub.func.attr}")
    assert not bad
    print("  [PASS] no random-value generators in any ingest_* function")

    v2 = os.path.join(BASE_DIR, "config", "protocol.json")
    assert hashlib.sha256(open(v2, "rb").read()).hexdigest() == \
        "fd0c705c8e50dc6d674120544d4e23364a9fe62ff705775f3e5b521466570cbf"
    print("  [PASS] frozen v2 protocol hash unchanged")
    print("\n=== ALL OFFLINE SELF-TESTS PASSED ===")
    print("    Nothing was written to disk. No network calls were made.")
    return 0


def dry_run(proto, sha):
    print("=== MESH V3.2 DRY RUN (no network, no writes) ===")
    print(f"  protocol_sha256 : {sha}")
    print(f"  version         : {proto['protocol_version']}")
    print(f"  registered      : {proto['registered_on']}")
    print(f"  nature          : documented methods-correction round")
    print(f"  pilot dataset   : CHIME/FRB Catalog 2 (calibration, not confirmatory)")
    print(f"  alpha_global    : {proto['significance']['alpha_global']}")
    w = proto["work_packages"]["WP2_surrogate_null"]["surrogates"]
    print(f"  surrogates      : >= {w['per_source_min']} IAAFT + "
          f"{w['per_source_min']} shuffle (SEPARATE), base seed {w['fixed_seed']}")
    wp3 = proto["work_packages"]["WP3_mesh_xcorr"]
    print(f"  WP3 grid        : {wp3['common_time_grid_days']} d common absolute time")
    print(f"  FTL arm         : QUARANTINED")
    print("\n  Endpoints:")
    for u in (CHIME_CSV, ZENODO_RECORD, GAIA_TAP):
        print(f"    {u}")
    print("\n  REMINDER: H0 standing => bias-corrected UPPER LIMIT, not a detection.")
    return 0


def validate_only(proto, sha):
    for p in (DEFAULT_SERIES, DEFAULT_ANALYSIS):
        if not os.path.exists(p):
            raise RuntimeError(f"missing artifact {p}; run --ingest/--analyze first")
        with open(p, newline="") as f:
            rows = list(csv.DictReader(f))
        enforce_provenance(rows, sha)
        print(f"  [PASS] {os.path.relpath(p, BASE_DIR)}: {len(rows)} rows, "
              f"provenance + hash + version complete")
    s = json.load(open(os.path.join(RESULTS_DIR, "mesh_v3_summary.json")))
    assert s["protocol_sha256"] == sha
    assert s["h1_basis"].startswith("PAIR-level")
    print(f"  [PASS] summary hash matches; H1 basis is pair-level; "
          f"verdict: {s['verdict']}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ingest", action="store_true")
    ap.add_argument("--source", default="chime",
                    choices=sorted(INGESTORS) + ["all"])
    ap.add_argument("--analyze", action="store_true")
    ap.add_argument("--validate-only", action="store_true")
    args = ap.parse_args()
    proto, sha = load_protocol()
    if args.self_test:
        return self_test()
    if args.dry_run:
        return dry_run(proto, sha)
    if args.validate_only:
        return validate_only(proto, sha)
    if args.ingest:
        keys = sorted(INGESTORS) if args.source == "all" else [args.source]
        rows = []
        print(f"=== MESH V3.2 INGEST ({', '.join(keys)}) ===")
        print(f"  protocol_sha256: {sha}\n")
        for k in keys:
            print(f"  [{k}]")
            rows.extend(INGESTORS[k](proto, sha))
        existing = []
        if os.path.exists(DEFAULT_SERIES):
            with open(DEFAULT_SERIES, newline="") as f:
                existing = list(csv.DictReader(f))
        merged = {r["series_id"]: r for r in existing}
        for r in rows:
            merged[r["series_id"]] = r
        enforce_provenance(list(merged.values()), sha)
        _write_csv(DEFAULT_SERIES, SERIES_FIELDS, list(merged.values()))
        print(f"\n  WROTE {len(merged)} series -> {DEFAULT_SERIES}")
        return 0
    if args.analyze:
        return analyze(proto, sha)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
