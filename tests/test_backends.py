"""Backend tests with mocked HTTP responses (no network, no real accounts).

The Google Health API payloads follow the examples in https://developers.google.com/health.
"""
import json
import os

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("client_id", "test-client")
os.environ.setdefault("client_secret", "test-secret")

import fitbit_data_pipeline.Utility as util  # noqa: E402
from fitbit_data_pipeline.backends import (ApiError, FitbitWebBackend, GoogleHealthBackend,  # noqa: E402
                                           get_backend)
from fitbit_data_pipeline.backends import google_health as gh  # noqa: E402


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    monkeypatch.setattr("fitbit_data_pipeline.backends.base.time.sleep", lambda s: None)


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class FakeSession:
    """Routes requests by URL substring; records calls."""

    def __init__(self, routes):
        self.routes = routes  # list of (substring, callable(params) -> (status, payload))
        self.calls = []

    def request(self, method, url, params=None, json=None):
        self.calls.append((method, url, dict(params or {})))
        for key, handler in self.routes:
            if key in url:
                status, payload = handler(params or {})
                return FakeResponse(status, payload)
        return FakeResponse(404, {"error": "no route"})


# ---------------- Google Health sample payloads ----------------

def g_interval(start, end, offset="0s"):
    return {"startTime": start, "startUtcOffset": offset, "endTime": end, "endUtcOffset": offset}


GOOGLE_SLEEP = {
    "name": "users/me/dataTypes/sleep/dataPoints/1",
    "sleep": {
        "interval": g_interval("2024-11-05T20:00:00Z", "2024-11-06T06:00:00Z", "0s"),
        "type": "STAGES",
        "stages": [
            {**g_interval("2024-11-05T20:00:00Z", "2024-11-05T20:20:00Z"), "type": "AWAKE"},
            {**g_interval("2024-11-05T20:20:00Z", "2024-11-06T01:00:00Z"), "type": "LIGHT"},
            {**g_interval("2024-11-06T01:00:00Z", "2024-11-06T03:00:00Z"), "type": "DEEP"},
            {**g_interval("2024-11-06T03:00:00Z", "2024-11-06T05:50:00Z"), "type": "REM"},
            {**g_interval("2024-11-06T05:50:00Z", "2024-11-06T06:00:00Z"), "type": "AWAKE"},
        ],
        "shortAwakenings": [{**g_interval("2024-11-06T02:00:00Z", "2024-11-06T02:01:00Z"), "type": "AWAKE"}],
        "metadata": {"mainSleep": True, "nap": False},
        "summary": {"minutesInSleepPeriod": "600", "minutesAsleep": "570", "minutesAwake": "30",
                    "minutesToFallAsleep": "20", "minutesAfterWakeUp": "10",
                    "stagesSummary": [{"type": "AWAKE", "minutes": "30", "count": "3"},
                                      {"type": "LIGHT", "minutes": "280", "count": "10"},
                                      {"type": "DEEP", "minutes": "120", "count": "4"},
                                      {"type": "REM", "minutes": "170", "count": "5"}]},
    },
}

FITBIT_SLEEP = {  # the same night in Fitbit Web API v1.2 form
    "dateOfSleep": "2024-11-06", "startTime": "2024-11-05T20:00:00.000", "endTime": "2024-11-06T06:00:00.000",
    "timeInBed": 600, "minutesAsleep": 570, "minutesAwake": 30, "efficiency": 95, "type": "stages",
    "isMainSleep": True,
    "levels": {
        "data": [{"dateTime": "2024-11-05T20:00:00.000", "level": "wake", "seconds": 1200},
                 {"dateTime": "2024-11-05T20:20:00.000", "level": "light", "seconds": 16800},
                 {"dateTime": "2024-11-06T01:00:00.000", "level": "deep", "seconds": 7200},
                 {"dateTime": "2024-11-06T03:00:00.000", "level": "rem", "seconds": 10200},
                 {"dateTime": "2024-11-06T05:50:00.000", "level": "wake", "seconds": 600}],
        "shortData": [{"dateTime": "2024-11-06T02:00:00.000", "level": "wake", "seconds": 60}],
        "summary": {"wake": {"count": 3, "minutes": 30}, "light": {"count": 10, "minutes": 280},
                    "deep": {"count": 4, "minutes": 120}, "rem": {"count": 5, "minutes": 170}},
    },
}


