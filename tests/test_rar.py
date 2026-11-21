"""Unit tests for fitbit_data_pipeline.rar on small synthetic step-count records."""
import numpy as np
import pandas as pd
import pytest

from fitbit_data_pipeline import rar


def make_steps(days, pid="P1", start="2024-01-01", value_col="activity_steps"):
    """One row per minute. ``days`` is a list of 1440-long arrays (one per calendar day)."""
    values = np.concatenate(days).astype(float)
    ts = pd.date_range(start, periods=len(values), freq="min")
    return pd.DataFrame({"pid": pid, "date": ts.strftime("%Y-%m-%d"), "time": ts.strftime("%H:%M:%S"),
                         value_col: values})


def day_profile(active_start_h=8, active_end_h=20, active=10.0, rest_value=0.0):
    a = np.full(1440, rest_value)
    a[active_start_h * 60:active_end_h * 60] = active
    return a


# ---------- default (original) processing ----------

def test_edge_days_dropped_and_complete_days_only():
    steps = make_steps([day_profile()] * 5)
    out = rar.compute_rar(steps)
    assert list(out.date.astype(str)) == ["2024-01-02", "2024-01-03", "2024-01-04"]


def test_incomplete_day_skipped():
    days = [day_profile()] * 5
    steps = make_steps(days)
    steps = steps[~((steps.date == "2024-01-03") & (steps.time < "01:00:00"))]
    out = rar.compute_rar(steps)
    assert "2024-01-03" not in set(out.date.astype(str))


def test_m10_l5_ra_values():
    out = rar.compute_rar(make_steps([day_profile(active=10.0)] * 4))
    row = out.iloc[0]
    assert row.M10 == pytest.approx(10.0)
    assert row.L5 == pytest.approx(0.0)
    assert row.RA == pytest.approx(1.0)
    assert row.steps == pytest.approx(12 * 60 * 10)


def test_earliest_tie_gives_window_starting_at_midnight():
    # 08:00-20:00 active, 12 h of zeros: the earliest zero L5 window is 00:00-05:00.
    out = rar.compute_rar(make_steps([day_profile()] * 4))
    assert set(out.L5_midpoint) == {"02:30:00"}
    assert out.L5_tied.all()
    # M10 tied from 08:00-18:00 to 10:00-20:00; earliest starts 08:00 -> midpoint 13:00.
    assert set(out.M10_midpoint) == {"13:00:00"}


def test_all_zero_day_gives_nan_iv_and_ra():
    out = rar.compute_rar(make_steps([day_profile(), np.zeros(1440), day_profile()]))
    row = out.iloc[0]
    assert np.isnan(row.IV) and np.isnan(row.RA)
    assert row.M10 == 0 and row.L5_midpoint == "02:30:00" and row.M10_midpoint == "05:00:00"


def test_iv_alternating_is_four():
    # Alternating 0/1 every minute: mean squared difference 1, variance 0.25 -> IV = 4.
    a = np.tile([0.0, 1.0], 720)
    out = rar.compute_rar(make_steps([a] * 3))
    assert out.iloc[0].IV == pytest.approx(4.0)


def test_iv_smooth_profile_is_small():
    out = rar.compute_rar(make_steps([day_profile()] * 3))
    # Two transitions of size 10 in a day with variance 25.
    assert out.iloc[0].IV == pytest.approx((2 * 100 / 1439) / 25.0)


def test_is_perfectly_regular_is_one_minute_method():
    # Same value in every minute of an hour, identical days -> IS = 1.
    hourly = np.repeat(np.arange(24, dtype=float), 60)
    out = rar.compute_rar(make_steps([hourly] * 5))
    assert out.IS.iloc[0] == pytest.approx(1.0)
    assert out.IS.nunique() == 1  # participant-level constant


def test_is_lower_for_irregular_days():
    rng = np.random.default_rng(0)
    regular = rar.compute_rar(make_steps([day_profile()] * 6)).IS.iloc[0]
    shifted = [day_profile(active_start_h=s, active_end_h=s + 12) for s in rng.integers(0, 12, 6)]
    irregular = rar.compute_rar(make_steps(shifted)).IS.iloc[0]
    assert irregular < regular


# ---------- options ----------

def test_noon_boundary_labels_and_whole_night():
    # Sleep 21:00-07:00 (zeros), otherwise 6 steps/min.
    a = np.full(1440, 6.0)
    a[:7 * 60] = 0
    a[21 * 60:] = 0
    out = rar.compute_rar(make_steps([a] * 4), day_boundary="noon", exclude_edge_days=False)
    # Windows start at noon on days 1-3; the window starting on day 4 is incomplete.
    assert list(out.date.astype(str)) == ["2024-01-01", "2024-01-02", "2024-01-03"]
    # Earliest zero L5 window starts at 21:00 -> midpoint 23:30.
    assert set(out.L5_midpoint) == {"23:30:00"}


