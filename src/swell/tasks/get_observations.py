# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------

import isodate
import numpy as np
import os
import shutil
from collections.abc import Iterator
import yaml
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, datetime as dt

from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
import swell.configuration.question_defaults as qd
from swell.utilities.r2d2_utils import get_r2d2_model_name, load_r2d2_credentials
from swell.utilities import s3 as swell_s3
from swell.utilities.datetime_util import datetime_formats
from swell.utilities.observations import get_ioda_names_list, get_provider_for_observation

# Harcoded tolerance limits for duplicate check in read_and_combine
_DEDUP_TOL_LATLON = 1e-4   # degrees (~11 m)
_DEDUP_TOL_TIME_S = 1     # seconds
_DEDUP_TOL_DEPTH_M = 0.01    # meters (insitu only)

# ----------------------------------------------------------------------------------------------

task_name = 'GetObservations'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True
        self.questions = [
            qd.background_time_offset(),
            qd.crtm_coeff_dir(),
            qd.observations(),
            qd.cycling_varbc(),
            qd.fetch_obs_from_public_s3(),
            qd.obs_experiment(),
            qd.observation_providers(),
            qd.observing_system_records_path(),
            qd.window_length(),
            qd.cache_fetch()
        ]

# --------------------------------------------------------------------------------------------------


def run_r2d2_fetch(r2d2_dict: dict) -> None:

    """Runs fetch command for all types of obs files

    Arguments:
    r2d2_dict: Dictionary of r2d2 fetch parameters, ALSO including additional information including:
    **r2d2_dict['fetch_empty']: bool whether fetching empty obs file is appropriate
    **r2d2_dict['cycle_dir']: Experiment cycle directory
    **r2d2_dict['logger']: Swell logger

    These values will be popped from the dictionary before running the fetch command
    """

    import r2d2

    fetch_empty_obs = r2d2_dict.pop('fetch_empty', False)
    cycle_dir = r2d2_dict.pop('cycle_dir')
    logger = r2d2_dict.pop('logger')
    cache_fetch = r2d2_dict.pop('cache_fetch', True)
    # Optional: fetch directly from a public S3 bucket instead of R2D2. When
    # present, the file is pulled anonymously from the bucket into target_file
    # and nothing is stored/copied into any R2D2 datastore.
    external_s3 = r2d2_dict.pop('external_s3', None)

    target_file = r2d2_dict['target_file']

    # Skip fetch if caching is enabled and the file already exists
    if cache_fetch and os.path.exists(target_file) and os.path.getsize(target_file) > 0:
        logger.info(f"Cache exists, skipping fetch: {target_file}")
        return

    try:
        if external_s3 is not None:
            _fetch_from_public_s3(external_s3, r2d2_dict, logger)
        else:
            r2d2.fetch(**r2d2_dict)
        logger.info(f"Successfully fetched {target_file}")
    except Exception as e:
        # If this can be an empty obs file, fetch or copy empty file to the target file
        if fetch_empty_obs:
            logger.info(f"Failed to fetch {target_file}. Fetch empty observation instead.")
            empty_obs_file = os.path.join(cycle_dir, 'empty_obs.nc4')
            if not os.path.exists(empty_obs_file):
                # fetch empty obs, if it doesn't exist
                r2d2.fetch(
                    item='observation',
                    provider='empty_provider',
                    observation_type='empty_type',
                    file_extension='nc4',
                    window_start='19700101T030000Z',
                    window_length='PT6H',
                    target_file=empty_obs_file,
                )

            # Copy the empty file to the target file directory
            shutil.copy(empty_obs_file, target_file)

        else:
            raise Exception(e)

    # Change the permissions
    os.chmod(target_file, 0o644)

# --------------------------------------------------------------------------------------------------


def _resolve_s3_key(client, bucket: str, key_template: str,
                    filename_pattern: str | None, when: dt) -> str:
    """Resolve one key template to a concrete S3 object key for a sub-window.

    By default this is exact-key mode: the template fully determines the key, so no
    listing happens at all. If a ``filename_pattern`` is supplied, the template is
    instead treated as a prefix that is listed and filtered, and the first matching
    object is used.
    """
    if filename_pattern:
        prefix = swell_s3.resolve_template(key_template, when)
        filename_glob = swell_s3.resolve_template(filename_pattern, when)
        regex = swell_s3.glob_to_regex(filename_glob)
        matches = swell_s3.list_matching_keys(client, bucket, prefix, regex)
        if not matches:
            raise FileNotFoundError(
                f's3://{bucket}/{prefix} has no object matching {filename_glob}')
        return matches[0]

    return swell_s3.resolve_template(key_template, when)


