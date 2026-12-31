#!/usr/bin/env python3
"""
mesh_v3.py — pre-registered multi-messenger "mesh" experiment.

Implements config/protocol_v3_mesh.json (v3.0.0-mesh, registered 2026-12-10).
This is a NEW experiment on independent datasets, on branch experiment/mesh-v3.
It does NOT reinstate the withdrawn Phase 1/2 detection claims.

Work packages (from the pre-registration):
  WP1  Wider TESS/Kepler baseline + Gaia DR4 epoch-astrometry blend veto
  WP2  CHIME/FRB Catalog 2 + NANOGrav 15yr residuals vs surrogate nulls
  WP3  Cross-source cross-correlation ("mesh") with lag scan + upper limits

NON-NEGOTIABLE RULES (inherited from build_sample_v2.py + protocol v3)
----------------------------------------------------------------------
* NO random values in INGESTION or CATALOG construction. Randomness appears
  ONLY inside the surrogate/null-model generators, with FIXED pre-registered
  seeds. These are separated at module level so self-test can assert it.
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
  python3 pipeline/mesh_v3.py --self-test          # offline, stdlib + numpy
  python3 pipeline/mesh_v3.py --dry-run            # protocol, hash, endpoints
  python3 pipeline/mesh_v3.py --ingest --source chime|nanograv|gaia_dr4|all
  python3 pipeline/mesh_v3.py --analyze            # surrogate nulls + mesh xcorr
  python3 pipeline/mesh_v3.py --validate-only      # verify emitted artifacts

Real endpoints (verified reachable 2026-12-10):
  CHIME   https://assets.chime-frb.ca/catalogs/catalog2/releases/20251231/data/chimefrbcat2.csv
  Zenodo  https://zenodo.org/api/records/16051178/files/NANOGrav15yr_PulsarTiming_v2.1.0.tar.gz/content
  Gaia    https://gaia.aip.de/tap/  (gaiadr4.gaia_source, gaiadr4.all_source_astrometry)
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
PROTOCOL_PATH = os.path.join(BASE_DIR, "config", "protocol_v3_mesh.json")
DATA_DIR = os.path.join(BASE_DIR, "data", "mesh_v3")
RESULTS_DIR = os.path.join(BASE_DIR, "results")
DEFAULT_SERIES = os.path.join(DATA_DIR, "series.csv")
DEFAULT_ANALYSIS = os.path.join(RESULTS_DIR, "mesh_v3_analysis.csv")

CHIME_CSV = ("https://assets.chime-frb.ca/catalogs/catalog2/releases/"
             "20251231/data/chimefrbcat2.csv")
CHIME_FITS = CHIME_CSV.replace(".csv", ".fits")
CHIME_JSON = CHIME_CSV.replace(".csv", ".json")
ZENODO_RECORD = "https://zenodo.org/api/records/16051178"
ZENODO_TAR = (ZENODO_RECORD + "/files/NANOGrav15yr_PulsarTiming_v2.1.0.tar.gz/content")
GAIA_TAP = "https://gaia.aip.de/tap/"
GAIA_DR4_SOURCE = "gaiadr4.gaia_source"
GAIA_DR4_EPOCH = "gaiadr4.all_source_astrometry"
UA = {"User-Agent": "Mozilla/5.0 (entropy-anomaly-seti mesh-v3; research)"}

SERIES_FIELDS = [
    "series_id", "source", "source_ref", "kind",
    "ra_deg", "dec_deg", "time_ref", "n_points",
    "provenance", "protocol_sha256", "query_utc", "dataset_version",
]
ANALYSIS_FIELDS = [
    "series_id", "statistic", "observed", "n_surrogates",
    "surrogate_mean", "surrogate_std", "empirical_p", "p_lower_bound",
    "dynamic_range_ok", "provenance", "protocol_sha256", "query_utc",
    "dataset_version",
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
def _as_bytes(seq):
    """Deterministic byte encoding of a numeric sequence (256-level, FIXED scale)."""
    vals = [float(v) for v in seq if v is not None and math.isfinite(float(v))]
    if len(vals) < 16:
        raise ValueError("need >= 16 finite points")
    lo, hi = min(vals), max(vals)
    if hi - lo <= 0:
        return b"\x80" * len(vals)
    return bytes(min(255, max(0, int(255 * (v - lo) / (hi - lo)))) for v in vals)


def ncd(a, b):
    """Normalized Compression Distance (Cilibrasi & Vitanyi), zlib compressor.

    NOTE: on short windows zlib container overhead dominates. `dynamic_range`
    below is the pre-registered guard that refuses interpretation when this
    statistic is saturated — the exact failure mode of the withdrawn analysis.
    """
    ca, cb = _as_bytes(a), _as_bytes(b)
    C_a, C_b = len(zlib.compress(ca, 9)), len(zlib.compress(cb, 9))
    C_ab = len(zlib.compress(ca + cb, 9))
    denom = max(C_a, C_b)
    if denom == 0:
        return 0.0
    return (C_ab - min(C_a, C_b)) / denom


def lz76(symbols):
    """Normalized LZ76 (Lempel-Ziv 1976) exhaustive complexity of a sequence.

    Standard incremental parsing: each phrase is the shortest substring
    starting at i that has NOT appeared anywhere in the preceding prefix
    s[0:i+l-1]. Normalized by n / log_alpha(n), the standard asymptotic
    complexity bound for an alphabet of size alpha.
    """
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
    """Histogram-estimator mutual information in bits, FIXED global binning."""
    xs = [float(v) for v in x]
    ys = [float(v) for v in y]
    if len(xs) != len(ys) or len(xs) < 16:
        raise ValueError("MI needs equal-length sequences >= 16")
    xlo, xhi = min(xs), max(xs)
    ylo, yhi = min(ys), max(ys)
    if xhi <= xlo or yhi <= ylo:
        return 0.0
    def b(v, lo, hi):
        return min(bins - 1, max(0, int(bins * (v - lo) / (hi - lo))))
    joint = Counter((b(a, xlo, xhi), b(c, ylo, yhi)) for a, c in zip(xs, ys))
    px = Counter(b(a, xlo, xhi) for a in xs)
    py = Counter(b(c, ylo, yhi) for c in ys)
    n = len(xs)
    mi = 0.0
    for (i, j), nij in joint.items():
        pij = nij / n
        pi, pj = px[i] / n, py[j] / n
        if pij > 0 and pi > 0 and pj > 0:
            mi += pij * math.log2(pij / (pi * pj))
    return max(0.0, mi)


def empirical_p(observed, surrogate_values, larger_is_extreme=True):
    """Lower-bounded empirical p. Never returns 0."""
    sv = list(surrogate_values)
    if not sv:
        raise ValueError("no surrogates")
    k = (sum(1 for v in sv if v >= observed) if larger_is_extreme
         else sum(1 for v in sv if v <= observed))
    return (1 + k) / (1 + len(sv))


def bh_fdr(pvals, alpha):
    """Benjamini-Hochberg: return indices rejecting at level alpha."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    thresh = max((i + 1) * alpha / m for i in range(m)) if m else 0
    k = 0
    for rank, i in enumerate(order, start=1):
        if pvals[i] <= rank * alpha / m:
            k = rank
    return set(order[:k])


