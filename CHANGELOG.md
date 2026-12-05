# Changelog

## 2.0.0

### Added
- **Google Health API v4 backend** (default). Google replaced the Fitbit Web API with this API, and the Fitbit Web API was turned off on 2 November 2026. The backend writes the same output files and columns as before.
- **Backend interface** (`fitbit_data_pipeline/backends`). Select the backend with `backend = google | fitbit` in `.env` or `BACKEND` in `config.py`.
- **`rar` module and `fitbit-rar` command.** Non-parametric rest–activity rhythm measures (IS, IV, M10, L5, RA, M10/L5 midpoints) from minute-level step counts, with selectable processing:
  - day boundary;
  - tied-window handling;
  - minimum daily steps;
  - minimum M10;
  - edge-day exclusion;
  - IS method.

  The defaults reproduce the processing of the original analysis in the accompanying *Sleep Advances* paper. `rar.PRESETS` names the variants in that paper's sensitivity analysis.
- **Unit tests** (`tests/`), using synthetic data and mocked API responses.
- **Incremental runs.** Output CSVs are merged with what is already in `processed_data/` instead of being overwritten: participants downloaded in a run replace their own rows and everyone else's are kept. Participants already in the output are skipped before sign-in; `--refresh PID ...` and `--refresh-all` download them again. A participant whose download fails writes nothing, so no partial data is left.
- **RAR after each run.** `python main.py` writes `processed_data/rar_<preset>.csv` from all downloaded step data after every run (`--rar-preset`, default `original`; `--no-rar` to skip).
- **Skip list.** Participant IDs listed in `participants_skip.txt` (optional, one per line, `#` comments) are always left out.
- **Automatic retries.** Requests that hit a rate limit or a temporary server error (HTTP 429/500/503/504) are retried with exponential back-off.

### Changed
- **One sign-in per account.** OAuth tokens are saved per account (`tokens/<fitbit_id>_token.json`) instead of per participant, so participants who share a device are signed in to once. A saved token whose access token has expired is refreshed instead of starting a new browser sign-in, and the saved token is re-read before each request in case another participant on the same account refreshed it. Token files saved by v1.x (`<pid>_token.json`) are not read; each account signs in once again.
- **Legacy Fitbit Web API backend.** It is kept for reproducibility of data sets extracted with v1.x, and now explains the HTTP 410 error it receives.
- **Output location.** Output CSVs are written to `processed_data/` in the working directory, the same place as `raw_sleep_data/`, `tokens/` and `logs/`. Previously the folder was resolved relative to the installed package.
- **Days without step data (Google Health backend).** A day with no step data points (device not worn or not synced) gives no rows in `all_step_counts.csv`, rather than 1440 zeros, so it is not mistaken for a day with no activity. The legacy Fitbit Web API backend returns whatever the Fitbit API returned, which was zeros.
- **Raw sleep JSON** contains the raw API response of whichever backend was used.

### Fixed
- An output file open in another program (e.g. Excel) stopped the whole run. Now a message names the file and the participants to refresh, and the other files are still written.
- Steps and heart rate were not collected for a participant with no sleep records in the study period. They are now collected and written; only the sleep files leave that participant out.
- `collect_intraday_data` and `collect_sleep_data` called `get_fitbit_oauth` without the participant manager, so they failed for participants who were not yet authorised.
- Heart rate was collected only when the `activity` scope was also configured.
- Expired access tokens were never refreshed during collection, because the collector checked its own empty token instead of the participant's. When Google does not return a new refresh token, the existing one is kept.
- The sleep-stage file was written as `" all_fitbit_ss.csv"` (leading space). It is now `all_fitbit_ss.csv`.
- Step and heart-rate request errors were reported as "sleep data" errors.
- Access tokens were printed and logged on refresh, and authorisation codes were printed and logged by the redirect receiver. Neither is printed or logged any more.
- An `auth_code.txt` left over from the previous participant could be reused for the next one. It is now removed before and after each authorisation.
- The authorisation code in the redirect is now URL-encoded.

### Housekeeping
- Removed the committed `.idea/` and `__pycache__/` and added `.gitignore`. It also covers credentials, tokens, participant files and outputs.
- README rewritten: backends, Google Health set-up, output files, and RAR usage with a mapping to the paper.
- Updated `citation.cff` (added `cff-version`, version 2.0.0) and the `pyproject.toml` metadata (version, description, repository URL).
