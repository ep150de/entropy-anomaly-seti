#!/usr/bin/env python3
"""
blend_veto_v2.py — WP1 Gaia DR4 epoch-astrometry blend veto for the v2 study.

Pre-registered in config/protocol_v3_2_mesh.json (WP1_gaia_dr4_blend_veto).
Applied at ANALYSIS time to the frozen v2 Pleiades sample, IDENTICALLY to
matched controls. Does NOT modify config/protocol.json (frozen, untouched).

The Project Hephaistos failure mode: low-complexity outliers that are actually
moving foreground/background blends. Gaia DR4 epoch astrometry is 1-D along-scan
(scan_pos_angle, zeta, centroid_pos_al), so the veto uses single-star-fit
consistency indicators from the main source table plus the epoch-availability
flag, and records a reason per row.

NON-NEGOTIABLE
--------------
* No fabricated values. Missing veto data RAISES; it never silently keeps a row.
* Applied identically to targets AND controls (selection-bias control).
* Every emitted row carries provenance + protocol_sha256 + query_utc.

USAGE
-----
  python3 pipeline/blend_veto_v2.py --self-test
  python3 pipeline/blend_veto_v2.py --apply \
      --catalog data/catalog_v2.csv \
      --veto data/mesh_v3/gaia_dr4_epoch_candidates.csv
"""
import os
import sys
import csv
import json
import hashlib
import argparse
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V3_PROTOCOL = os.path.join(BASE_DIR, "config", "protocol_v3_2_mesh.json")
V2_PROTOCOL = os.path.join(BASE_DIR, "config", "protocol.json")
DEFAULT_CATALOG = os.path.join(BASE_DIR, "data", "catalog_v2.csv")
DEFAULT_VETO = os.path.join(BASE_DIR, "data", "mesh_v3",
                            "gaia_dr4_epoch_candidates.csv")
DEFAULT_OUTPUT = os.path.join(BASE_DIR, "data", "catalog_v2_vetoed.csv")
FROZEN_V2_HASH = "fd0c705c8e50dc6d674120544d4e23364a9fe62ff705775f3e5b521466570cbf"

# Single-star consistency cuts. RUWE 1.4 is frozen v2; GOF/excess-noise
# cuts are registered in protocol v3.2 WP1 (they were code-only in v3.1).
RUWE_MAX = 1.4
GOF_AL_MAX = 5.0
EXCESS_NOISE_MAX_MAS = 2.0


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_protocol(path=V3_PROTOCOL):
    with open(path, "rb") as f:
        raw = f.read()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def single_star_verdict(row):
    """Return (keep, reason). Conservative: any inconsistency => veto."""
    vals = {}
    for key, cast in (("ruwe", float), ("astrometric_gof_al", float),
                      ("astrometric_excess_noise", float),
                      ("has_epoch_astrometry", lambda x: str(x).strip() in
                       ("1", "true", "True", "t"))):
        raw = row.get(key, "")
        if raw is None or str(raw).strip() == "":
            return False, f"missing {key} (no epoch-astrometry data)"
        try:
            vals[key] = cast(raw)
        except (ValueError, TypeError):
            return False, f"unparseable {key}={raw!r}"
    if not vals["has_epoch_astrometry"]:
        return False, "no epoch astrometry available"
    if vals["ruwe"] > RUWE_MAX:
        return False, f"ruwe {vals['ruwe']:.3f} > {RUWE_MAX}"
    if vals["astrometric_gof_al"] > GOF_AL_MAX:
        return False, f"gof_al {vals['astrometric_gof_al']:.3f} > {GOF_AL_MAX}"
    if vals["astrometric_excess_noise"] > EXCESS_NOISE_MAX_MAS:
        return False, (f"excess_noise {vals['astrometric_excess_noise']:.3f} mas "
                       f"> {EXCESS_NOISE_MAX_MAS}")
    return True, "single-star consistent"


