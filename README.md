# Fitbit Data Pipeline

An open research pipeline for studies that use Fitbit devices. It:

- authorises each device's account (OAuth 2.0) and checks it matches the device assigned in the participant file. Participants who share a device share its account, so each account is signed in to once;
- collects sleep logs (summary and 30-second stages), minute-level step counts and minute-level heart rate for the study days;
- writes the data to analysis-ready CSV files with the same columns whichever data source is used;
- computes non-parametric rest–activity rhythm (RAR) measures from the step counts, with each processing choice selectable and documented.

The code is MIT-licensed so that the processing behind published results can be inspected and reused.

## Data sources (backends)

| Backend | Setting | Status |
|---|---|---|
| Google Health API v4 | `backend = google` (default) | Current Google API for Fitbit data ([docs](https://developers.google.com/health)) |
| Fitbit Web API | `backend = fitbit` | **Legacy.** Google ended support on 30 September 2026 and turned the API off on 2 November 2026 (requests return HTTP 410). Kept because v1.0.3 used it, so the extraction of existing data sets stays documented. |

Both backends produce the same output files and columns (see [Output files](#output-files)). Differences in the Google Health API that affect the output:

- **No sleep efficiency value.** Google Health sleep records have no efficiency field, so `SleepEfficiency` is empty. The pipeline's own `SE` column is still computed.
- **Steps.** Minutes with no data point are written as 0 steps, as in the Fitbit intraday series. A data point that spans several minutes is spread evenly over those minutes.
- **Heart rate** is stored at up to 1-second resolution. It is averaged to 1-minute values, rounded to whole bpm.
- **Times are local:** the UTC time plus the UTC offset stored with each data point.
- **Sleep records** are assigned to the date on which they end, as in the Fitbit API.

The Google Health backend is built from Google's published documentation and tested against documented example responses. Run a small pilot with a test account before a full study.

### Google Health API set-up

1. Create a Google Cloud project, enable the **Google Health API**, and create an OAuth 2.0 client ID ("Web application"). Add the pipeline's redirect URI (`REDIRECT_URI` in `config.py`, default `https://localhost:105/hello/`) as an authorised redirect URI.
2. Put the client ID and secret in `.env` (see below).
3. Note Google's restrictions:
   - All Google Health scopes are *restricted*.
   - An unverified app can authorise at most 100 users. More than that needs Google's verification and security review.
   - While the OAuth consent screen is in *Testing* mode, refresh tokens expire after 7 days, so each account would need to be signed in to again.
   - Rate limit: 300 requests per minute per user.
4. Scopes requested (`GOOGLE_SCOPES` in `config.py`): `googlehealth.sleep.readonly`, `googlehealth.activity_and_fitness.readonly` (steps), `googlehealth.health_metrics_and_measurements.readonly` (heart rate) and `googlehealth.profile.readonly`. Remove a scope to skip that data type.

The participant file's `fitbit_id` is matched against both identifiers Google returns for the account: `legacyUserId` (the Fitbit user ID used before the migration) and `healthUserId`. Existing participant files therefore keep working.

### Shared devices

Studies often pass one device between participants, each wearing it for their own dates. The data then sits in the device's account, and the participant file lists each participant with the same `fitbit_id`. The pipeline signs in to that account once, at the first participant who uses it, and reuses the token (refreshing it when needed) for the others. Each participant's data is downloaded only for their own collection dates. If two participants' dates on the same device overlap, the overlapping days appear for both.

## Project structure

- `fitbit_data_pipeline/`
  - `Classes/` – participants, devices, sessions, and the data collector
  - `backends/` – `google_health.py` (default) and `fitbit_web.py` (legacy), behind one interface
  - `rar.py` – rest–activity rhythm measures
  - `runner.py`, `cli.py`, `Utility.py`, `auth/app_server.py` (local OAuth redirect receiver)
- `config.py` – backend, scopes and redirect URI
- `tests/` – unit tests (synthetic data and mocked API responses only)
- Created when the pipeline runs (in the working directory):
  - `processed_data/` – output CSVs
  - `raw_sleep_data/` – raw sleep responses (JSON)
  - `tokens/` – OAuth tokens, one file per account (`<fitbit_id>_token.json`)
  - `logs/`

`tokens/`, `.env`, participant files and all outputs contain personal data or credentials. They are listed in `.gitignore`; do not commit or share them.

## Requirements

- Python 3.10–3.12
- Packages in `pyproject.toml` / `requirements.txt`
- A Google Cloud project with the Google Health API enabled (or, for the legacy backend, a Fitbit developer app with intraday access)

## Getting started

### From source

```
git clone https://github.com/sleepdetectives/fitbit-data-pipeline.git
cd fitbit-data-pipeline
python -m venv venv
venv\Scripts\activate        # Windows;  source venv/bin/activate on macOS/Linux
pip install -r requirements.txt
```

### As a package

```
pip install fitbit-data-pipeline
poetry run fitbit-auth      # start the local OAuth redirect receiver (keep it running)
poetry run fitbit-app       # authorise participants and collect data
```

### Configuration

1. Put the participant file `participants_.csv` in the working directory:

```
pid,age,fitbit_id,device_model,study_period,collection_dates
ABC02,10,Z4XX11,Inspire 3,"2024-11-05,2024-11-13",2024-11-05;2024-11-06;2024-11-07
```

2. Create `.env` in the working directory:

```
client_id = "XXXXX"
client_secret = "xxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
backend = "google"           # or "fitbit" for the legacy Fitbit Web API
```

3. Copy `sample_files/config_.py` to `config.py` in the working directory if you do not have one.

4. Optional: to leave participants out of every run without removing them from the participant file (for example withdrawn participants, or accounts with no data), list their IDs in `participants_skip.txt` in the working directory, one per line. Text after `#` is a comment.

```
P03   # no data on the account
P05
```

Sample files are in `sample_files/`.

## Output files

All files are written to `processed_data/`.

### Running again as the participant file grows

Each run adds to the files in `processed_data/` rather than overwriting them, so the participant file can simply grow:

- Participants already in `processed_data/` (those with step data) are skipped, before any sign-in.
- Participants downloaded in the run replace their own earlier rows; everyone else's rows are kept.
- A participant whose download fails is left as before, with no partial data written.

To download someone again, for example after a late sync, name them; to download everyone again, use `--refresh-all`:

```
python main.py --refresh P28 P30
python main.py --refresh-all
```

| File | Columns |
|---|---|
| `all_sleep_data.csv` | pid, date, StartTime, EndTime, TimeInBed, MinutesAwake, TotalSleepTime, stage counts and minutes (wake, rem, light, deep), SleepEfficiency, sleep_time, wake_time, SOL, WASO, TST, SE, LogType, isMainSleep |
| `all_fitbit_ss.csv` | pid, date, time, sleep_stage (30-second epochs: W, L, D, R) |
| `all_step_counts.csv` | pid, date, time, activity_steps (one row per minute) |
| `all_heart_rate.csv` | pid, date, time, heart_rate (one row per minute with data) |
| `rar_<preset>.csv` | RAR measures per participant-day (see below), recomputed after every run from all step data |

![img_1.png](images/sleep_summary_sample.png)

The light green columns come directly from the sleep record. The light blue columns are derived as follows:

- **SOL.** If the first sleep stage is wake and is followed by light, deep or REM, its length is the SOL; otherwise SOL is 0.

  ![img_2.png](images/sol_sample.png)

- **WASO** = MinutesAwake − SOL. Minutes awake reported by the device are taken to exclude wake before the first sleep episode.
- **sleep_time** – start of the first non-wake stage. This can differ from `StartTime` when there is SOL (figure above).
- **wake_time** – start of the final wake stage if the record ends in wake, otherwise `EndTime`.

  ![img_1.png](images/wake_time.png)

- **TST** = time_diff(sleep_time, wake_time) − WASO
- **SE** = TST / TimeInBed × 100

Note: Fitbit advised that the device's own efficiency value is only valid for "classic" sleep logs.

## Rest–activity rhythm measures (`rar`)

`fitbit_data_pipeline.rar` computes non-parametric RAR measures from minute-level step counts:

- **IS** – interdaily stability, one value per participant
- **IV** – intradaily variability, per day
- **M10** – mean steps/min in the most active 10-hour window
- **L5** – mean steps/min in the least active 5-hour window
- **RA** – relative amplitude, (M10 − L5)/(M10 + L5)
- **M10_midpoint** and **L5_midpoint** – clock times at the centre of those windows

Each output row also has the day's total `steps` and flags `M10_tied` and `L5_tied`, which mark days where more than one window shares the extreme value.

After each run, `python main.py` recomputes the measures from the whole `all_step_counts.csv` and writes `processed_data/rar_original.csv`. Choose other presets with `--rar-preset` (several are allowed), or skip the step with `--no-rar`:

```
python main.py --rar-preset original noon_centre
```

The measures can also be computed separately:

```python
import pandas as pd
from fitbit_data_pipeline import rar

steps = pd.read_csv("processed_data/all_step_counts.csv")
daily = rar.compute_rar(steps)                                   # default: original processing
noon = rar.compute_rar(steps, preset="noon_centre")              # noon-to-noon, tie-centred, >= 1000 steps
custom = rar.compute_rar(steps, day_boundary="noon", ties="centre", min_daily_steps=1000, min_m10=5)
```

or from the command line:

```
fitbit-rar processed_data/all_step_counts.csv rar.csv --preset noon_centre
```

### Processing options

| Option | Values | Meaning |
|---|---|---|
| `day_boundary` | `"midnight"` (default), `"noon"` | `"midnight"` uses calendar days. `"noon"` runs from 12:00 on day D to 12:00 on D+1 and is labelled D, so each night falls in one window. |
| `ties` | `"earliest"` (default), `"centre"` | When several M10/L5 windows share the extreme value, `"earliest"` takes the first and `"centre"` takes the centre of the longest run of tied windows. Ties are common for L5 because children take no steps for most of the night. |
| `min_daily_steps` | e.g. `1000` (default: none) | Exclude days with fewer steps. |
| `min_m10` | e.g. `5` steps/min (default: none) | Exclude low-wear days from the day-level output. Does not change IS. |
| `exclude_edge_days` | `True` (default) | Drop the first and last calendar day of each record. |
| `is_method` | `"minute"` (default), `"hourly"` | IS from all minute samples in the analysed range, or from hourly means of the days that pass `min_daily_steps`. |

Only complete days (1,440 minutes in the window) are analysed. Days with no movement give IV and RA as missing.

### How the defaults map to the published analysis

The default settings reproduce the RAR processing used in the accompanying feasibility study of home sleep monitoring in children (Saka et al., *Sleep Advances*):

- midnight-to-midnight days;
- earliest tied window;
- first and last recording day dropped;
- complete days only;
- no step or M10 criterion;
- minute-level IS.

`rar.PRESETS` names the variants in that paper's sensitivity analysis (Supplementary Table S4):

| Preset | Settings |
|---|---|
| `original` | defaults (primary analysis) |
| `original_m10_5` | defaults, excluding days with M10 < 5 steps/min |
| `noon_centre` | noon-to-noon days, tie-centred midpoints, ≥ 1,000 steps/day, hourly IS |
| `noon_centre_m10_5` | as `noon_centre`, also excluding days with M10 < 5 steps/min |

The paper found that the L5 midpoint depended on the day boundary, the handling of tied windows and the wear criteria. Report which settings you used.

## Tests

```
pip install pytest
python -m pytest
```

The tests use synthetic data and mocked API responses only.

## License

MIT License (see `LICENSE`).

## Contributing

Pull requests are welcome. Please open an issue first to discuss your idea.

## Contact

For questions or support: abiola.saka@bristol.ac.uk