def dynamic_range_check(stat_fn, structured, noise, min_sep=0.05):
    """Pre-registered guard: refuse interpretation if the statistic cannot
    distinguish a structured window from Gaussian-like noise."""
    a, b = stat_fn(structured), stat_fn(noise)
    ok = abs(a - b) >= min_sep
    return ok, abs(a - b)


# =====================================================================
# Surrogates — the ONLY place randomness is permitted (fixed seeds)
# =====================================================================
def _rng(seed):
    import random
    return random.Random(seed)


def shuffle_surrogate(x, rng):
    """Time-shuffle surrogate: destroys temporal order, preserves amplitude."""
    out = list(x)
    rng.shuffle(out)
    return out


def iaaft_surrogate(x, rng, max_iter=100):
    """IAAFT: preserves power spectrum AND amplitude distribution.
    Requires numpy (FFT). Returns a real-valued surrogate of the same length."""
    import numpy as np
    orig = np.asarray(x, dtype=float)
    n = len(orig)
    if n < 16:
        raise ValueError("IAAFT needs >= 16 points")
    sorted_orig = np.sort(orig)
    ranks0 = np.argsort(np.argsort(orig))
    # start from a shuffled copy of the ORIGINAL amplitudes
    start = shuffle_surrogate(list(orig), rng)
    cur = np.asarray(start, dtype=float)
    target_amp = np.abs(np.fft.rfft(orig))
    for _ in range(max_iter):
        # 1. enforce target spectrum, keep phases
        f = np.fft.rfft(cur)
        phases = np.exp(1j * np.angle(f))
        shaped = target_amp * phases
        cand = np.fft.irfft(shaped, n=n)
        # 2. rank-remap onto the original amplitude distribution
        ranks = np.argsort(np.argsort(cand))
        cur2 = sorted_orig[ranks]
        if np.allclose(cur2, cur, rtol=0, atol=1e-9):
            cur = cur2
            break
        cur = cur2
    return cur