def test_get_backend():
    assert isinstance(get_backend(), GoogleHealthBackend)
    assert isinstance(get_backend("fitbit"), FitbitWebBackend)
    with pytest.raises(ValueError):
        get_backend("garmin")


def test_google_sleep_conversion_fields():
    rec = gh.sleep_record_to_fitbit(GOOGLE_SLEEP)
    assert rec["dateOfSleep"] == "2024-11-06"
    assert rec["startTime"] == "2024-11-05T20:00:00.000"
    assert rec["timeInBed"] == 600
    assert rec["minutesAsleep"] == 570 and rec["minutesAwake"] == 30
    assert rec["efficiency"] is None
    assert rec["isMainSleep"] is True and rec["type"] == "stages"
    assert [d["level"] for d in rec["levels"]["data"]] == ["wake", "light", "deep", "rem", "wake"]
    assert rec["levels"]["summary"]["deep"] == {"count": 4, "minutes": 120}


def test_google_and_fitbit_give_same_output_columns_and_values():
    g_sleep, g_stages = util.process_sleep_response("P1", [gh.sleep_record_to_fitbit(GOOGLE_SLEEP)])
    f_sleep, f_stages = util.process_sleep_response("P1", [FITBIT_SLEEP])
    assert list(g_sleep.columns) == list(f_sleep.columns)
    assert list(g_stages.columns) == list(f_stages.columns)
    pd.testing.assert_frame_equal(g_stages, f_stages)
    same = [c for c in f_sleep.columns if c != "SleepEfficiency"]
    pd.testing.assert_frame_equal(g_sleep[same], f_sleep[same])
    assert g_sleep.SleepEfficiency.isna().all()


def test_google_local_time_uses_utc_offset():
    point = json.loads(json.dumps(GOOGLE_SLEEP))
    s = point["sleep"]
    for obj in [s["interval"], *s["stages"], *s["shortAwakenings"]]:
        obj["startUtcOffset"] = obj["endUtcOffset"] = "-18000s"  # UTC-5
    rec = gh.sleep_record_to_fitbit(point)
    assert rec["startTime"] == "2024-11-05T15:00:00.000"
    assert rec["dateOfSleep"] == "2024-11-06"  # ends 01:00 local


def test_google_classic_sleep_levels():
    point = {"sleep": {"interval": g_interval("2024-11-05T20:00:00Z", "2024-11-05T21:00:00Z"), "type": "CLASSIC",
                       "stages": [{**g_interval("2024-11-05T20:00:00Z", "2024-11-05T21:00:00Z"), "type": "ASLEEP"}],
                       "summary": {"minutesAsleep": "60", "minutesAwake": "0"}}}
    rec = gh.sleep_record_to_fitbit(point)
    assert rec["type"] == "classic" and rec["levels"]["data"][0]["level"] == "asleep"


def test_google_steps_minutes_filled_and_spread():
    points = [
        {"steps": {"interval": g_interval("2024-11-05T08:00:00Z", "2024-11-05T08:01:00Z"), "count": "40"}},
        {"steps": {"interval": g_interval("2024-11-05T09:00:00Z", "2024-11-05T09:03:00Z"), "count": "30"}},
        {"steps": {"interval": g_interval("2024-11-05T23:59:00Z", "2024-11-06T00:01:00Z"), "count": "10"}},
    ]
    df = gh.steps_to_minutes(points, "2024-11-05", "P1")
    assert list(df.columns) == ["pid", "date", "time", "activity_steps"]
    assert len(df) == 1440 and df.time.iloc[0] == "00:00:00" and df.time.iloc[-1] == "23:59:00"
    v = df.set_index("time").activity_steps
    assert v["08:00:00"] == 40
    assert v["09:00:00"] == v["09:01:00"] == v["09:02:00"] == 10
    assert v["23:59:00"] == 5  # half of a point that runs into the next day
    assert v.sum() == 40 + 30 + 5