def _fetch_from_public_s3(external_s3: dict, r2d2_dict: dict, logger) -> None:
    """Download an observation's file directly from a public S3 bucket.

    The key is built from the sub-window time (``window_start``) and the observation's
    ``s3_key_template``, then fetched anonymously into ``target_file``. Nothing is stored
    in any R2D2 datastore.

    Raises if the object is missing, which run_r2d2_fetch turns into an empty obs, so a
    missing sub-window behaves just like a missing R2D2 fetch.
    """
    target_file = r2d2_dict['target_file']
    bucket = external_s3['bucket']
    key_template = external_s3['key_template']
    filename_pattern = external_s3.get('filename_pattern')
    when = dt.strptime(r2d2_dict['window_start'], datetime_formats['iso_format'])

    client = swell_s3.anonymous_s3_client()
    key = _resolve_s3_key(client, bucket, key_template, filename_pattern, when)

    logger.info(f'Fetching from public S3: s3://{bucket}/{key}')
    swell_s3.download_object(client, bucket, key, target_file)


# --------------------------------------------------------------------------------------------------

class GetObservations(taskBase):

    def execute(self) -> None:
        """
        Acquires observation files for a given experiment and cycle.

        To have additional flexibility in terms of R2D2 files, this task combines
        observation files that are organized under sub-windows. Currently, this
        combination can only handle Location and Channel dimensions.

        First, it finds the observation files that encompass the desired
        time window. For example, if the file time window is 6 hours and the middle
        of the DA window is 9Z, it needs to find the first observation file
        that starts at or before 6Z and the last observation file that ends at or
        after 12Z.

        For simplicity, we expect R2D2 obs files to have PT6H windows and
        that they were organized by start dates: 21Z, 03Z, 09Z, and 15Z (which
        may likely change in the future).

        Hence, you would have two scenarios where this task will create a list of
        the input files, fetch, and combine:

        1) The DA window matches the observation file window. (fetch a single file)

        2) The DA window is larger than the observation file window. Fetch AND
        combine all observation files that cover the full DA window. This could
        happen in two ways (examples are given for inputs (PT6H) to output (P1D)
        conversion).

        a) The DA window is perfectly covered by multiple observation files.

            Note for the few people that might actually care about this part:
            If you are considering using MERRA2 replay with GEOS, this is what
            you should be aiming for. R2D2 observations times (PT6H) are adjusted
            for that type of compatibility pertaining model and obs start times.

        inputs:       FILE1          FILE2           FILE3            FILE4
                ------------------------------------------------------------------
                        |              |               |                |
                       21Z            03Z             09Z              15Z
                        |              |               |                |
                ------------------------------------------------------------------
        output:                                      FILE1

        b) The DA window falls outside of observation file boundaries. There
        will be extra observations in the combined file but JEDI can handle that.

        inputs:       FILE1           FILE2           FILE3             FILE4           FILE5
                ------------------------------------------------------------------------------------
                        |       !       |               |        !        |               |        !
                       21Z      !      03Z             09Z      12Z      15Z             21Z       !
                        |       !       |               |        !        |               |        !
                ------------------------------------------------------------------------------------
        output:                                                FILE1

        Parameters
        ----------
        All inputs are extracted from the JEDI experiment file configuration.
        See the taskBase constructor for more information.

        Work Remaining
        --------------
        "tlapse" files need to be fetched.
        """

        # Load R2D2 credentials
        # ---------------------
        load_r2d2_credentials(
            self.logger,
            self.platform(),
            r2d2_server=self.config.r2d2_server(default=None),
        )

        r2d2_datastore = self.config.r2d2_datastore(default=None)

        # Parse config
        # ------------
        obs_experiment = self.config.obs_experiment()
        background_time_offset = self.config.background_time_offset()
        observation_providers = self.config.observation_providers(default={})
        window_length = self.config.window_length()
        crtm_coeff_dir = self.config.crtm_coeff_dir(None)
        window_length = self.config.window_length()
        cycling_varbc = self.config.cycling_varbc(None)
        cache_fetch = self.config.cache_fetch(True)
        # When True, observations that have a fetch_observations_s3
        # registry entry are pulled directly from a public S3 bucket instead of
        # R2D2. When False (default) every observation goes through R2D2 as before.
        fetch_obs_from_public_s3 = self.config.fetch_obs_from_public_s3(False)
        # Get model component and translate to R2D2 model name
        model_component = self.get_model()
        r2d2_model = get_r2d2_model_name(model_component)

        observations = self.config.observations()

        # Use the observation specified on the command line, if present
        parameter = self.get_parameter()
        if parameter is not None:
            observations = [parameter]

        # Set the observing system records path
        self.jedi_rendering.set_obs_records_path(self.config.observing_system_records_path(None))

        # Get window begin time
        window_begin = self.da_window_params.window_begin(window_length)
        window_begin_dto = self.da_window_params.window_begin_iso(window_length, dto=True)
        window_end_dto = self.da_window_params.window_end_iso(window_length,
                                                              dto=True)
        background_time = self.da_window_params.background_time(background_time_offset)
        background_time_iso = self.da_window_params.background_time_iso(background_time_offset)

        # Determine the input observation files to be fetched, this mainly depends on
        # the observation file organization in R2D2. In other words, they could be
        # organized by hourly subsets instead of 6-hourly subsets.
        # Since there are R2D2 local and shared options using glob would not be
        # feasible and this helps user to have more flexibility in terms R2D2 structure
        # -----------------------------------------------------------------------
        obs_timesteps = ['T03', 'T09', 'T15', 'T21']
        obs_window_length = 'PT6H'

        obs_list_dto = self.create_obs_time_list(obs_timesteps, window_begin_dto, window_end_dto)
        # Add to JEDI template rendering dictionary
        self.jedi_rendering.add_key('background_time', background_time)
        self.jedi_rendering.add_key('crtm_coeff_dir', crtm_coeff_dir)
        self.jedi_rendering.add_key('window_begin', window_begin)
        self.jedi_rendering.add_key('marine_models', self.config.marine_models(None))

        # Set placeholder, as not relevant to this task
        self.jedi_rendering.add_key('io_max_pool_size', 1)

        # Needed for localization templating
        self.jedi_rendering.add_key('suite_to_run', self.config.suite_to_run())

        # Read observation ioda names
        ioda_names_list = get_ioda_names_list()

        # Create a dictionary of all fetch criteria
        # -----------------------------------------
        r2d2_fetch_dicts = []

        # Dictionary tracking all observation files
        # -----------------------------------------
        observation_dicts = {}

        # Per-observation sub-window time list. Observations fetched directly from
        # a public S3 bucket may sit on a different synoptic grid than the default
        # (e.g. NOAA reanalysis files are organized at 00/06/12/18z or daily), so
        # the time list is resolved per observation.
        # -----------------------------------------------------------------------
        obs_time_lists = {}

        # Loop over observation operators
        # -------------------------------
        for observation in observations:

            # Open the observation operator dictionary
            # ----------------------------------------
            observation_dicts[observation] = observation_dict = \
                    self.jedi_rendering.render_interface_observations(observation)

            # Get the set obs providers for each observation
            # ----------------------------------------------
            obs_provider = get_provider_for_observation(
                observation,
                ioda_names_list,
                self.logger,
                provider_overrides=observation_providers,
            )

            # Derive the file extension from the obsfile template in the obs YAML
            # this is the single source of truth for what format JEDI expects.
            obsfile_template = observation_dict['obs space']['obsdatain']['engine']['obsfile']
            obs_file_extension = os.path.splitext(obsfile_template)[1].lstrip('.')

            # If this observation is registered to be fetched directly from a
            # public S3 bucket, load its config and resolve the sub-window grid it
            # uses; otherwise fall back to the default R2D2 grid.
            # -------------------------------------------------------------------
            external_s3_config = None
            if fetch_obs_from_public_s3:
                external_s3_config = self.get_external_s3_config(observation)
            if external_s3_config and external_s3_config.get('obs_timesteps'):
                this_window_length = external_s3_config.get('obs_window_length',
                                                            obs_window_length)
                this_obs_list = self.create_obs_time_list(
                    external_s3_config['obs_timesteps'], window_begin_dto, window_end_dto)
            else:
                this_window_length = obs_window_length
                this_obs_list = obs_list_dto
            obs_time_lists[observation] = this_obs_list

            # Fetch observation files
            # -----------------------
            combine_input_files = []
            # Here, we are fetching
            for obs_num, obs_time in enumerate(this_obs_list):
                obs_window_begin = dt.strftime(obs_time, datetime_formats['iso_format'])
                target_file = os.path.join(
                    self.cycle_dir(), f'{observation}.{obs_num}.{obs_file_extension}'
                )
                combine_input_files.append(target_file)

                fetch_criteria = {
                    'item': 'observation',               # Required for r2d2 v3
                    'provider': obs_provider,            # What we registered with
                    'observation_type': observation,     # From filename
                    'file_extension': obs_file_extension,
                    'window_start': obs_window_begin,    # From filename timestamp
                    'window_length': this_window_length,  # From filename
                    'target_file': target_file,          # Where to save
                    'fetch_empty': True
                }

                # Route this fetch to the public S3 bucket instead of R2D2.
                if external_s3_config:
                    fetch_criteria['external_s3'] = {
                        'bucket': external_s3_config['s3_bucket'],
                        'key_template': external_s3_config['s3_key_template'],
                        'filename_pattern': external_s3_config.get('filename_pattern'),
                    }

                r2d2_fetch_dicts.append(fetch_criteria)

            # Otherwise there is only work to do if the observation operator has bias correction
            # ----------------------------------------------------------------------------------
            if 'obs bias' not in observation_dict:
                continue

            # Satellite and aircraft bias correction (coeff and cov) files
            # -----------------------------------------------
            target_bccoef = observation_dict['obs bias']['input file']
            target_bccovr = observation_dict['obs bias']['covariance']['prior']['input file']

            # We assume fetch is required unless we are cycling VarBC
            fetch_required = True

            if cycling_varbc:
                if self.cycle_time_dto() == self.start_cycle_point_dto():
                    self.logger.info(f'Process bias file {target_bccoef} for the first cycle')
                    self.logger.info(f'Process bias file {target_bccovr} for the first cycle')
                else:
                    self.logger.info(f'Using bias files from the previous cycle')
                    previous_bias_coef = self.previous_cycle_bias(target_bccoef, window_length)
                    previous_bias_covr = self.previous_cycle_bias(target_bccovr, window_length)
                    # Link the previous bias file to the current cycle directory
                    self.logger.info(f'Linking {previous_bias_coef} to {target_bccoef}')
                    self.geos.linker(previous_bias_coef, target_bccoef, dst_dir=self.cycle_dir())
                    self.logger.info(f'Linking {previous_bias_covr} to {target_bccovr}')
                    self.geos.linker(previous_bias_covr, target_bccovr, dst_dir=self.cycle_dir())
                    fetch_required = False

            # Determine the bias file extension and map to R2D2 file_type enum
            if observation == 'aircraft_temperature':
                bias_file_ext = 'acftbias'
                bias_file_type = 'obsbias_coefficients'  # Official JCSDA enum
                bias_err_type = 'obsbias_coeff_errors'   # Official JCSDA enum
            # TODO: Do we want to use bias corrections for winds?
            # TODO: Confirm for extension and err_type. Bias files exist for aircraft_wind
            elif observation == 'aircraft_wind':
                bias_file_type = None  # Option A: Skip
                # Option B: Enable (if bias files should be used for aircraft_wind)
                # bias_file_ext = 'acftbias'
                # bias_coef_type = 'obsbias_coefficients'
                # bias_err_type = 'obsbias_coeff_errors'
            else:
                # Satellite observations
                bias_file_ext = 'satbias'
                bias_file_type = 'satbias'              # Official JCSDA enum
                bias_err_type = 'obsbias_coeff_errors'  # Official JCSDA enum

            # This will skip the fetch if we are cycling VarBC
            if bias_file_type is not None:
                if fetch_required:
                    # Fetch coefficients file (.acftbias or .satbias)
                    self.logger.info(f'Processing bias file {target_bccoef}')
                    r2d2_fetch_dicts.append({
                        'item': 'bias_correction',
                        'target_file': target_bccoef,
                        'model': r2d2_model,
                        'experiment': obs_experiment,
                        'provider': 'gsi',
                        'observation_type': observation,
                        'file_extension': bias_file_ext,
                        'file_type': bias_file_type,
                        'date': background_time_iso
                    })

                    r2d2_fetch_dicts.append({
                        'item': 'bias_correction',
                        'target_file': target_bccovr,
                        'model': r2d2_model,
                        'experiment': obs_experiment,
                        'provider': 'gsi',
                        'observation_type': observation,
                        'file_extension': bias_file_ext + '_cov',
                        'file_type': bias_err_type,  # obsbias_coeff_errors Official JCSDA enum
                        'date': background_time_iso
                    })

            # Skip time lapse part for aircraft observations
            # ----------------------------------------------
            if observation == 'aircraft_temperature' or observation == 'aircraft_wind':
                continue

            # Satellite time lapse
            # --------------------
            for target_file in self.get_tlapse_files(observation_dict):

                self.logger.info(f'Processing satellite time lapse file {target_file}')

                r2d2_fetch_dicts.append({
                    'item': 'bias_correction',
                    'target_file': target_file,
                    'model': r2d2_model,
                    'experiment': obs_experiment,
                    'provider': 'gsi',
                    'observation_type': observation,
                    'file_extension': 'tlapse',
                    'file_type': 'obsbias_tlapse',  # Official JCSDA enum
                    'date': background_time_iso
                })

        for fetch_dict in r2d2_fetch_dicts:
            fetch_dict['logger'] = self.logger
            fetch_dict['cycle_dir'] = self.cycle_dir()
            fetch_dict['cache_fetch'] = cache_fetch
            if r2d2_datastore:
                fetch_dict['data_store'] = r2d2_datastore

        # Run through all files to fetch
        # ------------------------------
        number_of_workers = 10
        self.logger.info(f'Fetching observations in parallel with {number_of_workers} workers')
        with ThreadPoolExecutor(max_workers=number_of_workers) as executor:
            list(executor.map(run_r2d2_fetch, r2d2_fetch_dicts))

        # Iterate through observation files to read and combine
        # -----------------------------------------------------
        for observation in observations:

            observation_dict = observation_dicts[observation]

            # Fetch observation files
            # -----------------------
            combine_input_files = []

            obsfile_template = observation_dict['obs space']['obsdatain']['engine']['obsfile']
            obs_file_extension = os.path.splitext(obsfile_template)[1].lstrip('.')
            # Use the same per-observation sub-window list that was used to fetch.
            this_obs_list = obs_time_lists.get(observation, obs_list_dto)
            for obs_num, obs_time in enumerate(this_obs_list):
                target_file = os.path.join(
                    self.cycle_dir(), f'{observation}.{obs_num}.{obs_file_extension}'
                )
                combine_input_files.append(target_file)

            # Check how many of the combine_input_files exist in the cycle directory.
            # If all of them are missing proceed without creating an observation input
            # file since bias correction files still need to be propagated to the next cycle
            # for cycling VarBC.
            # -----------------------------------------------------------------------
            if not any([os.path.exists(f) for f in combine_input_files]):
                self.logger.info(f'None of the {observation} files exist for this cycle!')
            else:
                jedi_obs_file = observation_dict['obs space']['obsdatain']['engine']['obsfile']
                self.logger.info(f'Processing observation file {jedi_obs_file}')
                # If this_obs_list has one member, then just rename the file
                # ---------------------------------------------------------
                if len(this_obs_list) == 1:
                    os.rename(combine_input_files[0], jedi_obs_file)
                else:
                    self.read_and_combine(combine_input_files, jedi_obs_file)
                # Change permission
                os.chmod(jedi_obs_file, 0o644)

    # ----------------------------------------------------------------------------------------------

    def get_tlapse_files(self, observation_dict: dict) -> Iterator[int | None]:

        # Function to locate instances of tlapse in the obs operator config

        hash = observation_dict
        if 'obs bias' not in hash:
            return

        hash = hash['obs bias']
        if 'variational bc' not in hash:
            return

        hash = hash['variational bc']
        if 'predictors' not in hash:
            return

        predictors = hash['predictors']
        for p in predictors:
            if 'tlapse' in p:
                yield p['tlapse']

        return
    # ----------------------------------------------------------------------------------------------

    def previous_cycle_bias(self,
                            target_file: str,
                            window_length: str
                            ) -> str:

        # This requires two modifications, one in the directory and one in the filename.
        # Start with the changing the bias filename
        # -----------------------------------------------------------------
        bias_file = os.path.basename(target_file)

        # Get the date bit from the target file
        bias_path = os.path.dirname(target_file)
        dt_str = bias_path.split('/')[-2]

        # Get the previous cycle datetime string and replace it in the bias path
        previous_cycle_dto = self.cycle_time_dto() - isodate.parse_duration(window_length)
        previous_cycle_dt_str = previous_cycle_dto.strftime(datetime_formats['directory_format'])

        bias_path = bias_path.replace(dt_str, previous_cycle_dt_str)

        # Combine the new bias path and the file name
        # ---------------------------------------------
        new_target_file = os.path.join(bias_path, bias_file)

        return new_target_file

    # ----------------------------------------------------------------------------------------------

    # Read and combine variable data from multiple files
    # --------------------------------------------------

    def create_obs_time_list(
        self,
        obs_times: list,
        window_begin_dto: dt,
        window_end_dto: dt
    ) -> list:

        day_before_dto = window_begin_dto - timedelta(days=1)
        day_after_dto = window_end_dto + timedelta(days=1)

        # Create a full list of all the observation times that starts from day_before_dto
        # and ends at day_after_dto using obs_times
        # -----------------------------------------------------------------------
        obs_time_list = []

        current_date = day_before_dto
        while current_date <= day_after_dto:
            for hour in obs_times:
                # create a datetime object for the current date and hour
                dt = current_date.replace(hour=int(hour[1:]))
                # add the datetime object to the list
                obs_time_list.append(dt)
            current_date += timedelta(days=1)

        # Within obs_time_list, subset the list starting from the first time right before
        # window_begin_dto and ending just after window_end_dto
        # -----------------------------------------------------------------------
        # find the latest datetime in obs_time_list that is less than or equal to window_begin_dto
        start_date = max(dt for dt in obs_time_list if dt <= window_begin_dto)

        # find the earliest datetime in obs_time_list that is greater or equal to window_end_dto
        end_date = min(dt for dt in obs_time_list if dt >= window_end_dto)

        # create a list from obs_time_list that falls between start date and end date
        # Note 1: Making end_date inclusive inflates the number of observations
        # sent to JEDI unnecessarily.
        # Note 2: this assumes that the list is sorted
        # -----------------------------------------------------------------------
        subset_list = [dt for dt in obs_time_list if start_date <= dt < end_date]

        return subset_list

    # ----------------------------------------------------------------------------------------------

    # ----------------------------------------------------------------------------------------------

    def get_external_s3_config(self, observation: str) -> dict | None:
        """Return the public-S3 fetch config for an observation, or None.

        Looks for ``fetch_observations_s3/<observation>.yaml`` in the experiment's
        ``configuration/jedi/interfaces/<model>/`` directory. When present, this
        observation is fetched directly from a public S3 bucket into the cycle
        directory instead of from R2D2 (no datastore copy).

        Each registry file describes a single file per sub-window via ``s3_key_template``.
        Observations published as several files (e.g. WOD splits temperature and salinity
        into separate IODA files) get one registry file each.
        """
        config_path = os.path.join(
            self.experiment_path(),
            'configuration', 'jedi', 'interfaces',
            self.get_model(),
            'fetch_observations_s3',
            f'{observation}.yaml')

        if not os.path.exists(config_path):
            return None

        with open(config_path, 'r') as fh:
            config = yaml.safe_load(fh)

        # Minimal validation of the required keys.
        if 's3_bucket' not in config:
            self.logger.abort(f"'s3_bucket' missing from {config_path}")

        if 's3_key_template' not in config:
            self.logger.abort(f"'s3_key_template' missing from {config_path}")

        return config

    # ----------------------------------------------------------------------------------------------

    # Get the target data from the netcdf file
    # ----------------------------------------
    def get_data(self, input_file: str, group: str, var_name: str) -> object:
        import netCDF4 as nc
        with nc.Dataset(input_file, 'r') as ds:
            return ds[group][var_name][:]

    # ----------------------------------------------------------------------------------------------

    def _compute_dedup_indices(self, input_datasets: list) -> np.ndarray:
        """Return sorted indices selecting the first occurrence of each unique observation.

        Identity key: (lat, lon, dateTime) always; depth added when present in MetaData.
        Tolerances are applied by rounding before hashing so comparison is O(N log N).
        """
        lats, lons, times, depths = [], [], [], []
        has_depth = any(
            'depth' in ds['MetaData'].variables
            for ds in input_datasets if 'MetaData' in ds.groups
        )

        for ds in input_datasets:
            meta = ds['MetaData']
            n = ds.dimensions['Location'].size
            lats.append(np.ma.filled(meta['latitude'][:], np.nan))
            lons.append(np.ma.filled(meta['longitude'][:], np.nan))
            times.append(np.ma.filled(meta['dateTime'][:], 0))
            if has_depth:
                if 'depth' in meta.variables:
                    depths.append(np.ma.filled(meta['depth'][:], np.nan))
                else:
                    depths.append(np.zeros(n, dtype=np.float32))

        lat_all = np.concatenate(lats)
        lon_all = np.concatenate(lons)
        time_all = np.concatenate(times)

        # Guard: never let masked/NaN coords collapse onto the same int64 sentinel.
        invalid = np.isnan(lat_all) | np.isnan(lon_all)

        lat_key = np.round(lat_all / _DEDUP_TOL_LATLON).astype(np.int64)
        lon_key = np.round(lon_all / _DEDUP_TOL_LATLON).astype(np.int64)
        time_key = (time_all // _DEDUP_TOL_TIME_S).astype(np.int64)

        if invalid.any():
            self.logger.info(
                f"Deduplication: {invalid.sum()} locations have missing lat/lon; "
                "forcing unique keys so they are never merged."
            )
            bad_idx = np.flatnonzero(invalid)
            lat_key[bad_idx] = -(np.arange(bad_idx.size) + 1)  # distinct negative sentinels

        cols = [lat_key, lon_key, time_key]
        if has_depth:
            depth_all = np.concatenate(depths)
            depth_filled = np.nan_to_num(depth_all, nan=0.0)
            depth_key = np.round(depth_filled / _DEDUP_TOL_DEPTH_M).astype(np.int64)
            cols.append(depth_key)

        keys = np.stack(cols, axis=1)
        row_view = np.ascontiguousarray(keys).view(
            np.dtype((np.void, keys.dtype.itemsize * keys.shape[1]))
        ).ravel()

        _, unique_idx = np.unique(row_view, return_index=True)
        unique_idx.sort()   # preserve chronological / file order
        return unique_idx

    # ----------------------------------------------------------------------------------------------

    def read_and_combine(self, input_filenames: list, output_filename: str) -> None:
        '''
        Combines multiple IODA v3 netcdf input files into a single output.

        The total Location dimension size is computed up front by summing across all
        valid (non-empty) input files. All other dimensions (e.g. Channel) are taken
        from the reference file unchanged.

        All input files are opened once and kept open for the duration of the combine
        to avoid the overhead of repeated per-variable file opens.

        Compression settings (zlib, complevel, shuffle) are copied from each source
        variable so the output file size remains comparable to the inputs rather than
        expanding to the uncompressed data size.

        Variable names are collected across all input files, not just the first. When
        a file lacks a variable present in other files (e.g. salinity absent from
        temperature-only insitu files), a fully-masked array sized to that file's
        Location dimension is substituted so the concatenation shape stays consistent.

        Channel-dimensioned variables are identical across files and are written once
        from the first file that contains them.
        '''

        # Create a new file for writing, remove the file if it already exists
        # --------------------------------------------------------------------------
        self.logger.info(f"Creating file {output_filename}")
        if os.path.exists(output_filename):
            os.remove(output_filename)

        import netCDF4 as nc

        # Reduce the list of input files to only those that exist
        # -------------------------------------------------------------
        existing_files = [f for f in input_filenames if os.path.exists(f)]

        # Remove empty files from input_filenames
        # -------------------------------------------------------------
        valid_files = []
        empty_template = None

        for fname in existing_files:
            try:
                with nc.Dataset(fname, 'r') as ds:
                    if 'Location' in ds.dimensions and ds.dimensions['Location'].size > 0:
                        valid_files.append(fname)
                    else:
                        empty_template = fname
            except OSError:
                continue

        if not valid_files:
            shutil.copyfile(empty_template, output_filename)
            return

        # Calculate total Location dimension and other dimensions across all files
        # -------------------------------------------------------------------------
        out_dim_size = {'Location': 0}
        for fname in valid_files:
            with nc.Dataset(fname, 'r') as ds:
                for dim_name, dim in ds.dimensions.items():
                    if dim_name == 'Location':
                        out_dim_size[dim_name] += dim.size
                    else:
                        out_dim_size[dim_name] = dim.size

        self.logger.info(f"Combining {len(valid_files)} files into {output_filename}")

        # Open all input datasets once to avoid repeated per-variable file opens
        # -----------------------------------------------------------------------
        input_datasets = [nc.Dataset(f, 'r') for f in valid_files]
        try:
            # Compute deduplication mask once across all files (MetaData coords only)
            unique_idx = self._compute_dedup_indices(input_datasets)
            n_total = out_dim_size['Location']
            n_unique = len(unique_idx)
            if n_unique < n_total:
                self.logger.info(
                    f"Deduplication: {n_total} -> {n_unique} locations "
                    f"({n_total - n_unique} duplicates removed)"
                )
            out_dim_size['Location'] = n_unique

            with nc.Dataset(output_filename, 'w') as out_ds:

                ref_ds = input_datasets[0]

                # Create dimensions from the reference file
                for dim_name in ref_ds.dimensions:
                    out_ds.createDimension(dim_name, out_dim_size[dim_name])

                # Collect all group names across all files
                all_group_names = set()
                for ds in input_datasets:
                    all_group_names.update(ds.groups.keys())

                for group_name in all_group_names:
                    out_group = out_ds.createGroup(group_name)

                    # Collect all variable names across all files for this group
                    all_var_names = []
                    seen = set()
                    for ds in input_datasets:
                        if group_name in ds.groups:
                            for v in ds[group_name].variables:
                                if v not in seen:
                                    all_var_names.append(v)
                                    seen.add(v)

                    for var_name in all_var_names:

                        # Find the first file that has this variable to use as reference
                        ref_var = None
                        for ds in input_datasets:
                            if group_name in ds.groups and var_name in ds[group_name].variables:
                                ref_var = ds[group_name][var_name]
                                break
                        if ref_var is None:
                            continue

                        var_dims = ref_var.dimensions
                        is_channel_var = var_dims and var_dims[0] == 'Channel'

                        # Carry over compression settings from the source variable
                        filters = ref_var.filters()
                        zlib = filters.get('zlib', False)
                        complevel = filters.get('complevel', 4)
                        shuffle = filters.get('shuffle', True)

                        list_data = []
                        for i, ds in enumerate(input_datasets):
                            has_var = (group_name in ds.groups and
                                       var_name in ds[group_name].variables)
                            if is_channel_var:
                                # Channel data is identical across files; read once
                                if has_var:
                                    list_data.append(ds[group_name][var_name][:])
                                break
                            else:
                                if has_var:
                                    list_data.append(ds[group_name][var_name][:])
                                else:
                                    # Fill missing variable with masked values
                                    loc_size = ds.dimensions['Location'].size
                                    shape = (loc_size,) + ref_var.shape[1:]
                                    list_data.append(
                                        np.ma.masked_all(shape, dtype=ref_var.dtype)
                                    )

                        if not list_data:
                            continue

                        variable_data = np.ma.concatenate(list_data, axis=0)
                        if not is_channel_var:
                            variable_data = variable_data[unique_idx]

                        # Preserve fill value when present
                        create_kwargs = {}
                        if '_FillValue' in ref_var.ncattrs():
                            create_kwargs['fill_value'] = ref_var.getncattr('_FillValue')
                        if zlib:
                            create_kwargs.update(
                                {'zlib': True, 'complevel': complevel, 'shuffle': shuffle}
                            )

                        subset_var = out_group.createVariable(
                            var_name, variable_data.dtype, var_dims, **create_kwargs
                        )
                        for attr_name in ref_var.ncattrs():
                            if attr_name == '_FillValue':
                                continue
                            subset_var.setncattr(attr_name, ref_var.getncattr(attr_name))

                        subset_var[:] = variable_data

        finally:
            for ds in input_datasets:
                ds.close()
# ----------------------------------------------------------------------------------------------
