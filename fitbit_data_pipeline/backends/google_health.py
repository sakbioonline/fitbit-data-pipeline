"""Google Health API (v4) backend: the replacement for the Fitbit Web API.

Documentation: https://developers.google.com/health (migration guide:
https://developers.google.com/health/migration). Records are converted to the shapes described in
``backends.base`` so that the output CSVs have the same columns as with the Fitbit Web API.

Differences from the Fitbit Web API that affect the output:

* There is no sleep efficiency value in Google Health sleep records, so ``SleepEfficiency`` in
  ``all_sleep_data.csv`` is empty. The pipeline's own derived ``SE`` column is still computed.
* ``TimeInBed`` is the length of the sleep record (end - start) in minutes, as in the Fitbit API.
* Step data points are stored at 1-minute resolution. Minutes without a data point are written as
  0 steps (as the Fitbit intraday series did); a data point spanning several minutes is spread
  evenly over them.
* Heart rate is stored at up to 1-second resolution and is averaged to 1-minute values (rounded
  to whole beats per minute) to match the Fitbit 1-minute intraday series.
* Local times are UTC times plus the UTC offset stored with each data point.
"""
from __future__ import annotations

from datetime import date as date_cls, timedelta

import numpy as np
import pandas as pd

from .base import Backend, STEP_COLUMNS, HR_COLUMNS

API_BASE_URL = "https://health.googleapis.com/v4"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
LOGOUT_URL = "https://accounts.google.com/Logout"
SCOPE_PREFIX = "https://www.googleapis.com/auth/googlehealth."
SCOPES = [
    SCOPE_PREFIX + "sleep.readonly",
    SCOPE_PREFIX + "activity_and_fitness.readonly",         # steps (Fitbit scope: activity)
    SCOPE_PREFIX + "health_metrics_and_measurements.readonly",  # heart rate (Fitbit scope: heartrate)
    SCOPE_PREFIX + "profile.readonly",
]

DATA_POINTS = "/users/me/dataTypes/{data_type}/dataPoints"
IDENTITY = "/users/me/identity"

SLEEP_PAGE_SIZE = 25        # maximum for sleep
INTRADAY_PAGE_SIZE = 10000  # maximum for other data types

STAGE_LEVELS = {  # Google stage type -> Fitbit v1.2 level name
    "AWAKE": "wake", "LIGHT": "light", "DEEP": "deep", "REM": "rem",
}
CLASSIC_LEVELS = {"AWAKE": "awake", "RESTLESS": "restless", "ASLEEP": "asleep"}


def _offset(value) -> pd.Timedelta:
    """'-14400s' -> Timedelta(-4 h)."""
    if not value:
        return pd.Timedelta(0)
    return pd.Timedelta(seconds=float(str(value).rstrip("s")))


def _local(utc_time: str, offset) -> pd.Timestamp:
    """RFC 3339 UTC time + UTC offset -> naive local timestamp."""
    return pd.Timestamp(utc_time).tz_convert("UTC").tz_localize(None) + _offset(offset)


def _fitbit_time(ts: pd.Timestamp) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.000")


def _interval(obj: dict):
    """Local (start, end) of an object with startTime/endTime (+ offsets), possibly under 'interval'."""
    iv = obj.get("interval", obj)
    start = _local(iv["startTime"], iv.get("startUtcOffset"))
    end = _local(iv["endTime"], iv.get("endUtcOffset", iv.get("startUtcOffset")))
    return start, end


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def sleep_record_to_fitbit(point: dict) -> dict:
    """Convert one Google Health sleep data point to the Fitbit v1.2 sleep-log shape."""
    sleep = point["sleep"]
    start, end = _interval(sleep)
    classic = str(sleep.get("type", "")).upper() == "CLASSIC"
    levels_map = CLASSIC_LEVELS if classic else STAGE_LEVELS

    data = []
    for stage in sorted(sleep.get("stages", []), key=lambda s: _interval(s)[0]):
        s0, s1 = _interval(stage)
        data.append({"dateTime": _fitbit_time(s0),
                     "level": levels_map.get(str(stage.get("type", "")).upper(), str(stage.get("type", "")).lower()),
                     "seconds": int(round((s1 - s0).total_seconds()))})

    short = []
    for wake in sleep.get("shortAwakenings", []):
        w0, w1 = _interval(wake)
        short.append({"dateTime": _fitbit_time(w0), "level": "wake",
                      "seconds": int(round((w1 - w0).total_seconds()))})

    summary_in = (sleep.get("summary") or {})
    summary = {}
    for item in summary_in.get("stagesSummary", []):
        level = levels_map.get(str(item.get("type", "")).upper())
        if level:
            summary[level] = {"count": _int(item.get("count")), "minutes": _int(item.get("minutes"))}

    metadata = sleep.get("metadata") or {}
    main = metadata.get("mainSleep", metadata.get("main", sleep.get("mainSleep", sleep.get("main", False))))
    return {
        "dateOfSleep": end.strftime("%Y-%m-%d"),
        "startTime": _fitbit_time(start),
        "endTime": _fitbit_time(end),
        "duration": int(round((end - start).total_seconds() * 1000)),
        "timeInBed": int(round((end - start).total_seconds() / 60)),
        "minutesAsleep": _int(summary_in.get("minutesAsleep")),
        "minutesAwake": _int(summary_in.get("minutesAwake")),
        "minutesToFallAsleep": _int(summary_in.get("minutesToFallAsleep")),
        "minutesAfterWakeup": _int(summary_in.get("minutesAfterWakeUp")),
        "efficiency": None,  # not provided by the Google Health API
        "type": "classic" if classic else "stages",
        "isMainSleep": bool(main),
        "levels": {"data": data, "shortData": short, "summary": summary},
        "logId": point.get("name"),
    }