def test_google_heart_rate_minute_means():
    def sample(t, bpm):
        return {"heartRate": {"sampleTime": {"physicalTime": t, "utcOffset": "3600s"}, "beatsPerMinute": str(bpm)}}
    points = [sample("2024-11-05T07:00:05Z", 70), sample("2024-11-05T07:00:35Z", 73),
              sample("2024-11-05T07:01:00Z", 80), sample("2024-11-05T23:30:00Z", 60)]  # last is next local day
    df = gh.heart_rate_to_minutes(points, "2024-11-05", "P1")
    assert list(df.columns) == ["pid", "date", "time", "heart_rate"]
    assert df.time.tolist() == ["08:00:00", "08:01:00"]
    assert df.heart_rate.tolist() == [72, 80]


def test_google_list_paginates_and_filters():
    pages = {None: {"dataPoints": [GOOGLE_SLEEP], "nextPageToken": "p2"},
             "p2": {"dataPoints": [{**GOOGLE_SLEEP, "name": "users/me/dataTypes/sleep/dataPoints/2"}]}}
    session = FakeSession([("/dataTypes/sleep/dataPoints:reconcile", lambda p: (200, pages[p.get("pageToken")]))])
    raw, records = GoogleHealthBackend().fetch_sleep(session, "X", ["2024-11-05", "2024-11-06"], True)
    assert len(raw) == 2 and len(records) == 2
    first = session.calls[0][2]
    assert first["filter"] == ('sleep.interval.civil_end_time >= "2024-11-05" AND '
                               'sleep.interval.civil_end_time < "2024-11-07"')
    assert first["pageSize"] == 25


def test_google_account_ids():
    session = FakeSession([("/users/me/identity", lambda p: (200, {"legacyUserId": "A1B2C3",
                                                                    "healthUserId": "1112223"}))])
    assert GoogleHealthBackend().account_ids(session, {}) == {"A1B2C3", "1112223"}


def test_google_scopes_control_streams():
    b = GoogleHealthBackend(scopes=[gh.SCOPE_PREFIX + "sleep.readonly",
                                    gh.SCOPE_PREFIX + "health_metrics_and_measurements.readonly"])
    assert b.has_sleep and b.has_heart_rate and not b.has_steps


def test_google_authorization_url_requests_offline_access():
    from requests_oauthlib import OAuth2Session
    url, _ = GoogleHealthBackend().authorization_url(
        OAuth2Session("cid", redirect_uri="https://localhost:105/hello/", scope=gh.SCOPES))
    assert url.startswith(gh.AUTH_URL) and "access_type=offline" in url and "prompt=consent" in url


# ---------------- Fitbit Web API (legacy) ----------------

def fitbit_routes():
    return [
        ("/activities/steps/date/", lambda p: (200, {
            "activities-steps": [{"dateTime": "2024-11-05", "value": "3"}],
            "activities-steps-intraday": {"dataset": [{"time": "00:00:00", "value": 1},
                                                      {"time": "00:01:00", "value": 2}]}})),
        ("/activities/heart/date/", lambda p: (200, {
            "activities-heart": [{"dateTime": "2024-11-05"}],
            "activities-heart-intraday": {"dataset": [{"time": "00:00:00", "value": 61}]}})),
        ("/sleep/date/", lambda p: (200, {"sleep": [FITBIT_SLEEP]})),
    ]


def test_fitbit_steps_and_hr_parse():
    b = FitbitWebBackend()
    s = FakeSession(fitbit_routes())
    steps = b.fetch_steps(s, "ABC", "2024-11-05", "P1")
    hr = b.fetch_heart_rate(s, "ABC", "2024-11-05", "P1")
    assert steps.columns.tolist() == ["pid", "date", "time", "activity_steps"]
    assert steps.activity_steps.tolist() == [1, 2]
    assert hr.heart_rate.tolist() == [61]


