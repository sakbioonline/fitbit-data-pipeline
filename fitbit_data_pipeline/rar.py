"""Non-parametric rest-activity rhythm (RAR) measures from minute-level step counts.

Measures
--------
IS            Interdaily stability (participant level).
IV            Intradaily variability (per day).
M10, L5       Mean activity (steps/min) of the most active 10 h and least active 5 h window of each day.
RA            Relative amplitude, (M10 - L5) / (M10 + L5).
M10_midpoint  Clock time at the centre of the M10 window.
L5_midpoint   Clock time at the centre of the L5 window.

Processing choices (all selectable)
-----------------------------------
day_boundary     "midnight": calendar days 00:00-24:00, labelled with that date.
                 "noon":     12:00 on day D to 12:00 on day D+1, labelled D, so a whole night falls
                             in one window (the night starting on the evening of D is labelled D).
ties             How the M10/L5 window is chosen when several windows share the extreme value
                 (common for L5, because children take no steps for most of the night).
                 "earliest": the first such window in the day (behaviour of the original analysis).
                 "centre":   the centre of the longest run of consecutive tied windows.
min_daily_steps  Exclude days with fewer total steps (e.g. 1000). None = no criterion.
min_m10          Exclude days with M10 below this value in steps/min (e.g. 5) from the day-level
                 output. None = no criterion. This criterion does not change IS (see is_method).
exclude_edge_days
                 Drop the first and last calendar day of each participant's record before any
                 computation (partial days at the start and end of a recording).
is_method        "minute": IS from all minute-level samples in the analysed range, before any wear
                           criterion is applied (original analysis).
                 "hourly": IS from the 24 hourly means of the complete days that pass
                           min_daily_steps (min_m10 is not applied to IS).

Only complete days (1440 one-minute samples in the window) are analysed. The behaviour of
both wear criteria with respect to IS matches the sensitivity analyses reported in the paper.

The default settings reproduce the processing of the original analysis in
Saka et al. (Sleep Advances): midnight-to-midnight days, earliest tied window, first and last
day of each record dropped, complete days only (1440 minutes), no step or M10 criterion,
minute-level IS. ``PRESETS`` names the variants reported in the paper's sensitivity analysis.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

__all__ = ["compute_rar", "rar_for_participant", "PRESETS"]

MINUTES_PER_DAY = 1440
M10_WINDOW = 600  # minutes
L5_WINDOW = 300  # minutes
TIE_ATOL = 1e-9
TIE_RTOL = 1e-5  # numpy.isclose default, as in the recomputation used for the paper

PRESETS = {
    # Original processing (paper, primary analysis).
    "original": dict(day_boundary="midnight", ties="earliest", min_daily_steps=None, min_m10=None,
                     exclude_edge_days=True, is_method="minute"),
    # Original processing, low-wear days removed.
    "original_m10_5": dict(day_boundary="midnight", ties="earliest", min_daily_steps=None, min_m10=5,
                           exclude_edge_days=True, is_method="minute"),
    # Recomputed: noon-to-noon days, tie-centred midpoints, >= 1000 steps/day.
    "noon_centre": dict(day_boundary="noon", ties="centre", min_daily_steps=1000, min_m10=None,
                        exclude_edge_days=False, is_method="hourly"),
    # As noon_centre, with the stricter wear criterion M10 >= 5 steps/min.
    "noon_centre_m10_5": dict(day_boundary="noon", ties="centre", min_daily_steps=1000, min_m10=5,
                              exclude_edge_days=False, is_method="hourly"),
}

_COLUMNS = ["pid", "date", "steps", "IS", "IV", "RA", "M10", "L5", "M10_midpoint", "L5_midpoint",
            "M10_tied", "L5_tied"]


def _window_position(roll: np.ndarray, target: float, win: int, ties: str, pick: str) -> float:
    """Minutes from the start of the day to the centre of the selected window."""
    if ties == "earliest":
        # Same selection as pandas Series.idxmax()/idxmin() on the rolling mean (first occurrence).
        end = int(np.nanargmax(roll) if pick == "max" else np.nanargmin(roll))
    elif ties == "centre":
        idx = np.where(np.isclose(roll, target, rtol=TIE_RTOL, atol=TIE_ATOL))[0]
        runs = np.split(idx, np.where(np.diff(idx) != 1)[0] + 1)
        best = max(runs, key=len)  # first of the longest runs
        end = (best[0] + best[-1]) / 2.0
    else:
        raise ValueError(f"ties must be 'earliest' or 'centre', not {ties!r}")
    return end - (win - 1) + win / 2.0


def _clock(start: pd.Timestamp, minutes: float) -> str:
    return (start + pd.Timedelta(minutes=minutes)).strftime("%H:%M:%S")


def _day_measures(ts: pd.DatetimeIndex, a: np.ndarray, ties: str) -> dict:
    s = pd.Series(a)
    r10 = s.rolling(M10_WINDOW).mean().to_numpy()
    r5 = s.rolling(L5_WINDOW).mean().to_numpy()
    m10 = float(np.nanmax(r10))
    l5 = float(np.nanmin(r5))
    m10_pos = _window_position(r10, m10, M10_WINDOW, ties, "max")
    l5_pos = _window_position(r5, l5, L5_WINDOW, ties, "min")

    iv_num = np.sum(np.diff(a) ** 2) / (len(a) - 1)
    iv_den = np.sum((a - a.mean()) ** 2) / len(a)
    return {
        "steps": float(a.sum()),
        "IV": iv_num / iv_den if iv_den != 0 else np.nan,
        "RA": (m10 - l5) / (m10 + l5) if (m10 + l5) > 0 else np.nan,
        "M10": m10,
        "L5": l5,
        "M10_midpoint": _clock(ts[0], m10_pos),
        "L5_midpoint": _clock(ts[0], l5_pos),
        "M10_tied": bool(np.isclose(r10, m10, rtol=TIE_RTOL, atol=TIE_ATOL).sum() > 1),
        "L5_tied": bool(np.isclose(r5, l5, rtol=TIE_RTOL, atol=TIE_ATOL).sum() > 1),
        "_hourly": s.groupby(ts.hour).mean().reindex(range(24)).to_numpy(),
    }


def _is_minute(x: pd.Series) -> float:
    """IS from minute samples: n * sum_h (mean_h - mean)^2 / (24 * sum_i (x_i - mean)^2)."""
    mean = x.mean()
    hourly = x.groupby(x.index.hour).mean()
    den = 24 * np.sum((x.to_numpy() - mean) ** 2)
    return float(len(x) * np.sum((hourly.to_numpy() - mean) ** 2) / den) if den != 0 else np.nan


def _is_hourly(hourly_by_day: list[np.ndarray]) -> float:
    """IS from a days x 24 matrix of hourly means."""
    if not hourly_by_day:
        return np.nan
    h = np.vstack(hourly_by_day)
    grand = h.mean()
    den = ((h - grand) ** 2).mean()
    return float(((h.mean(axis=0) - grand) ** 2).mean() / den) if den > 0 else np.nan


def rar_for_participant(x: pd.Series, pid=None, *, day_boundary: str = "midnight", ties: str = "earliest",
                        min_daily_steps: Optional[float] = None, min_m10: Optional[float] = None,
                        exclude_edge_days: bool = True, is_method: str = "minute") -> pd.DataFrame:
    """RAR measures for one participant.

    ``x`` is a Series of minute-level step counts indexed by local timestamps (one sample per minute).
    Returns one row per included day.
    """
    if day_boundary not in ("midnight", "noon"):
        raise ValueError(f"day_boundary must be 'midnight' or 'noon', not {day_boundary!r}")
    if is_method not in ("minute", "hourly"):
        raise ValueError(f"is_method must be 'minute' or 'hourly', not {is_method!r}")

    x = x.sort_index()
    x = x[~x.index.duplicated(keep="first")].astype(float)
    if x.empty:
        return pd.DataFrame(columns=_COLUMNS)

    if exclude_edge_days:
        first = x.index.min().normalize() + pd.Timedelta(days=1)
        last = x.index.max().normalize()
        x = x[(x.index >= first) & (x.index < last)]
        if x.empty:
            return pd.DataFrame(columns=_COLUMNS)

    offset = pd.Timedelta(hours=12) if day_boundary == "noon" else pd.Timedelta(0)
    rows, is_days = [], []
    for day in pd.date_range(x.index.min().normalize(), x.index.max().normalize()):
        start = day + offset
        win = x[(x.index >= start) & (x.index < start + pd.Timedelta(days=1))]
        if len(win) < MINUTES_PER_DAY:
            continue  # complete days only
        row = _day_measures(win.index, win.to_numpy(), ties)
        if min_daily_steps is not None and row["steps"] < min_daily_steps:
            continue
        is_days.append(row["_hourly"])
        if min_m10 is not None and row["M10"] < min_m10:
            continue
        row["pid"] = pid
        row["date"] = day.date()
        rows.append(row)

    is_value = _is_minute(x) if is_method == "minute" else _is_hourly(is_days)
    out = pd.DataFrame(rows, columns=[c for c in _COLUMNS if c != "IS"] + ["_hourly"])
    out["IS"] = is_value
    return out[_COLUMNS]


def compute_rar(steps: pd.DataFrame, *, preset: Optional[str] = None, value_col: str = "activity_steps",
                id_col: str = "pid", date_col: str = "date", time_col: str = "time", dayfirst: bool = False,
                **options) -> pd.DataFrame:
    """RAR measures for every participant in a minute-level step-count table.

    The table has one row per minute with participant id, local date, local time and step count,
    as written by the pipeline to ``all_step_counts.csv`` (columns pid, date, time, activity_steps).

    Processing options are those of :func:`rar_for_participant`; ``preset`` (a key of ``PRESETS``)
    sets them all at once, and explicit keyword options override the preset.
    Set ``dayfirst=True`` for dates written as dd/mm/yyyy.
    """
    settings = dict(PRESETS["original"])
    if preset is not None:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset!r}; choose from {sorted(PRESETS)}")
        settings.update(PRESETS[preset])
    unknown = set(options) - set(settings)
    if unknown:
        raise TypeError(f"unknown option(s): {sorted(unknown)}")
    settings.update(options)

    df = steps[[id_col, date_col, time_col, value_col]].copy()
    df["_ts"] = pd.to_datetime(df[date_col].astype(str) + " " + df[time_col].astype(str),
                               format="mixed", dayfirst=dayfirst, errors="coerce")
    df = df.dropna(subset=["_ts", value_col])

    parts = [rar_for_participant(g.set_index("_ts")[value_col], pid, **settings)
             for pid, g in df.groupby(id_col, sort=True)]
    parts = [p for p in parts if not p.empty]
    if not parts:
        return pd.DataFrame(columns=_COLUMNS)
    return pd.concat(parts, ignore_index=True)