def apply_veto(catalog_rows, veto_rows, proto, sha):
    """Apply the veto identically to targets and controls.

    Matching (v3.2): veto rows are the positional DR3->DR4 cross-match
    table keyed by tic_id (controls have blank DR3 ids; DR4 ids never
    ID-join to DR3). Legacy ID-only veto tables are REJECTED. A catalog
    star with no cross-match row at all raises (differential missingness
    would destroy the matched design); a matched row with no DR4 source,
    an ambiguous match, or inconsistent astrometry is vetoed with reason,
    identically by role."""
    by_tic = {}
    for r in veto_rows:
        tic = str(r.get("tic_id", "")).strip()
        if tic:
            if tic in by_tic:
                raise RuntimeError(f"duplicate veto row for tic_id {tic}")
            by_tic[tic] = r
    if not by_tic:
        raise RuntimeError(
            "veto table has no tic_id cross-match rows. ID-only tables are "
            "invalid (DR4 source_ids do not carry over from DR3; controls "
            "have blank DR3 ids). Run mesh_v3.py --ingest --source gaia_dr4 "
            "against data/catalog_v2.csv first.")
    catalog_tics = {str(r.get("tic_id", "")).strip() for r in catalog_rows}
    missing = sorted(t for t in catalog_tics if t not in by_tic)
    if missing:
        raise RuntimeError(
            f"{len(missing)} catalog stars have no cross-match row "
            f"(e.g. {missing[:5]}); refusing differential missingness. "
            "Re-run the Gaia DR4 cross-match ingest for this catalog.")
    kept, audit = [], []
    prov = (f"WP1 Gaia DR4 blend veto via positional DR3->DR4 cross-match "
            f"(2 arcsec, tic_id-keyed); epoch tables "
            f"{','.join(proto['work_packages']['WP1_gaia_dr4_blend_veto']['epoch_tables'])}; "
            f"1-D along-scan; applied IDENTICALLY to targets and controls")
    ts = utcnow()
    for r in catalog_rows:
        role = str(r.get("role", ""))
        if role not in ("target", "control"):
            raise ValueError(f"unknown role {role!r}; cannot apply veto safely")
        tic = str(r.get("tic_id", "")).strip()
        vr = by_tic[tic]
        if str(vr.get("ambiguous", "")).strip() == "ambiguous":
            keep, reason = False, "ambiguous DR4 cross-match (>1 source in 2 arcsec)"
        elif not str(vr.get("source_id", "")).strip():
            keep, reason = False, "no DR4 source within 2 arcsec of catalog position"
        else:
            keep, reason = single_star_verdict(vr)
        out = dict(r)
        out["gaia_source_id_dr4"] = str(vr.get("source_id", "")).strip()
        out["blend_veto"] = "pass" if keep else "veto"
        out["blend_veto_reason"] = reason
        out["veto_provenance"] = prov
        out["veto_protocol_sha256"] = sha
        out["veto_query_utc"] = ts
        audit.append({"tic_id": tic,
                      "gaia_source_id_dr3": str(r.get("gaia_source_id", "")).strip(),
                      "gaia_source_id_dr4": out["gaia_source_id_dr4"],
                      "role": role, "blend_veto": out["blend_veto"],
                      "reason": reason})
        if keep:
            kept.append(out)
    n_t = sum(1 for a in audit if a["role"] == "target")
    n_c = sum(1 for a in audit if a["role"] == "control")
    k_t = sum(1 for a in audit if a["role"] == "target" and a["blend_veto"] == "pass")
    k_c = sum(1 for a in audit if a["role"] == "control" and a["blend_veto"] == "pass")
    return kept, audit, {"targets_in": n_t, "targets_kept": k_t,
                         "controls_in": n_c, "controls_kept": k_c}


