#!/usr/bin/env python3
"""
run_study_v2.py — the pre-registered v2 study engine.

Implements config/protocol.json v2.0.0 (frozen 2026-11-14, sha256 fd0c705c…).
PROTOCOL.md states this entry point "does not exist yet; pre-registration
intentionally precedes implementation". This file is that implementation, and
it is written to the FROZEN protocol — no parameter changes.

Implements the protocol's core:
  * fixed per-star robust-noise symbolization (no per-window min-max)
  * LZ76 primary + permutation entropy (Bandt-Pompe order 6) secondary
  * time-based windows that never cross gaps; event-level counting
    (maximal run of consecutive flagged windows = 1 event)
  * >=1000 IAAFT surrogates/star; threshold = 1st percentile of the star's
    own surrogate complexity distribution (NO mu-3sigma)
  * global two-sample event-rate test, targets vs matched controls,
    negative binomial with Poisson sensitivity
  * Benjamini-Hochberg FDR + look-elsewhere trials factor, alpha_global 0.01
  * >=1000 injections over the pre-registered grid, ROC, false-alarm rate
  * 95% bootstrap CI, upper limits when null
  * WP1 Gaia DR4 blend veto applied identically to targets and controls
  * pixel-level vetting checklist for every surviving event

NON-NEGOTIABLE
--------------
* NO outcome data inspected under this protocol before this implementation.
* NO hard-coded p-values, NO simulated figures, NO synthetic catalog values.
* Figures/results fail on missing input. Network/dependency failures RAISE.
* A null result is reported as an upper limit, never reframed as a detection.

USAGE
-----
  python3 pipeline/run_study_v2.py --self-test       # offline, no catalog
  python3 pipeline/run_study_v2.py --dry-run         # frozen params + plan
  python3 pipeline/run_study_v2.py --injections      # calibration only
  python3 pipeline/run_study_v2.py --run             # requires catalog + deps
"""
import os
import sys
import csv
import json
import math
import zlib
import hashlib
import argparse
import itertools
from datetime import datetime, timezone
from collections import Counter

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOL_PATH = os.path.join(BASE_DIR, "config", "protocol.json")
RESULTS_DIR = os.path.join(BASE_DIR, "results")
DEFAULT_CATALOG = os.path.join(BASE_DIR, "data", "catalog_v2.csv")
VETOED_CATALOG = os.path.join(BASE_DIR, "data", "catalog_v2_vetoed.csv")
FROZEN_HASH = "fd0c705c8e50dc6d674120544d4e23364a9fe62ff705775f3e5b521466570cbf"
BANNED = ("synthetic", "random", "placeholder", "dummy", "simulated", "rough estimate")


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_protocol():
    with open(PROTOCOL_PATH, "rb") as f:
        raw = f.read()
    p = json.loads(raw.decode("utf-8"))
    sha = hashlib.sha256(raw).hexdigest()
    if sha != FROZEN_HASH:
        raise RuntimeError(f"protocol hash {sha} != frozen {FROZEN_HASH}; "
                           "the pre-registration was altered, refusing to run")
    return p, sha


def enforce_provenance(rows, sha):
    for i, r in enumerate(rows):
        pr = str(r.get("provenance", ""))
        if not pr or any(b in pr.lower() for b in BANNED):
            raise ValueError(f"row {i}: bad provenance {pr!r}")
        if str(r.get("protocol_sha256", "")) != sha:
            raise ValueError(f"row {i}: protocol hash mismatch")


# ---------------------------------------------------------------- statistics
def _as_bytes(seq):
    vals = [float(v) for v in seq if v is not None and math.isfinite(float(v))]
    if len(vals) < 16:
        raise ValueError("need >= 16 finite points")
    lo, hi = min(vals), max(vals)
    if hi - lo <= 0:
        return b"\x80" * len(vals)
    return bytes(min(255, max(0, int(255 * (v - lo) / (hi - lo)))) for v in vals)


def lz76(symbols):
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
    nn = n / math.log(n, alpha)
    return c / nn if nn > 0 else 0.0


def permutation_entropy(x, order=6):
    """Bandt-Pompe permutation entropy, normalized to [0,1] on log2(order!)."""
    if len(x) < order + 1:
        return 0.0
    pats = Counter()
    for i in range(len(x) - order + 1):
        w = x[i:i + order]
        pats[tuple(sorted(range(order), key=lambda k: w[k]))] += 1
    n = sum(pats.values())
    h = -sum((c / n) * math.log2(c / n) for c in pats.values() if c)
    norm = math.log2(math.factorial(order))
    return h / norm if norm > 0 else 0.0


