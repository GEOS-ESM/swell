# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.

"""
Task for R2D2 v3 Observation Ingestion

Ingests model observations to R2D2.
"""

import glob
import os
import yaml
from datetime import datetime

from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
import swell.configuration.question_defaults as qd
from swell.utilities.r2d2_utils import load_r2d2_credentials
from swell.utilities.observations import get_ioda_names_list, get_provider_for_observation

# --------------------------------------------------------------------------------------------------

task_name = 'IngestObs'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True
        self.questions = [
            qd.dry_run(),
            qd.obs_to_ingest(),
            qd.window_length(),
            qd.store_as_symlink(),
            qd.observation_providers(),
            # qd.window_offset(),
        ]

# --------------------------------------------------------------------------------------------------


class IngestObs(taskBase):
    """Ingest observation files into R2D2 v3.

    This task reads a list of observation types from the experiment configuration
    (``obs_to_ingest``), looks up per-observation metadata from YAML files in the
    experiment's ``configuration/jedi/interfaces/<model-name>/ingest_observations/``
    directory, resolves file paths for the current cycle time, and stores them
    in R2D2.

    The observation YAML files are copied from the swell source code to the
    experiment directory during ``swell create``. Users should modify these files
    in their experiment directory to change file paths or acquisition methods
    without touching the source code.

    The task can run in a "dry run" mode where it only logs which files it would
    ingest, without calling ``r2d2.store``.

    Args:
        config: Inherited from ``taskBase``. Provides task configuration
            including:

            - ``obs_name``: Set by cylc using the `-a` cli flag based on ``obs_to_ingest``,
              a list of observation names to ingest (e.g. ``['adt_cryosat2n']``).
            - ``window_length``: Length of the DA window as an ISO-8601 duration
              (e.g. ``"PT6H"``).
            - ``dry_run``: If ``True``, only log which files would be ingested.

    Example:
        In a Cylc suite:

        ```bash
        swell task IngestObs experiment.yaml -d 2021-07-02T06:00:00Z -m geos_marine -a tempo_no2_tropo
        ```

        With an ``experiment.yaml`` snippet:

        ```yaml
        obs_to_ingest: ['adt_cryosat2n']
        dry_run: true
        ```
    """  # noqa

    def execute(self) -> None:

        # Load R2D2 credentials
        # ---------------------
        load_r2d2_credentials(
            self.logger,
            self.platform(),
            r2d2_server=self.config.r2d2_server(default=None),
        )

        r2d2_datastore = self.config.r2d2_datastore(default=None)

        # Get name of observation to ingest (strings)
        obs_name = self.get_parameter()

        # Read observation ioda names (for provider lookup)
        self.ioda_names_list = get_ioda_names_list()

        # Per-observation provider overrides from the experiment configuration.
        # Values here take precedence over the defaults in
        # observation_ioda_names.yaml.
        self.observation_providers = self.config.observation_providers(default={})

        # Get window parameters
        window_length = self.config.window_length()

        # Beginning of the DA window
        window_start = self.da_window_params.window_begin_iso(window_length)

        # Used for file path construction
        cycle_time = self.cycle_time()

        # Check for dry-run mode (default True for safety)
        dry_run = self.config.dry_run(True)

        if dry_run:
            self.logger.info(
                "DRY RUN MODE - No files will be ingested to R2D2")

        store_as_symlink = self.config.store_as_symlink(False)

        self.logger.info(f"Preparing to ingest: {obs_name}")

        # Locate the configuration file from the experiment directory.
        # Look in the experiment directory for the configuration file.
        config_path = os.path.join(
            self.experiment_path(),
            'configuration',
            'jedi',
            'interfaces',
            self.get_model(),
            'ingest_observations',
            f'{obs_name}.yaml')

        if not os.path.exists(config_path):
            self.logger.abort(
                f"Config file not found for {obs_name} at {config_path}")

        # Load the YAML config
        with open(config_path, 'r') as f:
            obs_config = yaml.safe_load(f)

        # Ingest
        ingested, failed = self.process_obs_config(
            obs_config, obs_name, cycle_time, window_start, window_length, dry_run,
            r2d2_datastore, store_as_symlink)

        # Summary
        self.logger.info("INGESTION SUMMARY")
        if not ingested and not failed:
            self.logger.info(f"Nothing to ingest: {obs_name}")
        elif dry_run:
            if failed:
                self.logger.abort(f"Would fail: {obs_name}")
            self.logger.info(f"Would ingest: {obs_name}")
        else:
            if failed:
                self.logger.abort(f"Failed: {obs_name}")
            self.logger.info(f"Successfully ingested: {obs_name}")

    def process_obs_config(
        self,
        config: dict,
        obs_name: str,
        cycle_time: str,
        window_start: str,
        window_length: str,
        dry_run: bool,
        r2d2_datastore: str | None = None,
        store_as_symlink: bool = False,
    ) -> tuple[list[str], list[tuple[str, str]]]:

        import r2d2
        import requests

        """Process a single observation configuration file."""
        ingested = []
        failed = []

        provider = get_provider_for_observation(
            obs_name, self.ioda_names_list, self.logger,
            provider_overrides=self.observation_providers)

        acquisition_method = config.get('acquisition_method')  # 'cp', 's3', or 'local'

        dt = datetime.strptime(cycle_time, "%Y-%m-%dT%H:%M:%SZ")

        if acquisition_method == 'local':
            # File was produced locally for this cycle (e.g. by ConvertObsToIoda).
            # 'source' is a path relative to cycle_dir using strftime placeholders.
            source = config.get('source')
            if not source:
                msg = f"No 'source' key in {obs_name}.yaml for acquisition_method 'local'."
                self.logger.error(msg)
                raise ValueError(msg)
            target_file = os.path.join(self.cycle_dir(), dt.strftime(source))
            if not os.path.exists(target_file):
                # ConvertObsToIoda writes no file when there are no observations in the
                # window (and aborts itself on real converter errors), so a missing local
                # file means there is nothing to ingest for this cycle, not a failure.
                self.logger.warning(f"Local file not found: {target_file}. No observations "
                                    f"for {obs_name} in this window, nothing to ingest.")
                return ingested, failed

        else:
            # Remote/static path: 'cp_source' or 's3_source' with Skylab-style placeholders.
            source_pattern = config.get(f'{acquisition_method}_source')
            if not source_pattern:
                msg = (
                    f"No source pattern found for method '{acquisition_method}' in "
                    f"{obs_name}.yaml (expected key '{acquisition_method}_source')."
                )
                self.logger.error(msg)
                raise ValueError(msg)

            final_pattern = source_pattern.replace('YYYYMMDDHH', '%Y%m%d%H') \
                                          .replace('YYYY', '%Y') \
                                          .replace('MM', '%m') \
                                          .replace('DD', '%d') \
                                          .replace('HH', '%H')
            files_found = glob.glob(dt.strftime(final_pattern))
            if not files_found:
                self.logger.warning(f"No files matched pattern: {dt.strftime(final_pattern)}")
                return ingested, [(obs_name, "No files found")]
            target_file = files_found[0]

        if dry_run:
            self.logger.info(f"  [DRY RUN] Would ingest:")
            self.logger.info(f"    Obs Name: {obs_name}")
            self.logger.info(f"    Provider: {provider}")
            self.logger.info(f"    Method: {acquisition_method}")
            self.logger.info(f"    Source: {target_file}")
            ingested.append(target_file)
        else:
            try:
                # Store to R2D2
                store_kwargs = dict(
                    item='observation',
                    provider=provider,
                    observation_type=obs_name,
                    file_extension=os.path.splitext(
                        target_file)[1][1:],  # e.g. '.nc4'
                    window_start=window_start,
                    window_length=window_length,
                    source_file=target_file,
                    store_as_symlink=store_as_symlink,
                )
                if r2d2_datastore:
                    store_kwargs['data_store'] = r2d2_datastore
                r2d2.store(**store_kwargs)
            except (ValueError, KeyError, FileNotFoundError,
                    OSError, requests.RequestException) as e:
                self.logger.error(f"Failed to ingest {obs_name}: {e}")
                failed.append((obs_name, str(e)))
            else:
                ingested.append(target_file)
                self.logger.info(f"Successfully ingested {obs_name}")

        return ingested, failed