def _civil_filter(field: str, first_day: str, last_day: str) -> str:
    end = (date_cls.fromisoformat(last_day) + timedelta(days=1)).isoformat()
    return f'{field} >= "{first_day}" AND {field} < "{end}"'


class GoogleHealthBackend(Backend):
    name = "google"
    auth_url = AUTH_URL
    token_url = TOKEN_URL
    logout_url = LOGOUT_URL
    #: list method used for each data type (":reconcile" returns one de-duplicated stream across
    #: data sources; set to "" to use the plain list method)
    list_method = ":reconcile"

    def __init__(self, scopes=None, base_url=API_BASE_URL):
        self.scopes = list(scopes) if scopes is not None else list(SCOPES)
        self.base_url = base_url
        joined = " ".join(self.scopes)
        self.has_sleep = "sleep." in joined
        self.has_steps = "activity_and_fitness." in joined
        self.has_heart_rate = "health_metrics_and_measurements." in joined

    def authorization_url(self, oauth_session):
        # offline access gives a refresh token; consent forces it to be issued again on re-authorisation
        return oauth_session.authorization_url(self.auth_url, access_type="offline", prompt="consent")

    def account_ids(self, oauth_session, token):
        data = self._get(oauth_session, self.base_url + IDENTITY, "user identity", "(authorising)")
        return {v for v in (data.get("legacyUserId"), data.get("healthUserId")) if v}

    def _list(self, oauth_session, data_type, filter_, page_size, what, pid):
        url = self.base_url + DATA_POINTS.format(data_type=data_type) + self.list_method
        params = {"filter": filter_, "pageSize": page_size}
        points = []
        while True:
            data = self._get(oauth_session, url, what, pid, params=params)
            points.extend(data.get("dataPoints", []))
            token = data.get("nextPageToken")
            if not token:
                return points
            params = {**params, "pageToken": token}

    def fetch_sleep(self, oauth_session, user_id, days, consecutive):
        # One query over the whole period when days are consecutive, otherwise one per day.
        # As with the Fitbit range request, a record belongs to the date on which it ends.
        spans = [(days[0], days[-1])] if consecutive else [(d, d) for d in days]
        raw, seen = [], set()
        for first, last in spans:
            for point in self._list(oauth_session, "sleep",
                                    _civil_filter("sleep.interval.civil_end_time", first, last),
                                    SLEEP_PAGE_SIZE, f"sleep data {first} to {last}", user_id):
                key = point.get("name") or id(point)
                if key not in seen:
                    seen.add(key)
                    raw.append(point)
        records = sorted((sleep_record_to_fitbit(p) for p in raw), key=lambda r: r["startTime"])
        return raw, records

    def fetch_steps(self, oauth_session, user_id, day, pid):
        points = self._list(oauth_session, "steps", _civil_filter("steps.interval.civil_start_time", day, day),
                            INTRADAY_PAGE_SIZE, f"step data for {day}", pid)
        return steps_to_minutes(points, day, pid)

    def fetch_heart_rate(self, oauth_session, user_id, day, pid):
        points = self._list(oauth_session, "heart-rate",
                            _civil_filter("heart_rate.sample_time.civil_time", day, day),
                            INTRADAY_PAGE_SIZE, f"heart rate data for {day}", pid)
        return heart_rate_to_minutes(points, day, pid)


def steps_to_minutes(points: list, day: str, pid) -> pd.DataFrame:
    """Minute-level step counts for one local day (00:00-23:59), 0 where there is no data point.
    A day with no data points at all (device not worn or not synced) gives no rows, not 1440 zeros."""
    if not points:
        return pd.DataFrame(columns=STEP_COLUMNS)
    day_start = pd.Timestamp(day)
    minutes = np.zeros(1440)
    for point in points:
        steps = point.get("steps", {})
        start, end = _interval(steps)
        count = float(steps.get("count", 0) or 0)
        first = int(np.floor((start - day_start).total_seconds() / 60))
        last = max(first + 1, int(np.ceil((end - day_start).total_seconds() / 60)))
        span = range(max(first, 0), min(last, 1440))
        if len(span) == 0:
            continue
        # spread evenly over all minutes covered, keep only those inside this day
        minutes[list(span)] += count / (last - first)
    times = pd.date_range(day_start, periods=1440, freq="min")
    values = np.round(minutes, 6)
    values = values.astype(int) if np.all(values == np.round(values)) else values
    df = pd.DataFrame({"pid": pid, "date": day, "time": times.strftime("%H:%M:%S"), "activity_steps": values})
    return df[STEP_COLUMNS]


def heart_rate_to_minutes(points: list, day: str, pid) -> pd.DataFrame:
    """1-minute mean heart rate (whole bpm) for the minutes of one local day that have data."""
    rows = []
    for point in points:
        hr = point.get("heartRate", {})
        sample = hr.get("sampleTime", {})
        if "physicalTime" not in sample or hr.get("beatsPerMinute") is None:
            continue
        rows.append((_local(sample["physicalTime"], sample.get("utcOffset")), float(hr["beatsPerMinute"])))
    if not rows:
        return pd.DataFrame(columns=HR_COLUMNS)
    s = pd.DataFrame(rows, columns=["ts", "bpm"])
    s = s[s.ts.dt.strftime("%Y-%m-%d") == day]
    per_minute = s.groupby(s.ts.dt.floor("min")).bpm.mean().round().astype(int).sort_index()
    df = pd.DataFrame({"pid": pid, "date": day, "time": per_minute.index.strftime("%H:%M:%S"),
                       "heart_rate": per_minute.to_numpy()})
    return df[HR_COLUMNS]