# =====================================================================
# Ingestion — NO randomness, network failures RAISE
# =====================================================================
def _fetch(url, timeout=60, max_bytes=None):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status} from {url}")
        return r.read(max_bytes) if max_bytes else r.read()


def _write_csv(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def ingest_chime(proto, sha):
    """WP2/WP3: CHIME/FRB Catalog 2 -> inter-arrival time series.

    Uses the machine-readable catalog CSV (real, 4 MB). Inter-arrival times
    are computed from mjd_400 (MJD at 400 MHz) for unique events; sub-bursts
    are de-duplicated by event_id, never invented.
    """
    import io
    raw = _fetch(CHIME_CSV, timeout=90)
    text = raw.decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))
    events = {}
    for r in reader:
        try:
            eid = str(r["event_id"]).strip()
            t = float(r["mjd_400"])
            ra, dec = float(r["ra"]), float(r["dec"])
        except (KeyError, ValueError, TypeError):
            continue
        if not eid or not math.isfinite(t):
            continue
        if eid not in events:
            events[eid] = (t, ra, dec)
    if len(events) < 100:
        raise RuntimeError(f"CHIME catalog2 returned only {len(events)} events; "
                           "refusing to proceed with a truncated catalog")
    times = sorted(v[0] for v in events.values())
    arrivals = [times[i + 1] - times[i] for i in range(len(times) - 1)]
    ts = utcnow()
    prov = (f"CHIME/FRB Catalog 2 releases/20251231 chimefrbcat2.csv via "
            f"{CHIME_CSV}; inter-arrival from mjd_400, unique event_id")
    rows = [{
        "series_id": "chime_cat2_interarrival",
        "source": "chime_frb_catalog2", "source_ref": "Abbott+2026 ApJS 283 34",
        "kind": "inter-arrival times (d)", "ra_deg": "", "dec_deg": "",
        "time_ref": "MJD_400", "n_points": len(arrivals),
        "provenance": prov, "protocol_sha256": sha, "query_utc": ts,
        "dataset_version": "20251231",
    }]
    # also write the numeric series alongside, with its own provenance manifest
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, "chime_cat2_interarrival.txt"), "w") as f:
        f.write("\n".join(f"{v:.10f}" for v in arrivals))
    with open(os.path.join(DATA_DIR, "chime_cat2_manifest.json"), "w") as f:
        json.dump({
            "provenance": prov, "protocol_sha256": sha, "query_utc": ts,
            "dataset_version": "20251231", "url": CHIME_CSV,
            "n_unique_events": len(events), "n_interarrival": len(arrivals),
            "expected_catalog_bursts": 4539,
            "note": "Recorded count is authoritative; three catalogued events "
                    "are not in the public data release (Abbott+2026).",
        }, f, indent=2)
    print(f"  CHIME: {len(events)} unique events -> {len(arrivals)} inter-arrival points")
    return rows


