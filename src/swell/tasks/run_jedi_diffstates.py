# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------


import os
from ruamel.yaml import YAML

from swell.tasks.base.task_base import taskBase
from swell.utilities.run_jedi_executables import run_executable
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
import swell.configuration.question_defaults as qd

# --------------------------------------------------------------------------------------------------

task_name = 'RunJediDiffstates'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True
        self.slurm = {}
        self.questions = [
            qd.npx_proc(),
            qd.npy_proc(),
            qd.npx(),
            qd.npy(),
            qd.horizontal_resolution(),
            qd.vertical_resolution(),
            qd.window_length(),
            qd.window_type(),
            qd.analysis_variables(),
            qd.diffstates_spec(),
            qd.generate_yaml_and_exit(),
            qd.jedi_forecast_model(),
            qd.comparison_log_type('diffstates'),
            qd.observations(),
            qd.mock_experiment()
        ]

# --------------------------------------------------------------------------------------------------


class RunJediDiffstates(taskBase):

    # ----------------------------------------------------------------------------------------------

    def execute(self) -> None:

        # Jedi application name
        # ---------------------
        jedi_application = 'diffstates'

        # Parse configuration
        # -------------------
        jedi_forecast_model = self.config.jedi_forecast_model(None)
        generate_yaml_and_exit = self.config.generate_yaml_and_exit(False)
        npx_proc = self.config.npx_proc(None)
        npy_proc = self.config.npy_proc(None)
        observations = self.config.observations()

        # Compute data assimilation window parameters
        window_type = self.config.window_type()
        window_length = self.config.window_length()
        local_background_time = self.da_window_params.local_background_time(window_length,
                                                                            window_type)
        local_background_time_iso = self.da_window_params.local_background_time_iso(window_length,
                                                                                    window_type)
        window_begin_iso = self.da_window_params.window_begin_iso(window_length)
        window_end_iso = self.da_window_params.window_end_iso(window_length)

        # Set the observing system records path
        self.jedi_rendering.set_obs_records_path(self.config.observing_system_records_path(None))

        # Populate jedi interface templates dictionary
        # --------------------------------------------
        self.jedi_rendering.add_key('window_begin_iso', window_begin_iso)
        self.jedi_rendering.add_key('window_end_iso', window_end_iso)
        self.jedi_rendering.add_key('window_length', window_length)
        self.jedi_rendering.add_key('analysis_variables', self.config.analysis_variables())

        # Background
        self.jedi_rendering.add_key('horizontal_resolution', self.config.horizontal_resolution())
        self.jedi_rendering.add_key('local_background_time', local_background_time)
        self.jedi_rendering.add_key('local_background_time_iso', local_background_time_iso)

        # Geometry
        self.jedi_rendering.add_key('vertical_resolution', self.config.vertical_resolution())
        self.jedi_rendering.add_key('npx_proc', npx_proc)
        self.jedi_rendering.add_key('npy_proc', npy_proc)

        # Diffstates
        spec_dict = self.config.diffstates_spec()
        self.jedi_rendering.add_key('diffstates_spec', spec_dict)
        self.logger.info(f'diffstates = {spec_dict}')

        # Needed for localization templating
        self.jedi_rendering.add_key('suite_to_run', self.config.suite_to_run())
        check_for_obs = self.config.check_for_obs(True)

        # Add placeholder names if mock experiment
        # ----------------------------------------
        if self.config.mock_experiment(False):
            self.jedi_rendering.add_key('experiment_root', 'experiment_root')
            self.jedi_rendering.add_key('experiment_id', 'experiment_id')
            self.jedi_rendering.add_key('cycle_dir', 'cycle_dir')

        state_type = spec_dict.get('state_type')
        self.jedi_rendering.add_key('diffstates_spec_statetype', state_type)

        # loop output grid_type:
        grid_type = spec_dict['state_diff'].get('grid_type')
        self.logger.info(f'grid_type = {grid_type}')

        if grid_type is None:
            grid_type = ['latlon']

        for output_grid in grid_type:

            self.jedi_rendering.add_key('diffstates_spec_gridtype', output_grid)

            # Jedi configuration file
            # -----------------------
            jedi_config_file = os.path.join(
                self.cycle_dir(), f'jedi_{jedi_application}_output_{output_grid}_config.yaml')

            # Output log file
            # ---------------
            output_log_file = os.path.join(self.cycle_dir(),
                                           f'jedi_{jedi_application}_output_{output_grid}.log')

            # Open the JEDI config file and fill templates
            # --------------------------------------------
            jedi_config_dict = self.jedi_rendering.render_oops_file(f'{jedi_application}',
                                                                    window_type,
                                                                    jedi_forecast_model,
                                                                    observations=observations,
                                                                    check_for_obs=check_for_obs)
            yaml = YAML()
            yaml.default_flow_style = False

            # Write the expanded dictionary to YAML file
            # ------------------------------------------
            with open(jedi_config_file, 'w') as jedi_config_file_open:
                yaml.dump(jedi_config_dict, jedi_config_file_open)

            # Get the JEDI interface metadata
            # -------------------------------
            model_component_meta = self.jedi_rendering.render_interface_meta()

            # Compute number of processors
            # ----------------------------
            np = eval(str(model_component_meta['total_processors']))

            # Jedi executable name
            # --------------------
            jedi_executable = model_component_meta['executables'][f'{jedi_application}']
            jedi_executable_path = os.path.join(self.experiment_path(),
                                                'jedi_bundle', 'build', 'bin', jedi_executable)

            # Run the JEDI executable
            # -----------------------
            if not generate_yaml_and_exit:
                self.logger.info('Running '+jedi_executable_path+' with '+str(np)+' processors.')
                run_executable(self.logger, self.cycle_dir(), np, jedi_executable_path,
                               jedi_config_file, output_log_file)
            else:
                self.logger.info('YAML generated, now exiting.')

# --------------------------------------------------------------------------------------------------
