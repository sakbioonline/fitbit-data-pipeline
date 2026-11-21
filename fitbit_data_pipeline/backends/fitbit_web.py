"""Legacy backend: Fitbit Web API (api.fitbit.com).

This is the data source used by v1.0.3 of this pipeline and by the published study. Google turned
the Fitbit Web API off on 2 November 2026 (requests return HTTP 410 Gone), so this backend is kept
to document how existing data sets were extracted; new collections should use the Google Health
API backend.
"""
from __future__ import annotations

import pandas as pd

from .base import Backend, ApiError, STEP_COLUMNS, HR_COLUMNS

API_BASE_URL = "https://api.fitbit.com"
SLEEP_ENDPOINT_RANGE = "/1.2/user/{fitbit_device_id}/sleep/date/{start_date}/{end_date}.json"
SLEEP_ENDPOINT_EACH = "/1.2/user/{fitbit_device_id}/sleep/date/{sleep_date}.json"
STEPS_ENDPOINT_EACH = "/1.2/user/{fitbit_device_id}/activities/steps/date/{sleep_date}/1d/1min.json"
HR_ENDPOINT_EACH = "/1.2/user/{fitbit_device_id}/activities/heart/date/{sleep_date}/1d/1min.json"
TOKEN_URL = "https://api.fitbit.com/oauth2/token"
AUTH_URL = "https://www.fitbit.com/oauth2/authorize"
LOGOUT_URL = "https://www.fitbit.com/logout"
SCOPES = ["activity", "sleep", "heartrate", "profile"]

TURNED_OFF_MESSAGE = ("The Fitbit Web API was turned off on 2 November 2026 (HTTP 410 Gone). "
                      "Use the Google Health API backend (backend = google).")


class FitbitWebBackend(Backend):
    name = "fitbit"
    auth_url = AUTH_URL
    token_url = TOKEN_URL
    logout_url = LOGOUT_URL

    def __init__(self, scopes=None, base_url=API_BASE_URL):
        self.scopes = list(scopes) if scopes is not None else list(SCOPES)
        self.base_url = base_url
        self.has_sleep = "sleep" in self.scopes
        self.has_steps = "activity" in self.scopes
        self.has_heart_rate = "heartrate" in self.scopes

    def _get(self, oauth_session, url, what, pid, **kw):
        try:
            return super()._get(oauth_session, url, what, pid, **kw)
        except ApiError as ex:
            if "410 -" in str(ex):
                raise ApiError(TURNED_OFF_MESSAGE) from ex
            raise

    def account_ids(self, oauth_session, token):
        return {token.get("user_id")}

    def fetch_sleep(self, oauth_session, user_id, days, consecutive):
        pid = user_id
        if consecutive:
            url = self.base_url + SLEEP_ENDPOINT_RANGE.format(fitbit_device_id=user_id, start_date=days[0],
                                                              end_date=days[-1])
            records = self._get(oauth_session, url, "sleep data", pid)["sleep"]
            return records, records
        records = []
        for day in days:
            url = self.base_url + SLEEP_ENDPOINT_EACH.format(fitbit_device_id=user_id, sleep_date=day)
            nights = self._get(oauth_session, url, f"sleep data for {day}", pid)["sleep"]
            # v1.0.3 behaviour, kept for reproducibility: first record returned for each date.
            if nights:
                records.append(nights[0])
        return records, records

    def fetch_steps(self, oauth_session, user_id, day, pid):
        url = self.base_url + STEPS_ENDPOINT_EACH.format(fitbit_device_id=user_id, sleep_date=day)
        data = self._get(oauth_session, url, f"step data for {day}", pid)
        date = data["activities-steps"][0]["dateTime"]
        rows = [(entry["time"], entry["value"]) for entry in data["activities-steps-intraday"]["dataset"]]
        df = pd.DataFrame(rows, columns=["time", "activity_steps"])
        df["date"] = date
        df["pid"] = pid
        return df[STEP_COLUMNS]

    def fetch_heart_rate(self, oauth_session, user_id, day, pid):
        url = self.base_url + HR_ENDPOINT_EACH.format(fitbit_device_id=user_id, sleep_date=day)
        data = self._get(oauth_session, url, f"heart rate data for {day}", pid)
        date = data["activities-heart"][0]["dateTime"]
        rows = [(entry["time"], entry["value"]) for entry in data["activities-heart-intraday"]["dataset"]]
        df = pd.DataFrame(rows, columns=["time", "heart_rate"])
        df["date"] = date
        df["pid"] = pid
        return df[HR_COLUMNS]