def test_fitbit_error_messages_name_the_data_type():
    s = FakeSession([("/activities/steps/", lambda p: (500, {"e": 1}))])
    with pytest.raises(ApiError, match="step data"):
        FitbitWebBackend().fetch_steps(s, "ABC", "2024-11-05", "P1")
    s = FakeSession([("/activities/heart/", lambda p: (500, {"e": 1}))])
    with pytest.raises(ApiError, match="heart rate data"):
        FitbitWebBackend().fetch_heart_rate(s, "ABC", "2024-11-05", "P1")


def test_fitbit_turned_off_message():
    s = FakeSession([("/sleep/", lambda p: (410, {"errors": "gone"}))])
    with pytest.raises(ApiError, match="turned off"):
        FitbitWebBackend().fetch_sleep(s, "ABC", ["2024-11-05"], True)


def test_retry_on_rate_limit():
    state = {"n": 0}

    def handler(p):
        state["n"] += 1
        return (429, {}) if state["n"] < 3 else (200, {"legacyUserId": "A"})
    assert GoogleHealthBackend().account_ids(FakeSession([("/identity", handler)]), {}) == {"A"}
    assert state["n"] == 3


# ---------------- DataCollector (bug fixes) ----------------

@pytest.fixture
def collector_parts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(util, "root_folder", str(tmp_path))  # raw_sleep_data goes to tmp
    from fitbit_data_pipeline.Classes.DataCollector import DataCollector
    from fitbit_data_pipeline.Classes.Participant import Participant, Device
    from fitbit_data_pipeline.Classes.PManager import ParticipantManager
    pm = ParticipantManager(token_dir=str(tmp_path / "tokens"))
    p = Participant("P1", 7, ("2024-11-05", "2024-11-06"), ["2024-11-05", "2024-11-06"])
    d = Device("ABC", "Inspire 3")
    pm.add_participant(p)
    pm.add_device(d)
    pm.assign_device_to_participant("P1", "ABC")
    p.assigned_fitbit = "ABC"
    p.token = {"access_token": "SECRET-ACCESS", "refresh_token": "SECRET-REFRESH", "token_type": "Bearer",
               "expires_at": 4102444800}
    p.is_authorized = True
    return DataCollector, pm, p


def _patch_session(monkeypatch, routes):
    import fitbit_data_pipeline.Classes.DataCollector as dc
    monkeypatch.setattr(dc, "OAuth2Session", lambda *a, **k: FakeSession(routes))


def test_heart_rate_collected_without_activity_scope(collector_parts, monkeypatch):
    DataCollector, pm, p = collector_parts
    _patch_session(monkeypatch, fitbit_routes())
    dc = DataCollector("cid", "secret", "https://localhost:105/hello/",
                       backend=FitbitWebBackend(scopes=["sleep", "heartrate"]))
    steps, hr = dc.collect_intraday_data(pm.get_participant_session("P1"), pm)
    assert steps is None
    assert hr is not None and len(hr) == 2  # one minute on each of two days


def test_unauthorised_participant_passes_manager_to_oauth(collector_parts, monkeypatch):
    DataCollector, pm, p = collector_parts
    _patch_session(monkeypatch, fitbit_routes())
    dc = DataCollector("cid", "secret", "https://localhost:105/hello/", backend=FitbitWebBackend())
    p.is_authorized = False
    seen = {}

    def fake_oauth(participant, participant_manager):
        seen["pm"] = participant_manager
        participant.is_authorized = True
    monkeypatch.setattr(dc, "get_fitbit_oauth", fake_oauth)
    dc.collect_sleep_data(pm.get_participant_session("P1"), pm)
    assert seen["pm"] is pm
    p.is_authorized = False
    dc.collect_intraday_data(pm.get_participant_session("P1"), pm)
    assert seen["pm"] is pm