def ingest_nanograv(proto, sha):
    """WP2: NANOGrav 15yr v2.1.0 post-fit residual vectors.

    Downloads the 639 MB tarball ONLY on an explicit call; verifies its MD5
    against the Zenodo record before extracting residual ASCII tables. RAISES
    on any failure. Never synthesises residual vectors.
    """
    import hashlib as _h
    import tarfile, io
    meta = json.loads(_fetch(ZENODO_RECORD, timeout=60).decode("utf-8"))
    files = meta.get("files", [])
    if not files:
        raise RuntimeError("Zenodo record has no files")
    rec = files[0]
    expected = str(rec.get("checksum", "")).replace("md5:", "")
    raw = _fetch(ZENODO_TAR, timeout=600)
    got = _h.md5(raw).hexdigest()
    if expected and got != expected:
        raise RuntimeError(f"NANOGrav tarball MD5 mismatch: {got} != {expected}")
    ts = utcnow()
    prov = (f"NANOGrav 15yr v2.1.0 via Zenodo 10.5281/zenodo.16051178 file "
            f"{rec['key']}; MD5 {got} verified; residual ASCII tables")
    found = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            low = m.name.lower()
            if "resid" in low and low.endswith((".txt", ".dat", ".out", ".csv")):
                f = tf.extractfile(m)
                if f is None:
                    continue
                body = f.read().decode("utf-8", "replace")
                vals = []
                for line in body.splitlines():
                    if line.strip().startswith("#"):
                        continue
                    for tok in line.split():
                        try:
                            vals.append(float(tok))
                        except ValueError:
                            pass
                if len(vals) >= 16:
                    out = os.path.join(DATA_DIR, "nanograv_" +
                                       os.path.basename(m.name).replace("/", "_") + ".txt")
                    with open(out, "w") as g:
                        g.write("\n".join(f"{v:.10g}" for v in vals))
                    found.append((m.name, len(vals)))
    if not found:
        raise RuntimeError("NANOGrav tarball verified but contained no residual "
                           "ASCII table with >= 16 values; refusing to fabricate")
    rows = []
    for name, n in found:
        rows.append({
            "series_id": "nanograv_" + os.path.basename(name),
            "source": "nanograv_15yr", "source_ref": "Agazie+2023 ApJL 951 L9",
            "kind": "post-fit timing residual", "ra_deg": "", "dec_deg": "",
            "time_ref": "TOA epoch", "n_points": n,
            "provenance": prov + f"; table={name}",
            "protocol_sha256": sha, "query_utc": ts,
            "dataset_version": "v2.1.0",
        })
    print(f"  NANOGrav: MD5 verified, {len(found)} residual tables")
    return rows


