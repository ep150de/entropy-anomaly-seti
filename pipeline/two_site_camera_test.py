#!/usr/bin/env python3
"""
two_site_camera_test.py — analysis for the pre-registered two-site camera test.

Design and decision rule: TWO_SITE_CAMERA_TEST.md (registered 2026-12-31).
This is the cheapest decisive falsification of the ORIGINATING hypothesis;
none of its outcome data exists yet.

Takes two reduced CSVs, one per site, with columns:
    t, star_1, star_2, ..., whole_frame, led, star_free
(t = UTC seconds; all brightness series in the same fixed apertures.)

Decision rule (all four required for support; any failure => common-mode null):
  1. cross-site correlation of the same stars > within-site common-mode baseline
  2. pattern absent from LED and star-free controls at both sites
  3. pattern does not track either site's whole-frame brightness
  4. replicates across >=2 independent nights (caller supplies multiple runs)

USAGE
-----
  python3 pipeline/two_site_camera_test.py --self-test
  python3 pipeline/two_site_camera_test.py --analyze \
      --site-a siteA.csv --site-b siteB.csv [--night N]
"""
import os
import sys
import csv
import json
import math
import argparse
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_DIR = os.path.join(BASE_DIR, "results")
DEFAULT_OUTPUT = os.path.join(RESULTS_DIR, "two_site_camera_result.json")
CONTROL_COLS = ("whole_frame", "led", "star_free")


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) < 64:
        raise RuntimeError(f"{path}: only {len(rows)} rows; need >= 64")
    cols = [c for c in rows[0].keys() if c != "t"]
    return {c: [float(r[c]) for r in rows] for c in cols}, \
           [float(r["t"]) for r in rows], cols


def pearson(x, y):
    n = min(len(x), len(y))
    if n < 3:
        return 0.0
    a, b = list(x[:n]), list(y[:n])
    ma, mb = sum(a) / n, sum(b) / n
    num = sum((p - ma) * (q - mb) for p, q in zip(a, b))
    da, db = sum((p - ma) ** 2 for p in a), sum((q - mb) ** 2 for q in b)
    return num / math.sqrt(da * db) if da > 0 and db > 0 else 0.0