def test_output_files_same_names_for_both_backends(collector_parts, monkeypatch, tmp_path):
    DataCollector, pm, p = collector_parts
    google_routes = [
        ("/sleep/dataPoints", lambda q: (200, {"dataPoints": [GOOGLE_SLEEP]})),
        ("/steps/dataPoints", lambda q: (200, {"dataPoints": [
            {"steps": {"interval": g_interval("2024-11-05T08:00:00Z", "2024-11-05T08:01:00Z"), "count": "40"}}]})),
        ("/heart-rate/dataPoints", lambda q: (200, {"dataPoints": [
            {"heartRate": {"sampleTime": {"physicalTime": "2024-11-05T08:00:00Z", "utcOffset": "0s"},
                           "beatsPerMinute": "70"}}]})),
    ]
    outputs = {}
    for name, backend, routes in [("fitbit", FitbitWebBackend(), fitbit_routes()),
                                  ("google", GoogleHealthBackend(), google_routes)]:
        _patch_session(monkeypatch, routes)
        out = tmp_path / name
        DataCollector("cid", "secret", "https://localhost:105/hello/", backend=backend).collect_fitbit_data(
            pm, output_path=str(out))
        outputs[name] = {f: pd.read_csv(out / f).columns.tolist() for f in sorted(os.listdir(out))}
    assert sorted(outputs["fitbit"]) == ["all_fitbit_ss.csv", "all_heart_rate.csv", "all_sleep_data.csv",
                                         "all_step_counts.csv"]
    assert outputs["fitbit"] == outputs["google"]


def test_refresh_does_not_print_or_log_tokens(collector_parts, monkeypatch, capsys, tmp_path):
    DataCollector, pm, p = collector_parts
    import fitbit_data_pipeline.Classes.DataCollector as dcmod

    class RefreshSession:
        def __init__(self, *a, **k):
            pass

        def refresh_token(self, url, **kw):
            return {"access_token": "NEW-SECRET-ACCESS", "token_type": "Bearer", "expires_at": 4102444800}
    monkeypatch.setattr(dcmod, "OAuth2Session", RefreshSession)
    dc = DataCollector("cid", "secret", "https://localhost:105/hello/", backend=GoogleHealthBackend())
    dc.token = p.token
    dc.refresh_access_token(p, pm)
    printed = capsys.readouterr().out
    assert "SECRET" not in printed
    for handler in util.get_logger().handlers:
        handler.flush()
        assert "SECRET" not in open(handler.baseFilename).read()
    assert p.token["refresh_token"] == "SECRET-REFRESH"  # kept when the server does not resend it
    assert p.token["access_token"] == "NEW-SECRET-ACCESS"


# ---------------- Shared devices: one token per account ----------------

def _second_participant(pm, pid="P2", account="ABC"):
    from fitbit_data_pipeline.Classes.Participant import Participant
    p2 = Participant(pid, 9, ("2024-11-10", "2024-11-11"), ["2024-11-10", "2024-11-11"])
    p2.assigned_fitbit = account
    pm.add_participant(p2)
    return p2


def _no_browser(monkeypatch):
    import fitbit_data_pipeline.Classes.DataCollector as dcmod

    def fail(*a, **k):
        raise AssertionError("browser sign-in should not be needed")
    monkeypatch.setattr(dcmod.webbrowser, "open", fail)
    monkeypatch.setattr("builtins.input", fail)


def test_token_file_is_keyed_by_account(collector_parts):
    DataCollector, pm, p = collector_parts
    pm.save_token(p)
    assert pm.locate_token("ABC").exists()
    assert not pm.locate_token("P1").exists()
    p2 = _second_participant(pm)
    assert pm.load_token(p2) and p2.token == p.token
    assert pm.load_token(_second_participant(pm, "P3", "XYZ")) is None  # another device's account


def test_second_participant_on_device_reuses_token(collector_parts, monkeypatch):
    DataCollector, pm, p = collector_parts
    pm.save_token(p)
    _no_browser(monkeypatch)
    p2 = _second_participant(pm)
    DataCollector("cid", "secret", "https://localhost:105/hello/",
                  backend=GoogleHealthBackend()).get_fitbit_oauth(p2, pm)
    assert p2.is_authorized