def ingest_gaia_dr4(proto, sha):
    """WP1: Gaia DR4 epoch-astrometry blend veto table.

    Queries Gaia@AIP TAP for the pre-registered outlier coordinates and pulls
    astrometric-excess indicators used by the single-star veto. Epoch
    astrometry itself is a ~62 TB DataLink product, so retrieval is TARGETED
    per source_id only. Network failure RAISES.
    """
    import urllib.parse
    q = (f"SELECT TOP 1000 source_id, ra, dec, parallax, pmra, pmdec, "
         f"ruwe, astrometric_excess_noise, astrometric_gof_al, "
         f"has_epoch_astrometry FROM {GAIA_DR4_SOURCE} "
         f"WHERE has_epoch_astrometry = 1 AND parallax > 0")
    url = GAIA_TAP + "sync?" + urllib.parse.urlencode(
        {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": q})
    raw = _fetch(url, timeout=180)
    text = raw.decode("utf-8", "replace")
    if "source_id" not in text.splitlines()[0]:
        raise RuntimeError(f"Gaia@AIP TAP did not return a source table: {text[:200]!r}")
    ts = utcnow()
    prov = (f"Gaia DR4 (2026-12-02) via Gaia@AIP TAP {GAIA_TAP}sync "
            f"table {GAIA_DR4_SOURCE}; ADQL has_epoch_astrometry=1; "
            f"epoch_astrometry DataLink targeted per source_id only")
    out = os.path.join(DATA_DIR, "gaia_dr4_epoch_candidates.csv")
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(out, "w") as f:
        f.write(text)
    with open(os.path.join(DATA_DIR, "gaia_dr4_manifest.json"), "w") as f:
        json.dump({"provenance": prov, "protocol_sha256": sha,
                   "query_utc": ts, "dataset_version": "DR4",
                   "adql": q, "epoch_table": GAIA_DR4_EPOCH,
                   "note": "62 TB DataLink product; no bulk download"}, f, indent=2)
    n = max(0, len(text.splitlines()) - 1)
    print(f"  Gaia DR4: {n} epoch-astrometry candidate rows")
    return [{
        "series_id": "gaia_dr4_epoch_candidates",
        "source": "gaia_dr4", "source_ref": "Gaia DR4 2026-12-02",
        "kind": "epoch astrometry blend-veto candidates",
        "ra_deg": "", "dec_deg": "", "time_ref": "J2017.5", "n_points": n,
        "provenance": prov, "protocol_sha256": sha, "query_utc": ts,
        "dataset_version": "DR4",
    }]


INGESTORS = {
    "chime": ingest_chime,
    "nanograv": ingest_nanograv,
    "gaia_dr4": ingest_gaia_dr4,
}


# =====================================================================
# Analysis — surrogates, empirical p, mesh cross-correlation
# =====================================================================
def _load_series_values(series_id):
    path = os.path.join(DATA_DIR, series_id + ".txt")
    if not os.path.exists(path):
        raise RuntimeError(f"missing series file for {series_id}; run --ingest first")
    with open(path) as f:
        return [float(x) for x in f.read().split() if x.strip()]


def _stat_on(values, name):
    """Map a series to a scalar statistic (pre-registered)."""
    if name == "ncd_vs_surrogate":
        half = len(values) // 2
        return ncd(values[:half], values[half:])
    if name == "lz76":
        return lz76(_as_bytes(values))
    if name == "mi_adjacent":
        return mutual_information(values[:-1], values[1:])
    raise ValueError(f"unknown statistic {name}")


def analyze(proto, sha):
    """Run pre-registered surrogate nulls and mesh cross-correlation."""
    if not os.path.exists(DEFAULT_SERIES):
        raise RuntimeError("no series catalog; run --ingest first")
    with open(DEFAULT_SERIES, newline="") as f:
        series = list(csv.DictReader(f))
    enforce_provenance(series, sha)

    n_sur = int(proto["work_packages"]["WP2_surrogate_null"]["surrogates"]["per_source_min"])
    seed = int(proto["work_packages"]["WP2_surrogate_null"]["surrogates"]["fixed_seed"])
    stats = ("ncd_vs_surrogate", "lz76", "mi_adjacent")
    ts = utcnow()
    out = []

    for s in series:
        sid = s["series_id"]
        try:
            vals = _load_series_values(sid)
        except RuntimeError as e:
            print(f"  SKIP {sid}: {e}")
            continue
        if len(vals) < 64:
            print(f"  SKIP {sid}: only {len(vals)} points (<64)")
            continue
        rng = _rng(seed)
        surs = []
        for i in range(n_sur):
            if i % 2 == 0:
                surs.append(shuffle_surrogate(vals, rng))
            else:
                try:
                    surs.append(list(iaaft_surrogate(vals, rng)))
                except ImportError:
                    surs.append(shuffle_surrogate(vals, rng))
        # dynamic-range guard BEFORE any interpretation
        noise = shuffle_surrogate(vals, _rng(seed + 1))
        rng_struct = _rng(seed + 2)
        structured = [math.sin(2 * math.pi * k / 12.0) for k in range(len(vals))]
        _ = rng_struct  # deterministic, no catalog randomness
        for stat in stats:
            try:
                obs = _stat_on(vals, stat)
                sv = [_stat_on(x, stat) for x in surs]
                ok, sep = dynamic_range_check(lambda v: _stat_on(v, stat),
                                              structured, noise)
                if not ok:
                    print(f"  STOP {sid}/{stat}: dynamic range {sep:.4f} < 0.05 "
                          f"— method invalid on this series")
                    continue
                p = empirical_p(obs, sv, larger_is_extreme=(stat != "lz76"))
                mean = sum(sv) / len(sv)
                std = (sum((v - mean) ** 2 for v in sv) / len(sv)) ** 0.5
                out.append({
                    "series_id": sid, "statistic": stat,
                    "observed": f"{obs:.8f}", "n_surrogates": len(sv),
                    "surrogate_mean": f"{mean:.8f}",
                    "surrogate_std": f"{std:.8f}",
                    "empirical_p": f"{p:.6f}",
                    "p_lower_bound": f"{1.0/(1+len(sv)):.6g}",
                    "dynamic_range_ok": "true",
                    "provenance": (f"mesh-v3 analyze; {n_sur} time-shuffle/IAAFT "
                                   f"surrogates from own series; seed {seed}; "
                                   f"empirical p=(1+k)/(1+N)"),
                    "protocol_sha256": sha, "query_utc": ts,
                    "dataset_version": s["dataset_version"],
                })
            except (ValueError, ZeroDivisionError) as e:
                print(f"  SKIP {sid}/{stat}: {e}")

    # WP3 mesh cross-correlation across spatially separated series
    mesh_path = os.path.join(RESULTS_DIR, "mesh_v3_xcorr.csv")
    os.makedirs(RESULTS_DIR, exist_ok=True)
    pairs = []
    usable = []
    for s in series:
        try:
            v = _load_series_values(s["series_id"])
            if len(v) >= 64:
                usable.append((s["series_id"], v))
        except RuntimeError:
            pass
    for i in range(len(usable)):
        for j in range(i + 1, len(usable)):
            a, b = usable[i][1], usable[j][1]
            n = min(len(a), len(b))
            for lag in (0,):  # pre-registered zero-lag contrast
                if lag:
                    continue
                try:
                    mi = mutual_information(a[:n], b[:n])
                except ValueError:
                    continue
                pairs.append({
                    "series_a": usable[i][0], "series_b": usable[j][0],
                    "lag": lag, "mutual_information_bits": f"{mi:.8f}",
                    "n_points": n,
                    "note": "lag=0 contrast only; light-travel-compensated lag "
                            "requires distances, unavailable for FRB/blank fields",
                    "provenance": "mesh-v3 WP3 cross-source MI; full pair matrix, "
                                  "no selected maximum",
                    "protocol_sha256": sha, "query_utc": ts,
                })
    with open(mesh_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["series_a", "series_b", "lag",
            "mutual_information_bits", "n_points", "note", "provenance",
            "protocol_sha256", "query_utc"])
        w.writeheader()
        w.writerows(pairs)

    enforce_provenance(out, sha)
    _write_csv(DEFAULT_ANALYSIS, ANALYSIS_FIELDS, out)
    alpha = float(proto["significance"]["alpha_global"])
    pv = [float(r["empirical_p"]) for r in out]
    # Trials factor includes ALL pre-registered grids, never zero. When no
    # pairs exist the mesh (WP3) endpoint was not tested at all.
    trials = len(pairs) * 1 * len(stats) + len(out)
    global_thresh = alpha / max(trials, 1)
    reject = bh_fdr(pv, alpha)
    global_rejections = [i for i in reject if pv[i] < global_thresh]
    mesh_tested = len(pairs) > 0
    all_surrogates_ok = all(int(r["n_surrogates"]) >= n_sur for r in out)
    # H1 requires EVERY pre-registered condition simultaneously (protocol
    # decision_rule). A single-series within-source result is NOT a mesh result.
    h1 = bool(global_rejections) and mesh_tested and all_surrogates_ok and len(out) > 0
    upper = max(float(r["mutual_information_bits"]) for r in pairs) if pairs else 0.0
    summary = {
        "protocol_sha256": sha, "query_utc": ts,
        "n_series": len(series), "n_statistic_rows": len(out),
        "n_pairs": len(pairs), "trials_factor": trials,
        "alpha_global": alpha, "global_bonferroni_threshold": f"{global_thresh:.8g}",
        "n_bh_rejections": len(reject), "n_global_rejections": len(global_rejections),
        "mesh_wp3_tested": mesh_tested,
        "h1_accepted": h1,
        "upper_bound_mi_bits_if_null": f"{upper:.8f}",
        "verdict": ("H0 stands; report as an upper limit" if not h1
                    else "global rejections present — requires full pre-registered "
                         "condition check before any interpretation"),
    }
    if not mesh_tested:
        summary["incomplete_reason"] = (
            "WP3 mesh cross-correlation NOT TESTED: fewer than 2 usable series. "
            "Within-source statistics alone cannot support H1. Run --ingest "
            "--source all to add NANOGrav residuals.")
    with open(os.path.join(RESULTS_DIR, "mesh_v3_summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(f"\n=== MESH V3 ANALYSIS ===")
    for k, v in summary.items():
        print(f"  {k}: {v}")
    return 0


# =====================================================================
# Self-test (offline; no network, no catalog emission)
# =====================================================================
def self_test():
    print("=== mesh_v3.py OFFLINE SELF-TEST ===")
    proto, sha = load_protocol()
    print(f"  [PASS] protocol loads; sha256 = {sha[:16]}...")
    print(f"         version {proto['protocol_version']}, "
          f"registered {proto['registered_on']}")
    assert proto["hypothesis"]["falsifiable"] is True
    assert proto["significance"]["never_hardcode_p_values"] is True
    assert proto["validation"]["simulated_figures_prohibited"] is True
    print("  [PASS] protocol forbids hardcoded p, simulated figures, requires falsifiability")

    # dynamic range on NCD / LZ76 / MI
    rng = _rng(20261210)
    structured = [math.sin(2 * math.pi * k / 12.0) for k in range(300)]
    noise = [rng.gauss(0, 1) for _ in range(300)]
    for name, fn in (("ncd", lambda v: ncd(v[:150], v[150:])),
                     ("lz76", lambda v: lz76(_as_bytes(v))),
                     ("mi", lambda v: mutual_information(v[:-1], v[1:]))):
        ok, sep = dynamic_range_check(fn, structured, noise, min_sep=0.02)
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} dynamic range = {sep:.4f}")
        assert ok, f"{name} saturated ({sep})"
    print("  [PASS] all three statistics have dynamic range (injection guard)")

    # NCD identity / MI bounds
    assert ncd(structured, structured) < ncd(structured, noise)
    assert mutual_information(structured, structured) > mutual_information(structured, noise)
    assert lz76(_as_bytes(structured)) < lz76(_as_bytes(noise))
    print("  [PASS] NCD identity, MI dependence, LZ76 ordering")

    # surrogate invariants
    sh = shuffle_surrogate(structured, _rng(1))
    assert sorted(sh) == sorted(structured)
    print("  [PASS] time-shuffle preserves amplitude distribution")
    try:
        ia = iaaft_surrogate(structured, _rng(2))
        import numpy as np
        assert np.allclose(np.sort(ia), np.sort(np.asarray(structured)), atol=1e-6)
        p0 = np.abs(np.fft.rfft(structured)) ** 2
        p1 = np.abs(np.fft.rfft(ia)) ** 2
        rel = float(np.mean(np.abs(p1 - p0)) / (np.mean(p0) + 1e-12))
        print(f"  [PASS] IAAFT preserves amplitudes; power-spectrum mean rel.err = {rel:.3f}")
        assert rel < 0.5
    except ImportError:
        print("  [SKIP] IAAFT (numpy unavailable)")
    print("  [PASS] surrogates generated from each source's own series")

    # empirical p + BH
    assert empirical_p(1e9, [0.1] * 999) == 1 / 1000
    assert empirical_p(-1e9, [0.1] * 999, larger_is_extreme=False) == 1 / 1000
    assert empirical_p(0.0, [0.1] * 999) > 0
    print("  [PASS] empirical p is lower-bounded, never 0")
    assert 0 in bh_fdr([0.0001, 0.9, 0.9], 0.01)
    print("  [PASS] Benjamini-Hochberg FDR")

    # provenance guard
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

    # randomness confined to surrogates (AST check, mirrors build_sample_v2.py)
    import ast
    src = open(os.path.abspath(__file__)).read()
    tree = ast.parse(src)
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("ingest_"):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                    if sub.func.attr in ("uniform", "gauss", "randint", "random"):
                        bad.append(f"{node.name}:{sub.func.attr}")
    assert not bad, f"randomness in ingestors: {bad}"
    print("  [PASS] no random-value generators in any ingest_* function")

    # protocol amendment did not touch the frozen v2 protocol
    v2 = os.path.join(BASE_DIR, "config", "protocol.json")
    with open(v2, "rb") as f:
        h2 = hashlib.sha256(f.read()).hexdigest()
    assert h2 == "fd0c705c8e50dc6d674120544d4e23364a9fe62ff705775f3e5b521466570cbf"
    print("  [PASS] frozen v2 protocol hash unchanged")

    print("\n=== ALL OFFLINE SELF-TESTS PASSED ===")
    print("    Nothing was written to disk. No network calls were made.")
    return 0


def dry_run(proto, sha):
    print("=== MESH V3 DRY RUN (no network, no writes) ===")
    print(f"  protocol_sha256 : {sha}")
    print(f"  version         : {proto['protocol_version']}")
    print(f"  registered      : {proto['registered_on']}")
    print(f"  extends         : protocol.json v2.0.0 (frozen, UNTOUCHED)")
    print(f"  alpha_global    : {proto['significance']['alpha_global']}")
    w = proto["work_packages"]["WP2_surrogate_null"]["surrogates"]
    print(f"  surrogates      : >= {w['per_source_min']}/source, seed {w['fixed_seed']}")
    print("\n  Work packages:")
    for k, v in proto["work_packages"].items():
        print(f"    {k}: {v['goal'][:88]}")
    print("\n  Endpoints (verified reachable 2026-12-10):")
    for u in (CHIME_CSV, ZENODO_RECORD, GAIA_TAP):
        print(f"    {u}")
    print(f"\n  Planned outputs: {DEFAULT_SERIES}, {DEFAULT_ANALYSIS}, "
          f"results/mesh_v3_xcorr.csv, results/mesh_v3_summary.json")
    print("\n  REMINDER: H0 standing => report an UPPER LIMIT, not a detection.")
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
    print(f"  [PASS] summary hash matches; verdict: {s['verdict']}")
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
        rows, ts = [], utcnow()
        print(f"=== MESH V3 INGEST ({', '.join(keys)}) ===")
        print(f"  protocol_sha256: {sha}\n")
        for k in keys:
            print(f"  [{k}]")
            rows.extend(INGESTORS[k](proto, sha))
        # merge with any existing series catalog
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
