# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------


import isodate
import os

import swell.configuration.question_defaults as qd
from swell.configuration.jedi.interfaces.geos_cf.model.r2d2 import r2d2
from swell.configuration.jedi.interfaces.geos_cf.model.shared import forecast_filename
from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
from swell.utilities.r2d2_utils import load_r2d2_credentials


# --------------------------------------------------------------------------------------------------

task_name = 'SaveForecastCf'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True
        self.questions = [
            qd.additional_forecast_collections(),
            qd.forecast_length(),
            qd.forecast_output_frequency(),
            qd.horizontal_resolution(),
            qd.window_length(),
        ]

# --------------------------------------------------------------------------------------------------


class SaveForecastCf(taskBase):

    def execute(self) -> None:

        """Store forecast files produced by the forecast task in R2D2

           Parameters
           ----------
             All inputs are extracted from the JEDI experiment file configuration.
             See the taskBase constructor for more information.
        """

        # Load R2D2 credentials, honoring any explicit r2d2_server selection
        from r2d2 import store
        r2d2_server = self.config.r2d2_server(default=None)
        load_r2d2_credentials(self.logger, self.platform(), r2d2_server=r2d2_server)

        # Parse config
        # ------------
        window_length = self.config.window_length()
        forecast_length = self.config.forecast_length()
        forecast_output_frequency = self.config.forecast_output_frequency()
        resolution = self.config.horizontal_resolution()
        additional_forecast_collections = self.config.additional_forecast_collections()
        expid = self.config.r2d2_experiment_id()
        self.jedi_rendering.add_key('horizontal_resolution', resolution)
        self.jedi_rendering.add_key(
            'additional_forecast_collections', additional_forecast_collections)
        fc_store_list = r2d2(self.jedi_rendering.__template_dict__)['store']['fc']

        cycle_dir = self.cycle_dir()
        scratch_dir = os.path.join(cycle_dir, 'scratch')

        # Forecast starts at window begin
        # --------------------------------
        forecast_start = self.da_window_params.window_begin(window_length, dto=True)

        # Build list of forecast steps at PT1H frequency up to forecast_length
        # ----------------------------------------------------------------------
        forecast_length_dur = isodate.parse_duration(forecast_length)
        forecast_frequency_dur = isodate.parse_duration(forecast_output_frequency)

        step_dur = forecast_frequency_dur

        while step_dur <= forecast_length_dur:
            step = isodate.duration_isoformat(step_dur)

            file_time = forecast_start + step_dur

            for fc_store in fc_store_list:
                fname = forecast_filename(file_time, resolution, additional_forecast_collections,
                                          fc_store['file_type'])
                source_file = os.path.join(scratch_dir, fname)
                if not os.path.isfile(source_file):
                    self.logger.abort(f'Expected forecast file not found: {source_file}')

                self.logger.info(f'Storing {fname} at step {step}')

                store(
                    model=fc_store['r2d2_model'],
                    item='forecast',
                    step=step,
                    experiment=expid,
                    resolution=resolution,
                    date=forecast_start.strftime('%Y%m%dT%H%M%S%z'),
                    source_file=source_file,
                    file_extension='nc',
                    file_type=fc_store['file_type'],
                    store_as_symlink=False,
                )
            step_dur += forecast_frequency_dur