def test_expired_shared_token_is_refreshed_not_signed_in_again(collector_parts, monkeypatch):
    DataCollector, pm, p = collector_parts
    p.token = dict(p.token, expires_at=1)
    pm.save_token(p)
    _no_browser(monkeypatch)
    import fitbit_data_pipeline.Classes.DataCollector as dcmod

    class RefreshSession:
        def __init__(self, *a, **k):
            pass

        def refresh_token(self, url, **kw):
            return {"access_token": "NEW", "token_type": "Bearer", "expires_at": 4102444800}
    monkeypatch.setattr(dcmod, "OAuth2Session", RefreshSession)
    p2 = _second_participant(pm)
    DataCollector("cid", "secret", "https://localhost:105/hello/",
                  backend=GoogleHealthBackend()).get_fitbit_oauth(p2, pm)
    assert p2.is_authorized
    saved = json.load(open(pm.locate_token("ABC")))
    assert saved["access_token"] == "NEW" and saved["refresh_token"] == "SECRET-REFRESH"


def test_collection_uses_token_refreshed_by_another_participant(collector_parts):
    DataCollector, pm, p = collector_parts
    pm.save_token(p)
    p2 = _second_participant(pm)
    p2.token = dict(p.token, access_token="NEW", refresh_token="ROTATED")
    pm.save_token(p2)  # e.g. Fitbit rotates refresh tokens on every refresh
    dc = DataCollector("cid", "secret", "https://localhost:105/hello/", backend=FitbitWebBackend())
    dc.ensure_token_valid(p, pm)
    assert p.token["refresh_token"] == "ROTATED"


def test_steps_and_hr_kept_when_no_sleep(collector_parts, monkeypatch, tmp_path):
    DataCollector, pm, p = collector_parts
    routes = [r for r in fitbit_routes() if r[0] != "/sleep/date/"] + [("/sleep/date/", lambda q: (200, {"sleep": []}))]
    _patch_session(monkeypatch, routes)
    out = tmp_path / "out"
    DataCollector("cid", "secret", "https://localhost:105/hello/", backend=FitbitWebBackend()).collect_fitbit_data(
        pm, output_path=str(out))
    assert sorted(os.listdir(out)) == ["all_heart_rate.csv", "all_step_counts.csv"]
    assert set(pd.read_csv(out / "all_step_counts.csv").pid) == {"P1"}


def test_skip_list(tmp_path):
    from fitbit_data_pipeline.runner import load_skip_list
    assert load_skip_list(str(tmp_path / "missing.txt")) == set()
    f = tmp_path / "participants_skip.txt"
    f.write_text("P03   # no data on the account\n\n# downloaded 2026-12-04\nP05\n  P12  \n")
    assert load_skip_list(str(f)) == {"P03", "P05", "P12"}


def test_merge_keeps_other_participants_and_replaces_rerun(collector_parts, monkeypatch, tmp_path):
    DataCollector, pm, p = collector_parts
    out = tmp_path / "out"
    out.mkdir()
    pd.DataFrame({"pid": ["P0", "P1"], "date": ["2024-01-01", "2024-01-01"], "time": ["00:00:00"] * 2,
                  "activity_steps": [5, 999]}).to_csv(out / "all_step_counts.csv", index=False)
    pd.DataFrame({"pid": ["P0"], "date": ["2024-01-01"], "time": ["00:00:00"], "heart_rate": [60]}).to_csv(
        out / "all_heart_rate.csv", index=False)
    _patch_session(monkeypatch, fitbit_routes())
    DataCollector("cid", "secret", "https://localhost:105/hello/", backend=FitbitWebBackend()).collect_fitbit_data(
        pm, output_path=str(out))
    steps = pd.read_csv(out / "all_step_counts.csv", dtype={"pid": str})
    assert steps[steps.pid == "P0"].activity_steps.tolist() == [5]       # earlier participant kept
    assert 999 not in steps[steps.pid == "P1"].activity_steps.tolist()   # re-run participant replaced
    assert len(steps[steps.pid == "P1"]) == 4                             # 2 minutes x 2 days
    assert set(pd.read_csv(out / "all_heart_rate.csv", dtype={"pid": str}).pid) == {"P0", "P1"}
    assert (out / "all_sleep_data.csv").exists()