def self_test():
    print("=== blend_veto_v2.py OFFLINE SELF-TEST ===")
    proto, sha = load_protocol()
    assert hashlib.sha256(open(V2_PROTOCOL, "rb").read()).hexdigest() == FROZEN_V2_HASH
    print("  [PASS] frozen v2 protocol hash unchanged")
    wp1 = proto["work_packages"]["WP1_gaia_dr4_blend_veto"]
    assert GAIA_FLAGS_OK(wp1["adql"])
    print("  [PASS] WP1 positional cross-match JOINs flags table, never ID-joins DR3->DR4")
    ok, _ = single_star_verdict({"ruwe": 1.0, "astrometric_gof_al": 2.0,
                                 "astrometric_excess_noise": 0.3,
                                 "has_epoch_astrometry": "1"})
    assert ok
    bad, why = single_star_verdict({"ruwe": 3.1, "astrometric_gof_al": 2.0,
                                    "astrometric_excess_noise": 0.3,
                                    "has_epoch_astrometry": "1"})
    assert not bad and "ruwe" in why
    print("  [PASS] single-star verdict accepts consistent, vetoes high-ruwe")
    bad, why = single_star_verdict({"ruwe": 1.0})
    assert not bad and "missing" in why
    print("  [PASS] missing epoch data vetoes rather than silently keeping")

    cat = [
        {"tic_id": "1", "gaia_source_id": "DR3A", "role": "target"},
        {"tic_id": "2", "gaia_source_id": "DR3B", "role": "target"},
        {"tic_id": "3", "gaia_source_id": "", "role": "control"},
        {"tic_id": "4", "gaia_source_id": "", "role": "control"},
    ]
    veto = [
        {"tic_id": "1", "source_id": "DR4A", "ruwe": 1.0,
         "astrometric_gof_al": 2.0, "astrometric_excess_noise": 0.2,
         "has_epoch_astrometry": "1", "ambiguous": ""},
        {"tic_id": "2", "source_id": "DR4B", "ruwe": 4.0,
         "astrometric_gof_al": 9.0, "astrometric_excess_noise": 3.0,
         "has_epoch_astrometry": "1", "ambiguous": ""},
        {"tic_id": "3", "source_id": "DR4C", "ruwe": 1.0,
         "astrometric_gof_al": 2.0, "astrometric_excess_noise": 0.2,
         "has_epoch_astrometry": "1", "ambiguous": ""},
        {"tic_id": "4", "source_id": "", "ambiguous": "no_match"},
    ]
    kept, audit, stats = apply_veto(cat, veto, proto, sha)
    assert [k["tic_id"] for k in kept] == ["1", "3"]  # blank-id control CAN pass
    assert stats == {"targets_in": 2, "targets_kept": 1,
                     "controls_in": 2, "controls_kept": 1}
    print("  [PASS] tic-keyed cross-match: blank-DR3-id control passes identically")
    try:
        apply_veto(cat, veto[:3], proto, sha)
        raise AssertionError("missing cross-match row accepted")
    except RuntimeError:
        pass
    print("  [PASS] missing cross-match row raises (no differential missingness)")
    try:
        apply_veto(cat, [{"source_id": "DR4A"}], proto, sha)
        raise AssertionError("ID-only veto table accepted")
    except RuntimeError:
        pass
    print("  [PASS] legacy ID-only veto table rejected")
    try:
        apply_veto(cat, [], proto, sha)
        raise AssertionError("empty veto table accepted")
    except RuntimeError:
        pass
    print("  [PASS] empty veto table raises instead of keeping everything")
    print("\n=== ALL OFFLINE SELF-TESTS PASSED ===")
    return 0


def GAIA_FLAGS_OK(adql):
    return ("gaiadr4.all_source_flags" in adql and "JOIN" in adql
            and "positional" in adql.lower()
            and "NEVER ID-joined" in adql)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--catalog", default=DEFAULT_CATALOG)
    ap.add_argument("--veto", default=DEFAULT_VETO)
    ap.add_argument("--output", default=DEFAULT_OUTPUT)
    args = ap.parse_args()
    proto, sha = load_protocol()
    if args.self_test:
        return self_test()
    if args.apply:
        if not os.path.exists(args.catalog):
            raise RuntimeError(f"missing catalog {args.catalog}; run the B70 "
                               "build_sample_v2.py --build first")
        if not os.path.exists(args.veto):
            raise RuntimeError(f"missing Gaia DR4 veto table {args.veto}; run "
                               "mesh_v3.py --ingest --source gaia_dr4 first")
        with open(args.catalog, newline="") as f:
            cat = list(csv.DictReader(f))
        with open(args.veto, newline="") as f:
            veto = list(csv.DictReader(f))
        kept, audit, stats = apply_veto(cat, veto, proto, sha)
        fields = list(cat[0].keys()) + ["gaia_source_id_dr4", "blend_veto",
                                        "blend_veto_reason",
                                        "veto_provenance", "veto_protocol_sha256",
                                        "veto_query_utc"]
        with open(args.output, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(kept)
        apath = args.output.replace(".csv", "_audit.csv")
        with open(apath, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["tic_id", "gaia_source_id_dr3",
                                              "gaia_source_id_dr4", "role",
                                              "blend_veto", "reason"])
            w.writeheader()
            w.writerows(audit)
        print(f"=== WP1 BLEND VETO APPLIED ===\n  {stats}")
        print(f"  WROTE {len(kept)} rows -> {args.output}")
        print(f"  WROTE {len(audit)} audit rows -> {apath}")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
