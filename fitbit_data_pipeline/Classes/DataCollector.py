import os
import time
import webbrowser
from datetime import datetime

import pandas as pd
from requests_oauthlib import OAuth2Session

from .Participant import Participant
from .Participant import Session
from fitbit_data_pipeline.Classes.PManager import ParticipantManager
from fitbit_data_pipeline.backends import get_backend, Backend
import config as cfg
import fitbit_data_pipeline.Utility as util

log = util.get_logger()


def _default_backend() -> Backend:
    name = os.getenv("backend") or getattr(cfg, "BACKEND", "google")
    scopes = getattr(cfg, "SCOPES", None) if name.strip().lower() == "fitbit" else getattr(cfg, "GOOGLE_SCOPES", None)
    return get_backend(name, scopes=scopes)


class DataCollector:
    """Authorises participants and collects sleep, step and heart-rate data through a backend
    (Google Health API by default, or the legacy Fitbit Web API)."""

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str, token: dict = None,
                 backend: Backend = None):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.token = token
        self.backend = backend or _default_backend()
        self.SCOPES = self.backend.scopes
        self.TOKEN_URL = self.backend.token_url

    def is_token_expired(self, token: dict) -> bool:
        if 'expires_at' not in token:
            return True
        return time.time() > token['expires_at'] - 60

    def ensure_token_valid(self, participant, pm):
        # Reload the saved token: another participant on the same account may have refreshed it.
        pm.load_token(participant)
        self.token = participant.token
        if self.token and 'expires_at' in self.token and datetime.now().timestamp() > self.token['expires_at']:
            log.info(f"Access token expired for {participant.participant_id}, refreshing...")
            self.refresh_access_token(participant, pm)

    def refresh_access_token(self, participant, pm):
        old_refresh = self.token.get('refresh_token')
        oauth2_session = OAuth2Session(self.client_id, token=self.token)
        new_token = oauth2_session.refresh_token(self.TOKEN_URL,
                                                 **self.backend.refresh_kwargs(self.client_id, self.client_secret))
        # Google does not always return the refresh token again; keep the existing one.
        if old_refresh and not new_token.get('refresh_token'):
            new_token['refresh_token'] = old_refresh
        self.token = new_token
        participant.token = new_token
        pm.save_token(participant)
        # Never print or log token values.
        log.info(f"Access token refreshed for {participant.participant_id}")
        print(f"Access token refreshed for {participant.participant_id}")

    def get_fitbit_oauth(self, participant: Participant, participant_manager: ParticipantManager):
        """Authorise a participant: use a saved token if still valid, otherwise run the browser consent flow."""
        participant_manager.load_token(participant)
        account = participant_manager.token_key(participant)
        if participant.token:
            if not self.is_token_expired(participant.token):
                log.info(f"Participant {participant.participant_id}: using the saved token for account {account}.")
                print(f"Participant {participant.participant_id}: using the saved token for account {account}.")
                participant.is_authorized = True
                return  # No need to re-authorize
            if participant.token.get('refresh_token'):
                self.token = participant.token
                try:
                    self.refresh_access_token(participant, participant_manager)
                    participant.is_authorized = True
                    return
                except Exception as ex:  # e.g. refresh token expired or revoked: sign in again
                    log.warning(f"Could not refresh the token for account {account}: {type(ex).__name__}. "
                                f"Signing in again.")
                    participant.token = None

        oauth = OAuth2Session(self.client_id, redirect_uri=self.redirect_uri, scope=self.SCOPES)
        authorization_url, state = self.backend.authorization_url(oauth)
        print(f"Launching the browser to authorise user {participant.participant_id}")

        auth_path = os.path.join(os.getcwd(), "auth_code.txt")
        # Remove a code left over from a previous participant so it cannot be reused for this one.
        if os.path.exists(auth_path):
            os.remove(auth_path)

        webbrowser.open(self.backend.logout_url)
        time.sleep(5)
        print(f"Log into the account {account} (participant {participant.participant_id}). "
              f"Then press the enter key")
        input()
        webbrowser.open(authorization_url)
        timeout = 30
        start_time = time.time()
        redirect_response = None
        print("Waiting for the redirect URL file to be written")
        while time.time() - start_time < timeout:
            if os.path.exists(auth_path):
                time.sleep(2)
                with open(auth_path, "r") as file:
                    response = file.read()
                if "code=" in response and "state=" in response:
                    redirect_response = response
                    os.remove(auth_path)  # the authorisation code is single-use
                    token = oauth.fetch_token(self.TOKEN_URL, authorization_response=redirect_response,
                                              client_secret=self.client_secret)
                    participant.token = token
                    account_ids = self.backend.account_ids(oauth, token)
                    print(f"Assigned account id: {participant.assigned_fitbit}")
                    print(f"Authorised account id(s): {', '.join(sorted(str(a) for a in account_ids))}")
                    if participant.assigned_fitbit in account_ids:
                        participant.is_authorized = True
                        participant_manager.save_token(participant)
                        log.info(f"Authorization successful for participant {participant.participant_id}")
                        print(f"Authorization successful for participant {participant.participant_id}")
                    else:
                        participant_manager.participants_error.append(participant.participant_id)
                        log.warning(f"Account and participant device mismatch for user {participant.participant_id}. "
                                    f"This user will be skipped")
                        print(f"Account and participant device mismatch for user {participant.participant_id}.\n"
                              f"This user will be skipped")
                    break
            time.sleep(2)
        if not redirect_response:
            raise TimeoutError("Timeout: Did not receive auth code within expected time.")

    def _session_for(self, session: Session, pm: ParticipantManager):
        user_id = session.device.device_id
        if not session.participant.is_authorized:
            log.info(f"User {user_id} is not authorized. Initiating authorization flow...")
            print(f"User {user_id} is not authorized. Initiating authorization flow...")
            self.get_fitbit_oauth(session.participant, pm)
        self.ensure_token_valid(session.participant, pm)
        return OAuth2Session(self.client_id, token=session.participant.token)

    def collect_intraday_data(self, session: Session, pm: ParticipantManager):
        """Minute-level steps and heart rate for each collection day; each is collected if its scope is configured."""
        user_id = session.device.device_id
        pid = session.participant.participant_id
        oauth = self._session_for(session, pm)
        days = session.participant.collection_days

        step_counts = None
        heartrate = None
        if self.backend.has_steps:
            steps = [self.backend.fetch_steps(oauth, user_id, day, pid) for day in days]
            steps = [df for df in steps if df is not None and not df.empty]
            step_counts = pd.concat(steps, ignore_index=True) if steps else None
        if self.backend.has_heart_rate:
            hr = [self.backend.fetch_heart_rate(oauth, user_id, day, pid) for day in days]
            hr = [df for df in hr if df is not None and not df.empty]
            heartrate = pd.concat(hr, ignore_index=True) if hr else None
        return step_counts, heartrate

    def collect_sleep_data(self, session: Session, pm: ParticipantManager):
        user_id = session.device.device_id
        participant = session.participant
        oauth = self._session_for(session, pm)
        days = participant.collection_days
        raw, sleep_data = self.backend.fetch_sleep(oauth, user_id, days, participant.is_consecutive_days)
        if not sleep_data:
            log.info(f"no sleep data for user {user_id} between {days[0]} and {days[-1]}")
            print(f"no sleep data for user {user_id} between {days[0]} and {days[-1]}")
        util.dump_data(participant.participant_id, days[0], days[-1], raw)
        processed_sleep, sleep_stages = util.process_sleep_response(participant.participant_id, sleep_data)
        if processed_sleep is None:
            print(f"No sleep data available for user {user_id}.")
            return None, None
        try:
            sorted_sleep = processed_sleep.sort_values(by='date')
            print(sorted_sleep)
        except KeyError as e:
            print(f"KeyError: {e} - Ensure 'date' column exists in the DataFrame.")
            return None, None
        if sleep_stages is not None:
            sleep_stages = sleep_stages.sort_values(by=['pid', 'date', 'time'], ascending=[True, True, True])
        return sorted_sleep, sleep_stages

    def collect_fitbit_data(self, participant_manager: ParticipantManager, output_path: str = None,
                            merge: bool = True):
        """Collect data for all active sessions and write the output CSVs to ``output_path``
        (default: processed_data in the current working directory). With ``merge`` (the default) the output is
        combined with what is already there; otherwise it is overwritten."""
        if output_path is None:
            output_path = os.path.join(os.getcwd(), "processed_data")
        os.makedirs(output_path, exist_ok=True)
        active_sessions = participant_manager.get_active_sessions()
        frames = {"all_sleep_data.csv": [], "all_fitbit_ss.csv": [], "all_step_counts.csv": [],
                  "all_heart_rate.csv": []}
        collected = set()
        for session in active_sessions:
            participant = session.participant
            if participant.participant_id in participant_manager.participants_error:
                log.warning(f"{participant.participant_id} is skipped")
                print(f"{participant.participant_id} is skipped")
                continue
            user_id = session.device.device_id

            print(f"Collecting data for participant {participant.participant_id}")
            try:
                df_sleep, df_sleep_stages = self.collect_sleep_data(session, participant_manager)
                if df_sleep is None:
                    # Still collect steps and heart rate: they are needed for RAR measures even without sleep logs.
                    print(f"No sleep data was found for participant {participant.participant_id}; "
                          f"collecting steps and heart rate only.")
                df_steps = df_hr = None
                if self.backend.has_steps or self.backend.has_heart_rate:
                    df_steps, df_hr = self.collect_intraday_data(session, participant_manager)
            except Exception as ex:
                log.error(f"Error collecting data for participant {participant.participant_id}: {str(ex)}")
                print(f"Error collecting data for participant {participant.participant_id}: {str(ex)}")
                continue
            # Only participants whose collection finished are written, so a failure never leaves partial data.
            collected.add(participant.participant_id)
            for name, df in (("all_sleep_data.csv", df_sleep), ("all_fitbit_ss.csv", df_sleep_stages),
                             ("all_step_counts.csv", df_steps), ("all_heart_rate.csv", df_hr)):
                if df is not None and not df.empty:
                    frames[name].append(df)
        if not collected:
            print("No data to process. All participants were skipped/failed")
            return
        for name, new_frames in frames.items():
            try:
                self._write_output(os.path.join(output_path, name), new_frames, collected, merge)
            except PermissionError:
                # Usually the file is open in Excel. The other files are still written; participants missing from
                # all_step_counts.csv are downloaded again on the next run.
                msg = (f"Could not write {name}: it may be open in another program (e.g. Excel). Close it and run "
                       f"again with --refresh {' '.join(sorted(collected))}")
                log.error(msg)
                print(msg)

    @staticmethod
    def _write_output(path, new_frames, collected, merge):
        """Write one output CSV. With ``merge``, rows of participants collected in this run replace their earlier
        rows and every other participant's rows are kept, so runs over a growing participant file add up."""
        parts = []
        if merge and os.path.exists(path):
            old = pd.read_csv(path, dtype={"pid": str})
            parts.append(old[~old["pid"].isin(collected)])
        parts.extend(new_frames)
        parts = [df for df in parts if not df.empty]
        if not parts:
            if os.path.exists(path) and merge:
                # Every earlier row belonged to participants re-collected without data of this type.
                pd.read_csv(path, nrows=0).to_csv(path, index=False)
            return
        out = pd.concat(parts, ignore_index=True)
        # Group by participant; a stable sort keeps each participant's rows in the order they were collected.
        out.sort_values("pid", kind="stable", key=lambda c: c.astype(str)).to_csv(path, index=False)

    # Name that does not refer to one data source.
    collect_data = collect_fitbit_data