def test_failed_participant_leaves_earlier_output_alone(collector_parts, monkeypatch, tmp_path):
    DataCollector, pm, p = collector_parts
    out = tmp_path / "out"
    out.mkdir()
    pd.DataFrame({"pid": ["P1"], "date": ["2024-01-01"], "time": ["00:00:00"], "activity_steps": [7]}).to_csv(
        out / "all_step_counts.csv", index=False)
    routes = fitbit_routes()
    routes[0] = ("/activities/steps/date/", lambda q: (403, {}))
    _patch_session(monkeypatch, routes)
    DataCollector("cid", "secret", "https://localhost:105/hello/", backend=FitbitWebBackend()).collect_fitbit_data(
        pm, output_path=str(out))
    assert pd.read_csv(out / "all_step_counts.csv").activity_steps.tolist() == [7]
    assert not (out / "all_sleep_data.csv").exists()  # no partial data from the failed participant


def test_downloaded_pids_and_refresh_args(tmp_path):
    from fitbit_data_pipeline.runner import downloaded_pids, parse_args
    assert downloaded_pids(str(tmp_path)) == set()
    pd.DataFrame({"pid": ["P05", "P05", "P12"], "activity_steps": [1, 2, 3]}).to_csv(
        tmp_path / "all_step_counts.csv", index=False)
    assert downloaded_pids(str(tmp_path)) == {"P05", "P12"}
    a = parse_args(["--refresh", "P28", "P30"])
    assert a.refresh == ["P28", "P30"] and not a.refresh_all
    assert parse_args([]).refresh == [] and parse_args(["--refresh-all"]).refresh_all


def test_google_day_without_step_points_gives_no_rows():
    assert gh.steps_to_minutes([], "2024-11-05", "P1").empty
    assert gh.steps_to_minutes([], "2024-11-05", "P1").columns.tolist() == ["pid", "date", "time", "activity_steps"]


def test_write_rar_after_download(tmp_path):
    from fitbit_data_pipeline.runner import parse_args, write_rar
    assert write_rar(str(tmp_path), ["original"]) == []  # nothing downloaded yet
    rng = np.random.default_rng(0)
    days = pd.date_range("2024-11-05", periods=5).strftime("%Y-%m-%d")
    times = pd.date_range("2024-01-01", periods=1440, freq="min").strftime("%H:%M:%S")
    steps = pd.DataFrame([(pid, d, t, int(rng.integers(0, 40)) if 7 <= int(t[:2]) < 22 else 0)
                          for pid in ["P1", "P2"] for d in days for t in times],
                         columns=["pid", "date", "time", "activity_steps"])
    steps.to_csv(tmp_path / "all_step_counts.csv", index=False)
    written = write_rar(str(tmp_path), ["original", "noon_centre"])
    assert [os.path.basename(w) for w in written] == ["rar_original.csv", "rar_noon_centre.csv"]
    out = pd.read_csv(tmp_path / "rar_original.csv", dtype={"pid": str})
    assert set(out.pid) == {"P1", "P2"} and {"IS", "IV", "RA", "M10", "L5"} <= set(out.columns)
    assert parse_args([]).rar_preset == ["original"] and not parse_args([]).no_rar
    assert parse_args(["--rar-preset", "original", "noon_centre"]).rar_preset == ["original", "noon_centre"]


def test_locked_output_file_does_not_stop_the_run(collector_parts, monkeypatch, tmp_path, capsys):
    DataCollector, pm, p = collector_parts
    _patch_session(monkeypatch, fitbit_routes())
    dc = DataCollector("cid", "secret", "https://localhost:105/hello/", backend=FitbitWebBackend())
    real = DataCollector._write_output

    def locked(path, *a):
        if path.endswith("all_step_counts.csv"):
            raise PermissionError(13, "Permission denied")
        return real(path, *a)
    monkeypatch.setattr(DataCollector, "_write_output", staticmethod(locked))
    out = tmp_path / "out"
    dc.collect_fitbit_data(pm, output_path=str(out))
    assert "--refresh P1" in capsys.readouterr().out
    assert sorted(os.listdir(out)) == ["all_fitbit_ss.csv", "all_heart_rate.csv", "all_sleep_data.csv"]
