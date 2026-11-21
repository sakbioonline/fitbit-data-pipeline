"""Common interface for the data sources the pipeline can read from.

Every backend returns data in the same shape, so the rest of the pipeline (and the output CSVs)
does not depend on which API was used:

* sleep: a list of sleep records in the Fitbit Web API v1.2 sleep-log shape (``dateOfSleep``,
  ``startTime``, ``endTime``, ``levels`` with ``data``/``shortData``/``summary``, ``minutesAsleep``,
  ``minutesAwake``, ``timeInBed``, ``efficiency``, ``type``, ``isMainSleep``), in local time.
  These are turned into ``all_sleep_data.csv`` and ``all_fitbit_ss.csv`` by
  ``Utility.process_sleep_response``.
* steps: a DataFrame with columns pid, date (YYYY-MM-DD), time (HH:MM:SS), activity_steps,
  one row per minute of the day.
* heart rate: a DataFrame with columns pid, date, time, heart_rate, one row per minute with data.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod

import pandas as pd

import fitbit_data_pipeline.Utility as util

log = util.get_logger()

STEP_COLUMNS = ["pid", "date", "time", "activity_steps"]
HR_COLUMNS = ["pid", "date", "time", "heart_rate"]


class ApiError(Exception):
    """An API request failed."""


class Backend(ABC):
    #: short name used in configuration ("google" or "fitbit")
    name: str
    auth_url: str
    token_url: str
    logout_url: str
    #: scopes requested at authorisation
    scopes: list
    #: data streams the scopes allow
    has_sleep: bool = True
    has_steps: bool = True
    has_heart_rate: bool = True

    def authorization_url(self, oauth_session):
        """Return (url, state) for the consent page."""
        return oauth_session.authorization_url(self.auth_url)

    def refresh_kwargs(self, client_id, client_secret):
        return {"client_id": client_id, "client_secret": client_secret}

    @abstractmethod
    def account_ids(self, oauth_session, token: dict) -> set:
        """Identifiers of the authorised account, compared with the participant's fitbit_id."""

    @abstractmethod
    def fetch_sleep(self, oauth_session, user_id: str, days: list, consecutive: bool):
        """Return (raw_response_data, sleep_records) for the collection days."""

    @abstractmethod
    def fetch_steps(self, oauth_session, user_id: str, day: str, pid) -> pd.DataFrame:
        """Minute-level step counts for one local calendar day."""

    @abstractmethod
    def fetch_heart_rate(self, oauth_session, user_id: str, day: str, pid) -> pd.DataFrame:
        """Minute-level heart rate for one local calendar day."""

    # ---- shared request helper ----
    def _get(self, oauth_session, url, what, pid, params=None, method="GET", json=None, retries=4):
        """Request with retry on rate limiting / temporary errors. Never logs tokens."""
        delay = 2.0
        for attempt in range(retries + 1):
            response = oauth_session.request(method, url, params=params, json=json)
            if response.status_code in (429, 500, 503, 504) and attempt < retries:
                log.warning(f"{what} for participant {pid}: HTTP {response.status_code}, retrying in {delay:.0f} s")
                time.sleep(delay)
                delay *= 2
                continue
            if response.status_code == 403:
                raise ApiError(f"Insufficient permissions (scope) for {what}, participant {pid}: {response.text}")
            if response.status_code != 200:
                raise ApiError(f"Error fetching {what} for participant {pid}: "
                               f"{response.status_code} - {response.text}")
            return response.json()
        raise ApiError(f"Error fetching {what} for participant {pid}: retries exhausted")