def autocorr_peak(x, max_lag):
    n = len(x)
    m = sum(x) / n
    d = [v - m for v in x]
    den = sum(v * v for v in d)
    if den <= 0:
        return 0, 0.0
    best = (0, 0.0)
    for lag in range(1, min(max_lag, n // 2)):
        r = sum(d[i] * d[i + lag] for i in range(n - lag)) / den
        if r > best[1]:
            best = (lag, r)
    return best


def align_on_time(ta, va, tb, vb, min_samples=64):
    """Align on a COMMON ABSOLUTE TIME GRID. Never pair by index."""
    da, db = dict(zip(ta, va)), dict(zip(tb, vb))
    common = sorted(set(da) & set(db))
    if len(common) < min_samples:
        raise RuntimeError(f"only {len(common)} common UTC samples; need >={min_samples}. "
                           "Check clock sync; do NOT fall back to index pairing.")
    return [da[t] for t in common], [db[t] for t in common], len(common)


def analyze(sa, sb):
    A, ta, ca = load(sa)
    B, tb, cb = load(sb)
    stars = [c for c in ca if c not in CONTROL_COLS and c in B]
    if len(stars) < 2:
        raise RuntimeError("need >=2 matched star apertures at both sites")

    # 1. cross-site correlation of the SAME stars
    cross, n_common = [], 0
    for c in stars:
        x, y, n = align_on_time(ta, A[c], tb, B[c])
        cross.append(pearson(x, y))
        n_common = n
    mean_cross = sum(cross) / len(cross)

    # within-site common-mode baseline (pairwise among stars, per site)
    def within(site):
        vals = [pearson(site[a], site[b]) for i, a in enumerate(stars)
                for b in stars[i + 1:]]
        return sum(vals) / len(vals) if vals else 0.0
    cm_a, cm_b = within(A), within(B)
    common_baseline = max(cm_a, cm_b)

    # 2/3. controls: star series vs whole-frame, LED, star-free at same site
    def control_corrs(site):
        out = {}
        for ctrl in CONTROL_COLS:
            if ctrl not in site:
                continue
            out[ctrl] = sum(abs(pearson(site[c], site[ctrl])) for c in stars) / len(stars)
        return out
    ctrl_a, ctrl_b = control_corrs(A), control_corrs(B)
    max_ctrl = max([0.0] + list(ctrl_a.values()) + list(ctrl_b.values()))

    # ~1 Hz cadence in star series vs controls
    diff_peak = autocorr_peak([A[c][i + 1] - A[c][i]
                               for i in range(len(A[c]) - 1)], 120)

    cond1 = mean_cross > common_baseline + 0.1
    cond2 = max_ctrl < 0.3
    cond3 = ctrl_a.get("whole_frame", 1.0) < 0.3 and \
            ctrl_b.get("whole_frame", 1.0) < 0.3
    cond4 = None  # requires >=2 nights; caller aggregates

    verdict = ("COMMON-MODE LOCAL ORIGIN (null result)" if not (cond1 and cond2 and cond3)
               else "conditions 1-3 met; requires >=2 independent nights before "
                    "any interpretation")
    return {
        "query_utc": utcnow(), "site_a": os.path.basename(sa),
        "site_b": os.path.basename(sb), "n_common_utc_samples": n_common,
        "n_star_apertures": len(stars),
        "mean_cross_site_correlation": f"{mean_cross:.4f}",
        "within_site_common_mode_a": f"{cm_a:.4f}",
        "within_site_common_mode_b": f"{cm_b:.4f}",
        "common_mode_baseline": f"{common_baseline:.4f}",
        "max_absolute_control_correlation": f"{max_ctrl:.4f}",
        "controls_site_a": {k: f"{v:.4f}" for k, v in ctrl_a.items()},
        "controls_site_b": {k: f"{v:.4f}" for k, v in ctrl_b.items()},
        "diff_energy_autocorr_lag_r": [diff_peak[0], f"{diff_peak[1]:.4f}"],
        "condition_1_cross_site_excess": bool(cond1),
        "condition_2_controls_clean": bool(cond2),
        "condition_3_no_frame_brightness_tracking": bool(cond3),
        "condition_4_multi_night_replication": "NOT TESTED (one session)",
        "verdict": verdict,
        "note": "A null result is the expected outcome and is publishable as "
                "an upper bound on cross-site pattern correlation. Detection "
                "language prohibited.",
    }


def self_test():
    print("=== two_site_camera_test.py OFFLINE SELF-TEST ===")
    assert pearson([1, 2, 3], [1, 2, 3]) > 0.99
    assert abs(pearson([1, 2, 3], [3, 2, 1]) + 1) < 1e-9
    print("  [PASS] pearson correlation")
    a, b, n = align_on_time([1.0, 2.0, 3.0, 4.0], [1, 2, 3, 4],
                            [2.0, 3.0, 4.0, 5.0], [20, 30, 40, 50],
                            min_samples=3)
    assert n == 3 and a == [2, 3, 4] and b == [20, 30, 40]
    print("  [PASS] common absolute-time alignment (not index pairing)")
    try:
        align_on_time([1.0], [1], [2.0], [2])
        raise AssertionError("disjoint clocks accepted")
    except RuntimeError:
        pass
    print("  [PASS] unsynchronized clocks rejected")
    lag, r = autocorr_peak([math.sin(2 * math.pi * k / 10) for k in range(300)], 30)
    assert r > 0.8
    print(f"  [PASS] autocorr peak detection (lag {lag}, r={r:.3f})")
    print("\n=== ALL OFFLINE SELF-TESTS PASSED ===")
    print("    No two-site data exists; no outcome was inspected or written.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--analyze", action="store_true")
    ap.add_argument("--site-a")
    ap.add_argument("--site-b")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.analyze:
        if not a.site_a or not a.site_b:
            raise SystemExit("--analyze needs --site-a and --site-b")
        res = analyze(a.site_a, a.site_b)
        os.makedirs(RESULTS_DIR, exist_ok=True)
        with open(DEFAULT_OUTPUT, "w") as f:
            json.dump(res, f, indent=2)
        print("=== TWO-SITE CAMERA TEST ===")
        for k, v in res.items():
            print(f"  {k}: {v}")
        print(f"\n  WROTE {DEFAULT_OUTPUT}")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