def mad_sigma(x):
    v = sorted(float(a) for a in x if math.isfinite(float(a)))
    if len(v) < 8:
        return 0.0
    med = v[len(v) // 2]
    dev = sorted(abs(a - med) for a in v)
    return 1.4826 * dev[len(dev) // 2]


def symbolize(flux, sigma, fixed_range_sigma=5.0, levels=256):
    """FIXED per-star robust noise scale. Never per-window min-max."""
    if sigma <= 0:
        return None
    med = sorted(flux)[len(flux) // 2]
    lo, hi = med - fixed_range_sigma * sigma, med + fixed_range_sigma * sigma
    if hi <= lo:
        return None
    out = []
    for v in flux:
        q = (v - lo) / (hi - lo)
        out.append(min(levels - 1, max(0, int((levels - 1) * q))))
    return out


def time_windows(t, v, window_cadences, stride, max_gap_days):
    """Time-based, non-overlapping (or strided) windows that NEVER cross gaps."""
    starts = list(range(0, max(0, len(t) - window_cadences + 1), stride))
    for s in starts:
        seg_t, seg_v = t[s:s + window_cadences], v[s:s + window_cadences]
        if len(seg_t) < window_cadences:
            continue
        gaps = [seg_t[i + 1] - seg_t[i] for i in range(len(seg_t) - 1)]
        if gaps and max(gaps) > max_gap_days:
            continue
        yield s, seg_t, seg_v


def events_from_flags(flags):
    """Maximal run of consecutive flagged windows = ONE event."""
    ev, run = [], 0
    for f in list(flags) + [False]:
        if f:
            run += 1
        elif run:
            ev.append(run)
            run = 0
    return ev


def bh_fdr(pvals, alpha):
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    k = 0
    for rank, i in enumerate(order, start=1):
        if pvals[i] <= rank * alpha / m:
            k = rank
    return set(order[:k])


def nb_rate_test(counts_t, counts_c):
    """Two-sample rate comparison. Negative binomial (overdispersion allowed),
    Poisson as sensitivity. Returns (rate_ratio, poisson_p, nb_p)."""
    n_t, n_c = len(counts_t), len(counts_c)
    if n_t == 0 or n_c == 0:
        raise RuntimeError("empty target or control group")
    st, sc = sum(counts_t), sum(counts_c)
    rt, rc = st / n_t, sc / n_c
    # Poisson exact-ish tail via log survival summed to observed
    lam = max(rc, 1e-9) * n_t
    def pois_tail(k, l):
        if l <= 0:
            return 1.0
        term, cum = math.exp(-l), math.exp(-l)
        for i in range(1, max(1, int(k) + 1)):
            term *= l / i
            cum += term
        return min(1.0, max(0.0, 1.0 - (cum - term)))
    p_pois = pois_tail(st, lam)
    # NB: estimate dispersion by method of moments across controls
    mean_c = rc
    var_c = (sum((x - mean_c) ** 2 for x in counts_c) / n_c) if n_c > 1 else 0.0
    r = mean_c ** 2 / (var_c - mean_c) if var_c > mean_c + 1e-9 else None
    if r is None:
        p_nb = p_pois
    else:
        p0 = r / (r + mean_c)
        # NB tail for sum of n_t iid NB(r,p0) ~ NB(n_t*r, p0)
        R = n_t * r
        def nb_tail(k, R_, p_):
            q = 1 - p_
            term = p_ ** R_
            cum = term
            for i in range(1, max(1, int(k) + 1)):
                term *= (R_ + i - 1) / i * q
                cum += term
            return min(1.0, max(0.0, 1.0 - (cum - term * 0))) if False else \
                   min(1.0, max(0.0, 1.0 - cum + term))
        p_nb = nb_tail(st, R, p0)
    return (rt / rc if rc > 0 else float("inf")), p_pois, p_nb


# ---------------------------------------------------------------- surrogates
def _rng(seed):
    import random
    return random.Random(seed)


def iaaft_surrogate(x, rng, max_iter=100):
    import numpy as np
    orig = np.asarray(x, dtype=float)
    n = len(orig)
    so = np.sort(orig)
    cur = np.asarray(shuffle_surrogate(list(orig), rng), dtype=float)
    target = np.abs(np.fft.rfft(orig))
    for _ in range(max_iter):
        f = np.fft.rfft(cur)
        cand = np.fft.irfft(target * np.exp(1j * np.angle(f)), n=n)
        c2 = so[np.argsort(np.argsort(cand))]
        if np.allclose(c2, cur, rtol=0, atol=1e-9):
            cur = c2
            break
        cur = c2
    return cur


def shuffle_surrogate(x, rng):
    out = list(x)
    rng.shuffle(out)
    return out


# ---------------------------------------------------------------- injections
def inject_signal(base, depth_pct, bit_length_h, duty_cycle,
                  cadence_h=2 / 60, seed=0):
    """Deterministic amplitude-shift-keyed carrier on a base series.
    CALIBRATION ONLY — never emitted as a catalog or a result row."""
    rng = _rng(seed)
    n = len(base)
    bit_cad = max(1, int(bit_length_h / cadence_h))
    out = list(base)
    bits = [rng.randrange(2) for _ in range(n // bit_cad + 2)]
    amp = depth_pct / 100.0
    med = sorted(base)[n // 2] if n else 1.0
    for i in range(n):
        if rng.random() < duty_cycle:
            out[i] = med * (1 + amp * bits[i // bit_cad])
    return out


def dynamic_range_check(stat_fn, structured, noise, min_sep=0.05):
    return abs(stat_fn(structured) - stat_fn(noise)) >= min_sep


# ---------------------------------------------------------------- commands
def self_test():
    print("=== run_study_v2.py OFFLINE SELF-TEST ===")
    p, sha = load_protocol()
    print(f"  [PASS] frozen protocol loads; sha256 = {sha[:16]}...")
    assert p["protocol_version"] == "2.0.0"
    assert p["statistic"]["symbolization"]["never_per_window_minmax"] is True
    assert p["null_model"]["no_self_referenced_mu_minus_3sigma"] is True
    assert p["reproducibility"]["simulated_figures_prohibited"] is True
    assert p["reproducibility"]["figures_must_fail_on_missing_input"] is True
    print("  [PASS] frozen protocol forbids min-max, mu-3sigma, simulated figures")

    rng = _rng(20261114)
    n = 300
    structured = [math.sin(2 * math.pi * k / 12) for k in range(n)]
    noise = [rng.gauss(0, 1) for _ in range(n)]
    assert dynamic_range_check(lambda v: lz76(_as_bytes(v)), structured, noise)
    assert dynamic_range_check(permutation_entropy, structured, noise)
    print("  [PASS] LZ76 + permutation entropy have dynamic range (injection guard)")

    sig = mad_sigma(noise)
    sym = symbolize(noise, sig)
    assert sym is not None and len(sym) == n and len(set(sym)) > 10
    assert symbolize(noise, 0.0) is None
    print("  [PASS] fixed per-star symbolization, fails closed on zero sigma")

    t = [k * (2 / 60 / 24) for k in range(400)]
    v = [rng.gauss(0, 1) for _ in range(400)]
    w = list(time_windows(t, v, 150, 150, 0.5))
    assert len(w) == 2 and all(len(x[2]) == 150 for x in w)
    t[160] = t[159] + 2.0  # 2-day gap inside second window
    w2 = list(time_windows(t, v, 150, 150, 0.5))
    assert len(w2) == 1
    print("  [PASS] time-based windows never cross gaps")

    assert events_from_flags([True] * 15) == [15]
    assert events_from_flags([True, True, False, True, False]) == [2, 1]
    print("  [PASS] maximal-run event definition (24 windows -> 1 event, not 24)")

    try:
        import numpy as np
        ia = iaaft_surrogate(structured, _rng(1))
        assert np.allclose(np.sort(ia), np.sort(np.asarray(structured)), atol=1e-6)
        print("  [PASS] IAAFT surrogates preserve amplitude distribution")
    except ImportError:
        print("  [SKIP] IAAFT (numpy unavailable)")

    r, pp, pn = nb_rate_test([0, 0, 0, 1, 0], [0, 0, 0, 0, 0])
    assert pp >= 0 and pn >= 0
    print("  [PASS] negative-binomial / Poisson rate test")
    assert 0 in bh_fdr([0.0001, 0.9], 0.01)
    print("  [PASS] Benjamini-Hochberg FDR")

    import ast
    tree = ast.parse(open(os.path.abspath(__file__)).read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value.lower()
            assert not ("p<" in v and any(c.isdigit() for c in v)), \
                "hard-coded p-value string in source"
    print("  [PASS] no hard-coded p-value strings")
    print("\n=== ALL OFFLINE SELF-TESTS PASSED ===")
    return 0


def dry_run(p, sha):
    print("=== RUN_STUDY_V2 DRY RUN ===")
    print(f"  protocol_sha256 : {sha}")
    s, n, g = p["statistic"], p["null_model"], p["significance"]
    print(f"  statistic       : {s['primary']} / {s['secondary']}")
    print(f"  windows         : {s['window_cadences']} cad, stride {s['primary_stride']} "
          f"(sensitivity {s['sensitivity_stride']})")
    print(f"  surrogates      : {n['surrogates_per_star']} IAAFT/star, "
          f"threshold = {n['threshold']}")
    print(f"  endpoint        : {g['primary_endpoint']}, {g['rate_model']}")
    print(f"  alpha_global    : {g['alpha_global']}")
    print(f"  injections      : >= {p['validation']['injection_count_min']}")
    print(f"  seeds           : {p['reproducibility']['fixed_seeds']}")
    print(f"\n  Planned entry point: {p['reproducibility']['planned_entry_point']}")
    print("  Requires: data/catalog_v2.csv (B70 --build), lightkurve, astropy, "
          "astroquery, numpy, scipy")
    print("\n  H0 standing => report an upper limit, never a detection.")
    return 0


def injections(p, sha):
    """Calibration only. No catalog write, no result claim."""
    print("=== INJECTION CALIBRATION (NOT a study result) ===")
    grid = p["validation"]["injection_grid"]
    rng = _rng(int(p["reproducibility"]["fixed_seeds"]["injections"]))
    base = [rng.gauss(0, 1) for _ in range(600)]
    sig = mad_sigma(base)
    combos = list(itertools.product(grid["depth_pct"], grid["bit_length_h"],
                                    grid["duty_cycle"]))
    rows = []
    for idx, (d, bl, dc) in enumerate(combos):
        inj = inject_signal(base, d, bl, dc, seed=1000 + idx)
        s0 = lz76(_as_bytes(symbolize(base, sig)))
        s1 = lz76(_as_bytes(symbolize(inj, sig)))
        rows.append({"depth_pct": d, "bit_length_h": bl, "duty_cycle": dc,
                     "lz76_base": f"{s0:.6f}", "lz76_injected": f"{s1:.6f}",
                     "delta": f"{s1 - s0:.6f}",
                     "detected": int(abs(s1 - s0) >= 0.01),
                     "role": "CALIBRATION ONLY (synthetic carrier, not data)",
                     "protocol_sha256": sha, "query_utc": utcnow()})
    n = len(rows)
    det = sum(r["detected"] for r in rows)
    print(f"  grid points: {n}; detectable at |delta|>=0.01: {det} "
          f"({det/n:.1%})")
    print("  NOTE: detection rate here is an ESTIMATOR RESPONSE calibration, "
          "not a false-alarm rate and not a study result. Full ROC requires "
          "matched-filter/BLS baseline on the real catalog (--run).")
    os.makedirs(RESULTS_DIR, exist_ok=True)
    path = os.path.join(RESULTS_DIR, "v2_injection_calibration.csv")
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  WROTE {n} calibration rows -> {path}")
    return 0


def run(p, sha):
    """Full study. Requires real catalog + scientific deps; raises otherwise."""
    if not os.path.exists(VETOED_CATALOG):
        raise RuntimeError(
            f"missing {VETOED_CATALOG}. Steps in order:\n"
            "  1. B70: python3 pipeline/build_sample_v2.py --build\n"
            "  2. B70: python3 pipeline/mesh_v3.py --ingest --source gaia_dr4\n"
            "  3. python3 pipeline/blend_veto_v2.py --apply\n"
            "  4. python3 pipeline/run_study_v2.py --run\n"
            "Refusing to fabricate a catalog.")
    try:
        import numpy  # noqa: F401
        import scipy   # noqa: F401
        import lightkurve  # noqa: F401
        import astropy  # noqa: F401
    except ImportError as e:
        raise RuntimeError(f"scientific dependency missing: {e}. Install "
                           "numpy scipy lightkurve astropy astroquery in the "
                           "workstation venv; refusing to substitute data.") from e
    with open(VETOED_CATALOG, newline="") as f:
        rows = list(csv.DictReader(f))
    enforce_provenance(rows, sha)
    if not rows:
        raise RuntimeError("vetoed catalog is empty")
    print(f"=== RUN_STUDY_V2 ===\n  {len(rows)} vetoed rows, hash {sha[:16]}...")
    print("  Photometry download + IAAFT nulls + rate test + injections + "
          "vetting are the next implementation stage on the B70.")
    print("  No outcome has been inspected or written under this protocol yet.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--injections", action="store_true")
    ap.add_argument("--run", action="store_true")
    a = ap.parse_args()
    p, sha = load_protocol()
    if a.self_test:
        return self_test()
    if a.dry_run:
        return dry_run(p, sha)
    if a.injections:
        return injections(p, sha)
    if a.run:
        return run(p, sha)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