def test_centre_tie_handling():
    a = np.full(1440, 6.0)
    a[:7 * 60] = 0
    a[21 * 60:] = 0
    out = rar.compute_rar(make_steps([a] * 4), day_boundary="noon", ties="centre", exclude_edge_days=False)
    # Zero run 21:00-07:00 (10 h): tied 5-h windows start 21:00..02:00, centre start 23:30 -> midpoint 02:00.
    assert set(out.L5_midpoint) == {"02:00:00"}


def test_centre_half_minute_midpoint():
    a = np.full(1440, 6.0)
    a[60:60 + 301] = 0  # 301 zero minutes from 01:00: two tied windows (start 01:00 and 01:01)
    out = rar.compute_rar(make_steps([a] * 3), ties="centre")
    assert out.iloc[0].L5_midpoint == "03:30:30"
    out_e = rar.compute_rar(make_steps([a] * 3), ties="earliest")
    assert out_e.iloc[0].L5_midpoint == "03:30:00"


def test_min_daily_steps_and_min_m10():
    low = day_profile(active=1.0)  # 720 steps, M10 = 1
    mid = day_profile(active=3.0)  # 2160 steps, M10 = 3
    high = day_profile(active=10.0)
    steps = make_steps([high, low, mid, high, high])
    assert len(rar.compute_rar(steps)) == 3
    assert list(rar.compute_rar(steps, min_daily_steps=1000).date.astype(str)) == ["2024-01-03", "2024-01-04"]
    assert list(rar.compute_rar(steps, min_m10=5).date.astype(str)) == ["2024-01-04"]


def test_min_m10_does_not_change_is():
    rng = np.random.default_rng(1)
    days = [day_profile(active=a, active_start_h=s, active_end_h=s + 10)
            for a, s in zip([10, 3, 10, 8, 10, 2], rng.integers(5, 12, 6))]
    steps = make_steps(days)
    for method in ("minute", "hourly"):
        base = rar.compute_rar(steps, is_method=method, min_daily_steps=500)
        strict = rar.compute_rar(steps, is_method=method, min_daily_steps=500, min_m10=5)
        assert len(strict) < len(base)
        assert strict.IS.iloc[0] == pytest.approx(base.IS.iloc[0])


def test_hourly_is_uses_only_days_passing_step_criterion():
    regular = [day_profile()] * 4
    odd = day_profile(active=0.5, active_start_h=0, active_end_h=24)  # 720 steps, flat
    steps = make_steps(regular + [odd])
    with_odd = rar.compute_rar(steps, is_method="hourly", exclude_edge_days=False)
    without = rar.compute_rar(steps, is_method="hourly", exclude_edge_days=False, min_daily_steps=1000)
    assert without.IS.iloc[0] == pytest.approx(1.0)
    assert with_odd.IS.iloc[0] < 1.0


def test_presets_match_explicit_options():
    steps = make_steps([day_profile(active=a) for a in [10, 3, 10, 8, 10]])
    for name, opts in rar.PRESETS.items():
        pd.testing.assert_frame_equal(rar.compute_rar(steps, preset=name), rar.compute_rar(steps, **opts))


def test_default_is_original_preset():
    steps = make_steps([day_profile(active=a) for a in [10, 3, 10, 8, 10]])
    pd.testing.assert_frame_equal(rar.compute_rar(steps), rar.compute_rar(steps, preset="original"))


def test_multiple_participants_and_dayfirst_input():
    a = make_steps([day_profile()] * 3, pid="A")
    b = make_steps([day_profile(active=5)] * 3, pid="B", value_col="activity_steps")
    both = pd.concat([a, b])
    both["date"] = pd.to_datetime(both.date).dt.strftime("%d/%m/%Y")
    both = both.rename(columns={"activity_steps": "activity_count"})
    out = rar.compute_rar(both, value_col="activity_count", dayfirst=True)
    assert list(out.pid) == ["A", "B"]
    assert list(out.date.astype(str)) == ["2024-01-02", "2024-01-02"]


def test_invalid_options_raise():
    steps = make_steps([day_profile()] * 3)
    with pytest.raises(ValueError):
        rar.compute_rar(steps, day_boundary="6am")
    with pytest.raises(ValueError):
        rar.compute_rar(steps, ties="latest")
    with pytest.raises(ValueError):
        rar.compute_rar(steps, preset="nope")
    with pytest.raises(TypeError):
        rar.compute_rar(steps, window=5)


def test_empty_result_has_columns():
    out = rar.compute_rar(make_steps([day_profile()] * 2))  # both days are edge days
    assert out.empty and "L5_midpoint" in out.columns


def test_cli_writes_csv(tmp_path):
    from fitbit_data_pipeline.cli import run_rar
    src, dst = tmp_path / "steps.csv", tmp_path / "rar.csv"
    make_steps([day_profile()] * 4).to_csv(src, index=False)
    run_rar([str(src), str(dst), "--preset", "noon_centre", "--min-daily-steps", "0"])
    out = pd.read_csv(dst)
    assert len(out) == 3 and set(out.L5_midpoint) == {"02:00:00"}
