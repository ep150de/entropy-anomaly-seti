#!/usr/bin/env python3
"""
analyze_video_flicker.py — falsification test for a claimed 'network packet'
pattern in ground-based night-sky video.

Records from a live camera (Hawaiian observatory, 2026-11-18) were interpreted
as intelligent, synchronized information exchange between stars at interstellar
distances. This script tests that interpretation quantitatively.

Tests
-----
  1. Detect point-like sources in the dark sky region of the median frame.
  2. Extract per-source brightness time series (5x5 aperture).
  3. Mean pairwise correlation between independent sources.
       ~0    => independent variability
       ~+1   => COMMON-MODE (shared systematic)
  4. Correlation of each source with the WHOLE-FRAME mean brightness.
       High  => the sources follow camera exposure / AGC / compression.
  5. Autocorrelation of the aggregate light curve.
       A genuine repeating packet clock => sharp peak at a specific lag.
       Smooth decay => just temporal persistence.
  6. Autocorrelation of frame-difference energy.
       A ~1 Hz peak => encoder GOP / auto-exposure rhythm.

Input: raw grayscale frames produced by
  ffmpeg -i VIDEO -vf "scale=239:425,format=gray" \
         -f rawvideo -pix_fmt gray frames.raw

Usage: python3 pipeline/analyze_video_flicker.py --frames /path/frames.raw
"""
import argparse
import numpy as np

DEFAULT_W, DEFAULT_H = 239, 425


def analyse(path, w=DEFAULT_W, h=DEFAULT_H):
    raw = np.fromfile(path, dtype=np.uint8)
    n = len(raw) // (w * h)
    frames = raw[:n * w * h].reshape(n, h, w).astype(np.float32)
    print(f"frames={n} shape={frames.shape}")

    gmean = frames.mean(axis=(1, 2))
    print(f"global frame mean: {gmean.min():.2f}..{gmean.max():.2f} "
          f"(range {gmean.max()-gmean.min():.2f}, std {gmean.std():.3f})")

    med = np.median(frames, axis=0)
    colmean = med.mean(axis=0)
    dark_cols = np.where(colmean < np.percentile(colmean, 40))[0]
    sky = med[:, dark_cols.min():dark_cols.max()+1]
    thr = max(np.percentile(sky, 99.0), 60)
    ys, xs = np.where(sky > thr)
    cands = []
    for y, x in zip(ys, xs):
        gy, gx = y, x + dark_cols.min()
        if any(abs(gy - a) < 4 and abs(gx - b) < 4 for a, b in cands):
            continue
        cands.append((gy, gx))
    cands = cands[:40]
    print(f"dark sky columns: {dark_cols.min()}..{dark_cols.max()}")
    print(f"point sources tracked: {len(cands)}")

    lc = np.array([frames[:, max(0,y-2):y+3, max(0,x-2):x+3].mean(axis=(1,2))
                   for y, x in cands])
    lcn = lc / (np.median(lc, axis=1, keepdims=True) + 1e-6) - 1.0
    valid = [i for i in range(len(cands)) if lcn[i].std() > 1e-4]
    print(f"sources with measurable variation: {len(valid)}")

    results = {}
    if len(valid) >= 2:
        C = np.corrcoef(lcn[valid])
        off = C[np.triu_indices(len(valid), k=1)]
        off = off[np.isfinite(off)]
        results["mean_pairwise_corr"] = float(off.mean())
        print(f"mean pairwise correlation between sources: {off.mean():.3f}")
        print(f"  (~0 => independent; ~+1 => common-mode systematic)")

    gm = (gmean - gmean.mean()) / (gmean.std() + 1e-6)
    cc = []
    for i in valid:
        v = (lcn[i] - lcn[i].mean()) / (lcn[i].std() + 1e-6)
        cc.append(np.corrcoef(v, gm)[0, 1])
    cc = np.array([x for x in cc if np.isfinite(x)])
    if len(cc):
        results["mean_corr_with_frame"] = float(cc.mean())
        print(f"mean corr(source, global frame brightness): {cc.mean():.3f}")
        print(f"  (high => sources follow camera exposure/compression)")

    agg = lcn[valid].mean(axis=0) if valid else gmean
    a = (agg - agg.mean()) / (agg.std() + 1e-6)
    ac = np.correlate(a, a, mode='full')[len(a)-1:]
    ac /= ac[0]
    peak = int(np.argmax(ac[5:300]) + 5)
    results["aggregate_acf_peak_lag"] = peak
    results["aggregate_acf_peak_r"] = float(ac[peak])
    print(f"aggregate ACF strongest lag: {peak} frames ({peak/30:.2f}s), r={ac[peak]:.3f}")

    d = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    dd = d - d.mean()
    acd = np.correlate(dd, dd, mode='full')[len(dd)-1:]
    acd /= (acd[0] + 1e-9)
    results["diff_acf_1Hz"] = float(acd[30]) if len(acd) > 30 else None
    for lag in [15, 30, 60, 90, 250]:
        if lag < len(acd):
            print(f"diff-energy ACF lag {lag} frames ({lag/30:.1f}s): {acd[lag]:+.3f}")
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True)
    ap.add_argument("--width", type=int, default=DEFAULT_W)
    ap.add_argument("--height", type=int, default=DEFAULT_H)
    args = ap.parse_args()
    analyse(args.frames, args.width, args.height)


if __name__ == "__main__":
    main()
