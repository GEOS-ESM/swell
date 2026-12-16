# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------

import fnmatch
import glob
import os
import shutil

import isodate

import swell.configuration.question_defaults as qd
from swell.tasks.base.task_attributes import task_attributes
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.clean_cycle import CleanCycle
from swell.utilities.datetime_util import datetime_formats

# --------------------------------------------------------------------------------------------------

task_name = 'CleanCycleCf'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        # Keep the generic cylc task name (CleanCycle-<model>) so the suite graph is shared with
        # the other suites; only the swell task executed differs (swell task CleanCycleCf ...)
        self.scheduling_name = 'CleanCycle-{model}'
        self.is_cycling = True
        self.model_dep = True
        self.questions = [
            qd.clean_patterns(),
            qd.window_length(),
        ]


# Files kept in the forecast scratch directory until the next cycle's CleanCycleCf runs. The
# checkpoints may be referenced by R2D2 symlinks (SaveRestartCf) and are fetched by the next
# cycle's GetRestartCf.
SCRATCH_FILES_TO_KEEP = ['*_checkpoint.*']

# Model logs moved from scratch to the cycle directory before scratch is pruned/removed
# (CFv2_gcm_* is written by RunForecast in the 3dvar_cf_cycle suite)
SCRATCH_LOGS_TO_KEEP = ['CFv2_gcm_*']

# --------------------------------------------------------------------------------------------------


class CleanCycleCf(CleanCycle):

    """GEOS-CF cycling version of CleanCycle.

       In addition to the generic cleaning (clean_patterns, cycle_done file), manages the GEOS-CF
       forecast scratch directory (<cycle_dir>/scratch, created by PrepForecastCf):

         - Current cycle: move model logs to the cycle directory, then delete everything except
           the checkpoint files (needed by the next cycle). On the final cycle, delete it all
           (SaveRestartCf stores the final restarts as real files).
         - Previous cycle: delete the remaining scratch directory, since this cycle's
           GetRestartCf has already fetched the checkpoints.
    """

    def execute(self) -> None:

        self.clean_previous_scratch()

        curr_scratch_dir = os.path.join(self.cycle_dir(), 'scratch')
        if os.path.isdir(curr_scratch_dir):
            is_last_cycle = self.cycle_time_dto() == self.final_cycle_point_dto()
            self.prune_scratch(curr_scratch_dir, keep_checkpoints=not is_last_cycle)

        # Generic cleaning
        super().execute()

    # ----------------------------------------------------------------------------------------------

    def clean_previous_scratch(self) -> None:

        if self.cycle_time_dto() == self.start_cycle_point_dto():
            return

        window_length = self.config.window_length()

        prev_cycle_time = self.cycle_time_dto() - isodate.parse_duration(window_length)
        prev_scratch_dir = os.path.join(
            self.experiment_path(), 'run',
            prev_cycle_time.strftime(datetime_formats['directory_format']),
            self.__model__, 'scratch'
        )
        if os.path.isdir(prev_scratch_dir):
            self.logger.info(f'Removing previous cycle scratch directory: {prev_scratch_dir}')
            shutil.rmtree(prev_scratch_dir)

    # ----------------------------------------------------------------------------------------------

    def prune_scratch(self, scratch_dir: str, keep_checkpoints: bool) -> None:

        # Model logs are small and useful for debugging, move them up to the cycle directory
        for pattern in SCRATCH_LOGS_TO_KEEP:
            for log_file in glob.glob(os.path.join(scratch_dir, pattern)):
                if os.path.isfile(log_file) and not os.path.islink(log_file):
                    self.logger.info(f'Moving {log_file} to {self.cycle_dir()}')
                    shutil.move(log_file, os.path.join(self.cycle_dir(),
                                                       os.path.basename(log_file)))

        if not keep_checkpoints:
            self.logger.info(f'Removing the last cycle scratch directory: {scratch_dir}')
            shutil.rmtree(scratch_dir)
            return

        self.logger.info(f'Pruning scratch directory, keeping only checkpoint files: {scratch_dir}')

        for entry in os.scandir(scratch_dir):
            if any(fnmatch.fnmatch(entry.name, p) for p in SCRATCH_FILES_TO_KEEP):
                continue
            # Remove symlinks without following them, real directories recursively
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)

# --------------------------------------------------------------------------------------------------
