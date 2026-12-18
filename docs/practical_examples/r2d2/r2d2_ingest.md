# R2D2 Observation & Background Ingestion Suite

This suite ingests observation and background files into R2D2. Observations and backgrounds are
different data types with different pipelines and tasks — pick the row that matches what you're
ingesting:

| Pipeline | When to use | Tasks run |
|----------|------------|-----------|
| **Direct copy** (`cp`) — observations | IODA-formatted observation files already exist on Discover | `IngestObs` |
| **Download → Convert → Ingest** — observations | Raw observation files (e.g. HDF5) need to be fetched from a remote server (NASA GES DISC, etc.) and converted to IODA format first | `DownloadObs → ConvertObsToIoda → IngestObs` |
| **Background ingest** — backgrounds | Background/forecast files already exist on a shared filesystem and just need registering in R2D2 | `SaveBackground` |

---

## Pipeline 1: Direct Copy (files already on Discover)

Use this when IODA-formatted files are already available on the local filesystem.

### Step 1: Add your observation to the suite config

Edit `src/swell/suites/r2d2_ingest/suite_config.py` and update (or create) the appropriate
section. For example for marine observations, update `ingest_obs_marine`:

```python
qd.obs_to_ingest(['adt_cryosat2n', 'my_obs'])   # Add yours here
qd.start_cycle_point("2023-07-02T06:00:00Z")    # When to start
qd.final_cycle_point("2023-07-03T06:00:00Z")    # When to stop
```

### Step 2: Register your observation

Your observation needs an entry in `src/swell/configuration/observation_ioda_names.yaml` so the system knows the R2D2 metadata keys associated with the observations such as `provider` and `ioda_name`:

```yaml
ioda instrument names:
  - ioda name: ioda_name
    full name: "Observation Type/Name"
    inst type: inst_type
    provider: provider_name
```

Skip this step if your observation is already listed.

### Step 3: Create the ingest YAML

Create `src/swell/configuration/jedi/interfaces/<model>/ingest_observations/my_obs.yaml`:

```yaml
acquisition_method: 'cp'
cp_source: '/discover/nobackup/your/path/obs/YYYY/MM/obs_YYYYMMDDHH.nc'
```

Date placeholders in the path are replaced at runtime:

### Step 4: Create and run the experiment

```bash
swell create ingest_obs_marine
swell launch <experiment_path>
```

The workflow steps through each cycle time, finds your files, and stores them in R2D2.

---

## Pipeline 2: Download → Convert → Ingest

Use this pipeline when raw observation files (e.g. HDF5 granules from NASA GES DISC) need to be
downloaded from a remote HTTPS server and converted to IODA format before ingestion.
The `ingest_obs_cf` suite config uses this pipeline.

Enable the pipeline in `suite_config.py` with:

```python
qd.download_convert_pipeline(True)
```

With this flag set, each Cylc cycle runs three tasks in sequence:

```
DownloadObs → ConvertObsToIoda → IngestObs
```

### Step 1: Add your observation to the suite config

```python
qd.obs_to_download(['my_obs'])    # Used by DownloadObs and ConvertObsToIoda
qd.obs_to_ingest(['my_obs'])      # Used by IngestObs
qd.download_convert_pipeline(True)
qd.converter_path('/path/to/ioda-converter')  # Where ioda-converter scripts live
qd.start_cycle_point("2023-08-10T00:00:00Z")
qd.final_cycle_point("2023-08-11T00:00:00Z")
```

`converter_path` is optional, if omitted, the task looks in
`<experiment>/jedi_bundle/build/bin/`.

### Step 2: Register your observation

Same as the direct-copy pipeline, add an entry to `observation_ioda_names.yaml`.

### Step 3: Create the download YAML

Create `src/swell/configuration/jedi/interfaces/<model>/download_observations/my_obs.yaml`.

The `retrieval_method` key selects how files are discovered and downloaded.
Three remote methods are supported (`https` has two modes: directory listing,
or a remote index with `index_url`):

---

#### `retrieval_method: https` (default)

Scrapes an HTML directory listing from a remote HTTPS server and downloads
matching files. Use this for datasets served via GES DISC or similar
directory-listing endpoints.

```yaml
retrieval_method: https   # optional — https is the default
remote_host: https://snpp-omps.gesdisc.eosdis.nasa.gov
remote_path_template: /data/SNPP_OMPS_Level2/OMPS_NPP_NMTO3_L2.2/YYYY/JJJ/
filename_pattern: OMPS-NPP_NMTO3-L2_v2.1_YYYYmMMDDtHH*.h5
auth_type: earthdata_token

# How far before window_begin to extend the file search.
# Use this to capture orbit granules that started before the DA window
# but contain data within it. Set to the maximum granule/orbit duration.
max_orbit_duration: PT2H
```

