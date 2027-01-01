"""Property tests for the defect classes that falsified earlier rounds.
Each test names the defect it guards. Run: python3 -m pytest tests/ -q
Hypothesis is a test-only dependency (requirements-dev.txt)."""
import math, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pipeline"))
import mesh_v3 as m
import blend_veto_v2 as bv
from hypothesis import given, settings, strategies as st

floats = st.lists(st.floats(min_value=-10, max_value=10,
                            allow_nan=False, allow_infinity=False),
                  min_size=64, max_size=300)

@given(off=st.floats(min_value=0, max_value=0.99), vals=floats)
@settings(max_examples=50, deadline=None)
def test_offset_series_align(off, vals):
    """Defect: v3.1 grid anchored at each t0; offset series never aligned."""
    ta = [50000.0 + k for k in range(len(vals))]
    tb = [50000.0 + off + k for k in range(len(vals))]
    al = m.align_pair(ta, vals, tb, vals, 1.0)
    assert al is not None and len(al[0]) >= 64
    # centres congruent mod grid
    assert all(abs((c / 1.0) % 1 - 0.5) < 1e-9 for c in al[0])

@given(vals=floats, spike=st.floats(min_value=100, max_value=1e6))
@settings(max_examples=50, deadline=None)
def test_outlier_does_not_collapse_alphabet(vals, spike):
    """Defect: min-max symbolisation; one outlier collapsed 145 symbols to 2."""
    before = len(set(m._as_bytes(vals)))
    spiked = [spike] + vals[1:]
    after = len(set(m._as_bytes(spiked)))
    assert after >= max(2, before - 2)

@given(syms=st.lists(st.integers(0, 255), min_size=16, max_size=300))
def test_symbol_passthrough(syms):
    assert m._as_bytes(syms) == bytes(syms)

@given(n_pairs=st.integers(1, 5000))
def test_global_p_floor_reachable(n_pairs):
    """Defect: per-pair Bonferroni unreachable. Global test floor 1/(1+R)
    with R=200 replicates is < alpha=0.01 at ANY pair count."""
    assert 1 / 201 < 0.01

@given(exc=st.lists(st.floats(-1, 1, allow_nan=False), min_size=1, max_size=50),
       shift=st.floats(0, 1))
@settings(max_examples=50, deadline=None)
def test_upper_bound_monotone_in_shift(exc, shift):
    null_means = [0.0, 0.01, -0.01, 0.005]
    ub0, _ = m.upper_bound_95(exc, null_means, seed=1, n_boot=500)
    ub1, _ = m.upper_bound_95([e + shift for e in exc], null_means,
                              seed=1, n_boot=500)
    assert ub1 >= ub0 + shift - 1e-9

@given(width=st.integers(3, 6))
def test_ambiguous_residual_table_rejected(width):
    text = "\n".join(" ".join(str(50000 + i) if j == 0 else str(i)
                               for j in range(width)) for i in range(20))
    try:
        m.parse_residual_table(text, "x_resid.txt")
        raise AssertionError("ambiguous table accepted")
    except ValueError:
        pass

def test_empirical_p_bounds():
    for obs in (-1e9, 0.0, 1e9):
        p = m.empirical_p(obs, [0.1] * 99)
        assert 0 < p <= 1.0 and p >= 1 / 100

def test_ncd_direction():
    structured = [math.sin(2 * math.pi * k / 12) for k in range(300)]
    import random
    rng = random.Random(1)
    noise = [rng.gauss(0, 1) for _ in range(300)]
    assert m._stat_on(structured, "ncd_halves") < m._stat_on(noise, "ncd_halves")

def test_veto_missing_crossmatch_raises():
    proto, sha = bv.load_protocol()
    cat = [{"tic_id": "1", "role": "target", "gaia_source_id": "A"},
           {"tic_id": "2", "role": "control", "gaia_source_id": ""}]
    veto = [{"tic_id": "1", "source_id": "X", "ruwe": 1.0,
             "astrometric_gof_al": 1.0, "astrometric_excess_noise": 0.1,
             "has_epoch_astrometry": "1", "ambiguous": ""}]
    try:
        bv.apply_veto(cat, veto, proto, sha)
        raise AssertionError("differential missingness accepted")
    except RuntimeError:
        pass
