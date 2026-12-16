# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.

# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------

import fnmatch
import isodate
import os
import shutil
from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
import swell.configuration.question_defaults as qd
from swell.utilities.datetime_util import datetime_formats
from datetime import datetime as dt
import glob

# --------------------------------------------------------------------------------------------------

task_name = 'CleanCycle'

# Files kept in the forecast scratch directory until the next cycle's CleanCycle runs. The
# checkpoints may be referenced by R2D2 symlinks (SaveRestartCf) and are fetched by the next
# cycle's GetRestartCf.
SCRATCH_FILES_TO_KEEP = ['*_checkpoint.*']

# Model logs moved from scratch to the cycle directory before scratch is pruned/removed
# (CFv2_gcm_* is written by RunForecast in the 3dvar_cf_cycle suite)
SCRATCH_LOGS_TO_KEEP = ['CFv2_gcm_*']


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True
        self.questions = [
            qd.clean_patterns(),
            qd.window_length()
        ]


clean_cycle_skipped = 'CleanCycleSkipped'


@task_attributes.register(clean_cycle_skipped)
class CleanCycleSkipped(TaskSetup):
    def set_defaults(self):
        self.base_name = 'CleanCycle-SKIPPED'
        self.script = """touch {{experiment_root}}/{{experiment_id}}/run/${datetime:0:-1}00Z/{{model_component}}/__CLEAN_SKIPPED__
cylc set $CYLC_WORKFLOW_ID//$datetime/CleanCycle-{{model_component}} --out skip"""  # noqa
        self.is_cycling = True
        self.model_dep = True

# --------------------------------------------------------------------------------------------------


class CleanCycle(taskBase):

    """Cleans current cycle based on list defined in the configuration file

       Parameters
       ----------
         All inputs are extracted from the JEDI experiment file configuration.
         See the taskBase constructor for more information.

    """

    def execute(self) -> None:

        # Parse config
        clean_patterns = self.config.clean_patterns(None)

        # If no cleaning requested then exit
        if clean_patterns is None:
            return

        # Move to the cycle directory
        os.chdir(self.cycle_dir())

        # Remove all specified files
        for pattern in clean_patterns:

            # ---------------------------
            # Perform some safety checks:
            # ---------------------------

            # 1. Check that path is not absolute. Things can only be deleted relative to the cycle
            #    directory.
            if os.path.isabs(pattern):
                self.logger.abort(f'Absolute paths are forbidden. Offending entry: {pattern}')

            # 2. Check that the pattern does not begin with a / or ./
            if pattern[0] == '/' or pattern[0] == '.':
                self.logger.abort(f'Patterns beginning with \'/\' or \'.\' are forbidden. '
                                  f'Offending entry: {pattern}')

            # 3. Check that the pattern is not a blanket removal of all files
            if any(ele == '*' for ele in os.path.split(pattern)):
                self.logger.abort(f'Deleting all files from any directory is forbidden. Offending '
                                  f'entry: {pattern}')

            # ---------------------------
            # ---------------------------

            # Assemble list of files to remove
            items_to_remove = glob.glob(pattern)

            # Loop over files and remove
            for item_to_remove in items_to_remove:

                # Print info about what will be removed
                self.logger.info(f'Removing item {item_to_remove}')

                # Only allow removing of empty directories
                if os.path.isdir(item_to_remove):

                    if len(os.listdir(item_to_remove)) == 0:
                        os.rmdir(item_to_remove)
                    else:
                        self.logger.info(f'Trying to remove directory {item_to_remove} but code '
                                         f'can only remove empty directories. Reorder removal '
                                         f'to empty directory first.')

                else:

                    os.remove(item_to_remove)

        # Clean the previous cycle's scratch directory now that this cycle has retrieved
        # any restart/checkpoint files it needed (which may have been symlinked from there)
        # Note: window_length must be in the task questions above, otherwise the config getter
        # silently returns the default (None) and this cleanup never runs.
        window_length = self.config.window_length(None)

        if window_length is None:
            self.logger.info('window_length not set; skipping previous cycle scratch cleanup.')
        elif self.cycle_time_dto() != self.start_cycle_point_dto():
            prev_cycle_time = self.cycle_time_dto() - isodate.parse_duration(window_length)
            prev_scratch_dir = os.path.join(
                self.experiment_path(), 'run',
                prev_cycle_time.strftime(datetime_formats['directory_format']),
                self.__model__, 'scratch'
            )
            if os.path.isdir(prev_scratch_dir):
                self.logger.info(f'Removing previous cycle scratch directory: {prev_scratch_dir}')
                shutil.rmtree(prev_scratch_dir)

        # Prune the current cycle's scratch directory (forecast run directory). By the time this
        # task runs, the forecast is done and its outputs have been saved to R2D2. Only the
        # checkpoint files must survive until the next cycle: SaveRestartCf may have stored them
        # in R2D2 as symlinks pointing here, and the next cycle's GetRestartCf fetches them.
        # They are removed by the next cycle's CleanCycle (previous-scratch cleanup above).
        curr_scratch_dir = os.path.join(self.cycle_dir(), 'scratch')
        if os.path.isdir(curr_scratch_dir):
            is_last_cycle = self.cycle_time_dto() == self.final_cycle_point_dto()
            self.prune_scratch(curr_scratch_dir, keep_checkpoints=not is_last_cycle)

        # Have date information for the cycle done file
        time_short = dt.today().strftime(datetime_formats['directory_format'])

        # Save cycle_done file to cycle_dir, add date and time information
        with open(os.path.join(self.cycle_dir(), f'cycle_done_{time_short}'), 'w') as file:
            file.write(f"cycle complete at {dt.today().strftime(datetime_formats['iso_format'])}")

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