Supported placeholders in `remote_path_template` and `filename_pattern`:
`YYYY`, `MM`, `DD`, `JJJ` (day-of-year), `HH`. Use `*` as a wildcard in
`filename_pattern` where the exact timestamp is not known in advance.

- With `auth_type` set to `earthdata_token`, authentication uses `~/.netrc` and no tokens are stored in the config.
- Follow the instructions on the NASA Earthdata website [here](https://urs.earthdata.nasa.gov/documentation/for_users/data_access/create_net_rc_file) to create
- an account and set up the authentication.

##### `https` with a remote index (`index_url`)

Some archives can't be listed per window. For example, the
[WOUDC](https://woudc.org) archive is organised as
`<station>/<instrument>/<year>/<file>`, with file names that differ between
contributors. Setting `index_url` makes the `https` method get the file URLs
from an [OGC API - Features](https://ogcapi.ogc.org/features/) index queried
for the window, then download each file over HTTPS. The index is queried once
per cycle, and its pages are followed through their `next` links. The
`ozonesonde` observation uses this mode:

```yaml
retrieval_method: https
index_response_format: ogc_features   # optional, the default (and only supported format)
index_url: https://api.woudc.org/collections/data_records/items
index_params:
  content_category: OzoneSonde
  properties: url
index_url_property: url
index_filename_parts: 4               # stn076_ecc_2025_YR250101.CSV
filename_pattern: '*'                 # files passed to the converter
index_time_padding: PT30H
max_orbit_duration: PT0H
```

| Key | Required | Description |
|-----|----------|-------------|
| `index_url` | Yes | OGC API - Features `items` endpoint |
| `index_response_format` | No | Index layout; only `ogc_features` (default) is supported |
| `index_params` | No | Extra query parameters. `f=json`, `datetime` (the search interval) and `limit` are added unless set here |
| `index_url_property` | No | Feature property holding the file URL. Default `url` |
| `index_filename_parts` | No | Number of trailing URL path components joined with `_` to name the local file, so that files with the same name in different remote directories do not collide. Default `1` (file name only) |
| `index_page_size` | No | Features requested per page. Default `1000` |
| `index_time_padding` | No | ISO-8601 duration added on **both** sides of the search interval, for indexes whose times may differ from the true observation time. Default `PT0H` |
| `max_orbit_duration` | No | ISO-8601 duration; extends the search interval backwards. Default `PT0H` |
| `index_retries` | No | Attempts per index page before the task aborts (at least 1). Default `3`, with a growing pause between attempts |
| `filename_pattern` | No | Glob used by `ConvertObsToIoda` to pick the downloaded files (use `'*'` for this mode) |

`index_url` and string `index_params` values may use the placeholders
`{search_begin}` and `{search_end}` (ISO-8601 UTC), and `{search_begin_date}` and
`{search_end_date}` (`YYYY-MM-DD`). These are the bounds of the **search
interval**, not of the DA window: the window is extended backwards by
`max_orbit_duration` and on both sides by `index_time_padding`.

Behaviour:

- An empty index result is not an error. The cycle downloads nothing,
  `ConvertObsToIoda` skips the observation, and `IngestObs` logs that there is no
  file. This is the normal case for sparse data such as ozonesondes.
- An index query that still fails after `index_retries` attempts aborts the task,
  so Cylc can retry the cycle instead of silently missing data.
- A failed file download is logged and counted as failed. The other files are
  still downloaded.
- Records without a URL, or whose file name would be unsafe (empty, `.`, `..`,
  or containing a path separator), are skipped with a warning. A URL listed more
  than once is downloaded once.
- No credentials are needed for public indexes such as WOUDC.

> **WOUDC note:** the WOUDC index's `timestamp_utc` is wrong for stations whose
> `UTCOffset` is not zero: it is computed as local time + offset. The WOUDC
> Contributor Guide (3.2.1.6) defines UTC = local time − offset. The error is
> 2 × offset (−24 h to +28 h), so `ozonesonde.yaml` pads the query by `PT30H` on
> both sides. The converter then keeps exactly the profiles launched in the window,
> using the launch time read from each file.

---

#### `retrieval_method: s3_public`

Lists and downloads objects from a publicly readable S3 bucket using
anonymous access (no AWS credentials). This is used for TROPOMI products.

```yaml
retrieval_method: s3_public
s3_source: s3://meeo-s5p/NRTI/L2__NO2___/YYYY/MM/DD
filename_pattern: S5P_NRTI_L2__NO2____YYYYMMDDTHH*.nc
max_orbit_duration: PT2H
```

| Key | Required | Description |
|-----|----------|-------------|
| `s3_source` | Yes | S3 URI template including placeholders (`YYYY`, `MM`, `DD`) |
| `filename_pattern` | No | Optional filename filter using placeholders/wildcards |
| `max_orbit_duration` | No | ISO-8601 duration for backward window extension |

---

#### `retrieval_method: cmr`

Queries the [NASA CMR API](https://cmr.earthdata.nasa.gov/search) to discover
granule download URLs, then fetches each file over authenticated HTTPS using
Earthdata credentials from `~/.netrc`.

Use this for NASA ASDC datasets (e.g. TEMPO NO2) where direct S3 access is
restricted to AWS `us-west-2`. CMR + HTTPS works from any network including
Discover and other HPC systems.

```yaml
retrieval_method: cmr
cmr_short_name: TEMPO_NO2_L2      # CMR collection short name
cmr_version: V03                  # collection version (optional)
max_orbit_duration: PT2H          # extend search window backwards (optional, default PT0H)
```

| Key | Required | Description |
|-----|----------|-------------|
| `cmr_short_name` | Yes | CMR collection short name (e.g. `TEMPO_NO2_L2`, `OMPS_NPP_NMTO3_L2`) |
| `cmr_version` | No | Collection version string (e.g. `V03`). Omit to match all versions. |
| `max_orbit_duration` | No | ISO-8601 duration; extends the CMR temporal query backwards so granules starting just before `window_begin` are not missed. Default `PT0H`. |

CMR search requires no authentication, but you'll need Earthdata account. You can register at [urs.earthdata.nasa.gov](https://urs.earthdata.nasa.gov/) if you don't have one. File downloads use the four-step
Earthdata OAuth flow with credentials from `~/.netrc`:

```
machine urs.earthdata.nasa.gov login <username> password <password>
```



`DownloadObs` task places files in `<cycle_dir>/download/<obs_name>/`.

#### Overriding download config per-observation

`download_obs_config_overrides` lets you override fields of a
`download_observations/<obs>.yaml` file from the experiment's suite config,
without editing the source YAML. This is useful for switching a source's
provider stream (e.g. NRTI vs. OFFL) on a per-experiment basis, or making any
other one-off adjustment to a download config.

Set it alongside `obs_to_download` in `suite_config.py`:

```python
qd.obs_to_download(['my_obs'])
qd.download_obs_config_overrides({
    'my_obs': {
        's3_source': 'OFFL'
    }
})
```

Keys are observation names (matching `obs_to_download`); values are dicts of
fields to override in that observation's download YAML. `DownloadObs` applies
these overrides on top of the loaded YAML immediately before downloading, so
any key present in the download YAML can be overridden this way.

##### Using a local archive instead of downloading

`retrieval_method: local` links granule files that already exist on a local filesystem (for
example on NCCS Discover) into the cycle download directory instead of downloading them. The
files are used as is; tar files are not supported and must be extracted beforehand. It is not
the default of any observation; select it with an override:

```python
qd.download_obs_config_overrides({
    'mls_o3_nrt': {
        'retrieval_method': 'local',
        'local_file_template': '/discover/.../MLS_nrt/Y%Y/M%m/MLS-Aura_L2GP-O3_v05-*-NRT-*-c01_%Yd%jt*.he5',
    }
})
```

`local_file_template` is a `strftime` template (`%Y`, `%m`, `%d`, `%j` = day of year) resolved
for every day touched by the search window; `*` wildcards are allowed. If
`granule_start_regex`/`granule_start_format` are set in the download YAML, only granules
starting inside the window are kept.


### Step 4: Create the converter YAML

Create `src/swell/configuration/jedi/interfaces/<model>/convert_observations/my_obs.yaml`:

```yaml
# Name of the ioda-converters Python script (must be in converter_path or jedi_bundle/build/bin/)
converter_script: my_obs_h52ioda.py

# Output filename template — must match `source` in the ingest YAML below
output_filename_template: "my_obs_%Y%m%d%H.nc"

# Any additional flags passed to the converter after -i <inputs> -o <output>
extra_flags:
  -q: 128
  -e: atbd
```

The converter is invoked as:

```
python3 <converter_path>/<converter_script> \
    -i <file1> <file2> ... \
    -o <cycle_dir>/ioda/<obs_name>/<output_filename> \
    [extra_flags]
```

Input files are discovered automatically from the download directory using the
`filename_pattern` in the download YAML.

### Step 5: Create the ingest YAML

Create `src/swell/configuration/jedi/interfaces/<model>/ingest_observations/my_obs.yaml`:

```yaml
acquisition_method: local
source: ioda/my_obs/my_obs_%Y%m%d%H.nc   # path relative to cycle_dir
```

`acquisition_method: local` tells `IngestObs` to look for the file in the cycle
directory (produced by `ConvertObsToIoda`) rather than copying from a static path.
The `source` template must match `output_filename_template` in the converter YAML.

### Step 6: Create and run the experiment

```bash
swell create ingest_obs_cf
swell launch <experiment_path>
```

---

## Pipeline 3: Background Ingestion

Background ingestion is a different data type and a different task from the observation
pipelines above. It uses `SaveBackground` (not `IngestObs`), and there is no download/convert
step: it stores background/forecast files that already exist on a shared filesystem directly
into R2D2, as symlinks by default.

`SaveBackground` is built around a single daily forecast run: it expects one forecast
initialization time per cycle (currently 09Z) and registers each of that forecast's 24 hourly
steps (`PT0H`–`PT23H`) in R2D2.

### Step 1: Enable the background pipeline in the suite config

Edit `src/swell/suites/r2d2_ingest/suite_config.py`:

```python
qd.ingest_background_pipeline(True)
qd.cycle_times(['T09'])                          # Must match the forecast init hour
qd.start_cycle_point("2025-10-02T09:00:00Z")     # Forecast initialization time
qd.final_cycle_point("2025-10-02T09:00:00Z")
qd.model_components(['geos_cf'])
```

### Step 2: Configure the background source

Under your model component's config block:

```python
geos_cf=[
    qd.dry_run(True),
    qd.background_source_path(),                # strftime path template to the source files
    qd.background_experiment('geos_cf_oper'),   # R2D2 experiment name for backgrounds
    qd.horizontal_resolution('c360'),           # R2D2 resolution string
    qd.store_as_symlink(True),                  # Register as symlink instead of copying
]
```

`background_source_path` is a strftime template resolved once per hourly step, for example:

```
/css/gmao/geos-cf/NRTv2/priv/ana/Y%Y/M%m/D%d/GEOS.cf.ana.jdi_inst_1hr_glo_C360x360x6_v72.%Y%m%d_%H%Mz.R0.nc4
```

### Step 3: Create and run the experiment

```bash
swell create ingest_background_cf
# Set dry_run in experiment.yaml False to actually store files, or keep true to preview which files you will be storing.
swell launch <experiment_path>
```

See the `ingest_background_cf` suite under "Pre-configured suites" below for a complete worked
example.

---

## Editing configs in an existing experiment

When you run `swell create`, observation YAML files are copied from the swell source
tree into your experiment directory:

```
<experiment_path>/configuration/jedi/interfaces/<model>/
├── download_observations/
├── convert_observations/
└── ingest_observations/
```

The tasks read from **this experiment copy**, not the source code. You can edit these
files directly in your experiment directory without modifying swell or re-running
`swell create`. Changes take effect on the next task run.

---

## Pre-configured suites

### `ingest_obs_marine` — ADT observations on Discover

```bash
swell create ingest_obs_marine
swell launch <experiment_path>
```

Ingests `adt_cryosat2n` from July 2021 using the direct-copy pipeline. Runs in
dry-run mode by default.

Example ingest YAML (`adt_cryosat2n.yaml`):
```yaml
acquisition_method: 'cp'
cp_source: '/discover/nobackup/projects/gmao/soca/obs/ioda/ocean/adt_cryosat2n/YYYY/MM/ioda-obs-YYYYMMDDHH-adt_cryosat2n.nc'
```

### `ingest_background_cf` — GEOS-CF JEDI hourly backgrounds

```bash
swell create ingest_background_cf
# Set dry_run in experiment.yaml false to actually store files, or keep true to preview which files you will be storing.
swell launch <experiment_path>
```

Stores GEOS-CF NRT `jdi` collection's hourly files into R2D2 as symlinks. Files already
exist on the CSS shared filesystem. Each cycle runs a
single `SaveBackground` task that loops over 24 hourly steps (PT0H–PT23H) from the 09Z
forecast start and calls `r2d2.store(..., store_as_symlink=True)` for each. Because of this,
`start_cycle_point` must be set to the forecast initialization time (`09Z`),
e.g. `2025-10-02T09:00:00Z`.

Key config keys (set in `experiment.yaml` under `geos_cf`):

| Key | Default | Description |
|-----|---------|-------------|
| `background_source_path` | CSS NRTv2 path | strftime path template, e.g. `Y%Y/M%m/D%d/...%Y%m%d_%H%Mz...` |
| `background_experiment` | `geos_cf_v2` | R2D2 experiment name |
| `horizontal_resolution` | `c360` | R2D2 resolution string |
| `store_as_symlink` | `true` | Register as symlink rather than copying the file |
| `dry_run` | `true` | Log what would be stored without writing to R2D2 |


### `ingest_obs_cf` — GEOS-CF composition observations

```bash
swell create ingest_obs_cf
swell launch <experiment_path>
```

Downloads raw granules from remote servers, converts them to IODA format, and
ingests the result into R2D2. Uses the `DownloadObs → ConvertObsToIoda → IngestObs`
pipeline. The NASA sources (`cmr` and GES DISC `https`) require Earthdata
credentials in `~/.netrc`. TROPOMI (public S3) and the WOUDC ozonesondes need no
credentials.

Ingestable observation configurations for `geos_cf`:

| Observation | Retrieval method | Source |
|-------------|-----------------|--------|
| `tempo_no2_tropo` | `cmr` | NASA CMR + ASDC HTTPS |
| `omps_o3_nm_total` | `https` | NASA GES DISC directory listing |
| `tropomi_s5p_no2_tropo` | `s3_public` | Public S3 (`s3://meeo-s5p/.../L2__NO2___/...`) |
| `tropomi_s5p_co_total` | `s3_public` | Public S3 (`s3://meeo-s5p/.../L2__CO____/...`) |
| `mls_o3_res` | `cmr` | NASA CMR |
| `mls_o3_nrt` | `cmr` (default) or `local` (override) | NASA CMR / local Discover archive |
| `ozonesonde` | `https` with `index_url` | WOUDC API index (`data_records`) + WOUDC archive (WAF) |

The default `ingest_obs_cf` suite currently includes:

- `omps_o3_nm_total`
- `tropomi_s5p_no2_tropo`
- `tropomi_s5p_co_total`
- `tempo_no2_tropo`
- `mls_o3_res`
- `ozonesonde`

`ozonesonde` profiles (WOUDC, converted with `woudc_ozonesonde2ioda.py`) are for
evaluation only: they are never assimilated. Stations submit files days to months
after launch, so most recent windows have no profile. That is normal and doesn't
fail the cycle. Running a window again later picks up the late files.

Suite configuration:
```python
qd.download_convert_pipeline(True)
qd.obs_to_download(['omps_o3_nm_total', 'tropomi_s5p_no2_tropo',
                    'tropomi_s5p_co_total', 'tempo_no2_tropo',
                    'mls_o3_res', 'ozonesonde'])
qd.obs_to_ingest(['omps_o3_nm_total', 'tropomi_s5p_no2_tropo',
                  'tropomi_s5p_co_total', 'tempo_no2_tropo',
                  'mls_o3_res', 'ozonesonde'])
qd.converter_path('/path/to/jedi-bundle/build/bin/')
qd.window_length("PT6H")
qd.dry_run(False)
```

If you are developing a new built-in observation configuration, update
`suite_config.py` and the source configuration files below. If you are running
from an installed/static Swell environment, prefer an override YAML or edit the
copied configuration in your experiment directory after `swell create`.

---

## Suite configuration reference

| Key | Used by | Description |
|-----|---------|-------------|
| `start_cycle_point` | Cylc | First cycle to process (ISO-8601) |
| `final_cycle_point` | Cylc | Last cycle to process (ISO-8601) |
| `cycle_times` | Cylc | Hours of day to process (e.g. `['T00','T06','T12','T18']`) |
| `obs_to_ingest` | `IngestObs` | List of observation names to ingest into R2D2 |
| `obs_to_download` | `DownloadObs`, `ConvertObsToIoda` | List of obs names to download and convert |
| `download_convert_pipeline` | `flow.cylc` | `True` enables the Download→Convert→Ingest pipeline |
| `ingest_background_pipeline` | `flow.cylc` | `True` enables the `SaveBackground` task for background ingestion |
| `converter_path` | `ConvertObsToIoda` | Directory containing ioda-converter scripts |
| `window_length` | `DownloadObs` | DA window length as ISO-8601 duration (e.g. `"PT6H"`) |
| `dry_run` | All tasks | `True` = log only, no files downloaded/stored |
| `background_source_path` | `SaveBackground` | strftime path template for background files |
| `background_experiment` | `SaveBackground` | R2D2 experiment name for backgrounds |
| `store_as_symlink` | `SaveBackground`, `IngestObs` | `True` = register as symlink instead of copying |

---

## How it works

### Direct-copy pipeline

For each cycle, `IngestObs`:
1. Reads `obs_to_ingest` from `experiment.yaml`
2. Loads each obs's YAML from the experiment directory
3. Replaces date placeholders to build the source file path
4. Calls `r2d2.store()` with the file and its metadata (provider, obs type, window, extension)

### Download → Convert → Ingest pipeline

For each cycle:

1. **`DownloadObs`** reads `obs_to_download`, then for each obs:
   - Reads `download_observations/<obs_name>.yaml`
   - Extends the DA window backwards by `max_orbit_duration` to avoid missing partial orbits
   - **`https`**: walks through each hour slot, lists the remote directory, and downloads matching files
   - **`cmr`**: queries the NASA CMR API for granule URLs covering the window, then downloads each file via authenticated HTTPS
   - Files are placed in `<cycle_dir>/download/<obs_name>/`

2. **`ConvertObsToIoda`** reads `obs_to_download`, then for each obs:
   - Reads `convert_observations/<obs_name>.yaml`
   - Collects all files from `<cycle_dir>/download/<obs_name>/`
   - Runs the ioda-converter Python script in a single call: `-i <all files> -o <cycle_dir>/ioda/<obs_name>/<output>`

3. **`IngestObs`** reads `obs_to_ingest` with `acquisition_method: local`:
   - Looks for the converted file in `<cycle_dir>/ioda/<obs_name>/`
   - Calls `r2d2.store()` to ingest it

### Background ingestion pipeline

Unlike the observation pipelines, `SaveBackground` runs once per cycle and handles a whole
forecast's worth of files in that single run — there's no separate download/convert task, and
the cycle point is the forecast initialization time rather than a DA window:

1. Confirms the cycle time's hour matches the expected forecast initialization hour (currently
   09Z); aborts if `cycle_times` is misconfigured.
2. Loops over each hourly step of the forecast (`PT0H`–`PT23H`).
3. For each step, resolves the source file path by applying `strftime` to
   `background_source_path`, and confirms the file exists.
4. Calls `r2d2.store()` for each file, registering it under `background_experiment` /
   `horizontal_resolution`, as a symlink if `store_as_symlink` is `True` (the default).

---

## Dry run mode

All tasks respect `dry_run: True`. The suite logs what it would do — listing remote
directories, building converter commands, resolving file paths — without downloading,
converting, or writing to R2D2. Set `dry_run: False` in the suite config when you are
ready for real ingestion.

---

## Troubleshooting

**"File not found"** — For `cp` method: check that your `cp_source` path pattern is
correct and that files exist for your date range; `IngestObs` fails in this case.
For `local` method, a missing file is not an error: `ConvertObsToIoda` writes no file
when there are no observations in the window, so `IngestObs` logs a warning and
completes with nothing to ingest. If you expected data for that cycle, check that
`ConvertObsToIoda` ran successfully and that the `source` path in the ingest YAML
matches the `output_filename_template` in the converter YAML.

**"No provider found for observation X"** — Add an entry for your observation in
`observation_ioda_names.yaml`.

**"Converter script not found"** — Check that `converter_path` (or
`jedi_bundle/build/bin/`) contains the script named in
`convert_observations/<obs_name>.yaml`.

**Download failures (401/403)** — Ensure your Earthdata credentials are in `~/.netrc`
in the format:
```
machine urs.earthdata.nasa.gov login <username> password <password>
```

File permissions must be `600` (`chmod 600 ~/.netrc`). For ASDC datasets
(`retrieval_method: cmr`), also confirm that the ASDC DAAC application is
approved in your Earthdata account (urs.earthdata.nasa.gov -> Applications ->
Authorized Apps).

**"SaveBackground expects cycle_time hour to be 09Z"** — `SaveBackground` assumes a single daily
forecast run at a fixed initialization hour. Check that `cycle_times` in the suite config matches
the forecast's actual initialization hour (e.g. `['T09']`).
