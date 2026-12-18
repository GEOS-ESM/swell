# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------

import os
import shutil
from ruamel.yaml import YAML
import random
from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
import swell.configuration.question_defaults as qd
from swell.utilities.run_jedi_executables import run_executable

# --------------------------------------------------------------------------------------------------

task_name = 'RunJediObsfiltersExecutable'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.script = ("swell task RunJediObsfiltersExecutable $config"
                       " -d $datetime -m {model}")
        self.is_cycling = True
        self.model_dep = True
        self.task_time_limit = True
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
            qd.background_time_offset(),
            qd.crtm_coeff_dir(),
            qd.observations(),
            qd.observing_system_records_path(),
            qd.background_frequency(),
            qd.generate_yaml_and_exit(),
            qd.jedi_forecast_model(),
            qd.observing_system_records_path(),
            qd.total_processors(),
            qd.obs_thinning_rej_fraction(),
            qd.comparison_log_type('obsfilters'),
            qd.mock_experiment()
        ]

# --------------------------------------------------------------------------------------------------


class RunJediObsfiltersExecutable(taskBase):

    # ----------------------------------------------------------------------------------------------

    def execute(self, ensemble_members: list | None = None) -> None:

        # skip this task if the model is not geos_atmosphere
        if self.get_model() != 'geos_atmosphere':
            self.logger.info('Skip RunJediObsfiltersExecutable task for non-geos_atmosphere model')
            return

        # Jedi application name
        # ---------------------
        jedi_application = 'obsfilters'

        # Parse configuration
        # -------------------
        window_type = self.config.window_type()
        window_length = self.config.window_length()
        background_time_offset = self.config.background_time_offset()
        jedi_forecast_model = self.config.jedi_forecast_model(None)
        generate_yaml_and_exit = self.config.generate_yaml_and_exit(False)
        obs_thinning_rej_fraction = self.config.obs_thinning_rej_fraction()
        observations = self.config.observations()

        # Set the observing system records path
        self.jedi_rendering.set_obs_records_path(self.config.observing_system_records_path(None))

        # Compute data assimilation window parameters
        # --------------------------------------------
        background_time = self.da_window_params.background_time(background_time_offset)
        local_background_time = self.da_window_params.local_background_time(window_length,
                                                                            window_type)
        local_background_time_iso = self.da_window_params.local_background_time_iso(window_length,
                                                                                    window_type)
        window_begin = self.da_window_params.window_begin(window_length)
        window_begin_iso = self.da_window_params.window_begin_iso(window_length)
        window_end_iso = self.da_window_params.window_end_iso(window_length)

        # Populate jedi interface templates dictionary
        # --------------------------------------------
        self.jedi_rendering.add_key('window_begin_iso', window_begin_iso)
        self.jedi_rendering.add_key('window_length', window_length)
        self.jedi_rendering.add_key('window_end_iso', window_end_iso)

        # Background
        # ----------
        self.jedi_rendering.add_key('horizontal_resolution', self.config.horizontal_resolution())
        self.jedi_rendering.add_key('local_background_time', local_background_time)
        self.jedi_rendering.add_key('local_background_time_iso', local_background_time_iso)

        # Geometry
        # --------
        self.jedi_rendering.add_key('vertical_resolution', self.config.vertical_resolution())
        self.jedi_rendering.add_key('npx_proc', self.config.npx_proc(None))
        self.jedi_rendering.add_key('npy_proc', self.config.npy_proc(None))
        self.jedi_rendering.add_key('total_processors', self.config.total_processors(None))

        # Observations
        # ------------
        self.jedi_rendering.add_key('background_time', background_time)
        self.jedi_rendering.add_key('crtm_coeff_dir', self.config.crtm_coeff_dir(None))
        self.jedi_rendering.add_key('window_begin', window_begin)

        # Needed for localization templating
        self.jedi_rendering.add_key('suite_to_run', self.config.suite_to_run())
        check_for_obs = self.config.check_for_obs(True)

        # Add placeholder names if mock experiment
        # ----------------------------------------
        if self.config.mock_experiment(False):
            self.jedi_rendering.add_key('experiment_root', 'experiment_root')
            self.jedi_rendering.add_key('experiment_id', 'experiment_id')
            self.jedi_rendering.add_key('cycle_dir', 'cycle_dir')

        # Model
        # -----
        if window_type == '4D':
            self.jedi_rendering.add_key('background_frequency', self.config.background_frequency())

        # Get the JEDI interface metadata
        # -------------------------------
        model_component_meta = self.jedi_rendering.render_interface_meta()

        # Run the JEDI executable
        # ---------------------------------------------------------------------------

        # Jedi configuration file
        # -----------------------
        jedi_config_file = os.path.join(self.cycle_dir(),
                                        f'jedi_{jedi_application}_config.yaml')

        # Output log file
        # ---------------
        output_log_file = os.path.join(self.cycle_dir(), f'jedi_{jedi_application}_log.log')

        # Open the JEDI config file and fill templates
        # --------------------------------------------
        jedi_config_dict = self.jedi_rendering.render_oops_file('qc_thinning', window_type,
                                                                jedi_forecast_model,
                                                                observations=observations,
                                                                check_for_obs=check_for_obs)

        # Include filter_thinning into {observations: obs space: obs filters:}
        # -------------------------------------------------------------------
        new_dict = {'observations': []}
        for observer in jedi_config_dict['observations']['observers']:
            obs_name = observer['obs space']['name']
            obsfile = observer['obs space']['obsdatain']['engine']['obsfile']
            sim_vars = observer['obs space']['simulated variables']
            elements = obsfile.split('/')
            filename = elements[-1]
            name, extension = os.path.splitext(filename)
            new_filename = f"{name}_orig{extension}"
            new_obsfile_in = '/'.join(elements[:-1])+'/'+new_filename
            shutil.move(obsfile, new_obsfile_in)
            obs_space = {'name': obs_name,
                         'obsdatain':
                         {'engine': {'type': 'H5File', 'obsfile': new_obsfile_in}},
                         'obsdataout': {'engine': {'type': 'H5File', 'obsfile': obsfile}},
                         'simulated variables': sim_vars}
            # Filter Thinning
            # ----------------------
            random.seed(42)
            x = random.randrange(0, 100)
            filter_thinning = [{'filter': 'Thinning', 'amount': obs_thinning_rej_fraction,
                                'random seed': x, 'member': 1,
                                'action': {'name': 'reduce obs space'}}]
            new_observer = {'obs space': obs_space,
                            'obs filters': filter_thinning,
                            'expectVariablesNotToExist': ['VariablesNotToExist']}
            new_dict['observations'].append(new_observer)
        del jedi_config_dict['observations']
        jedi_config_dict.update(new_dict)

        yaml = YAML()
        yaml.default_flow_style = False

        # Write the expanded dictionary to YAML file
        # ------------------------------------------
        with open(jedi_config_file, 'w') as jedi_config_file_open:
            yaml.dump(jedi_config_dict, jedi_config_file_open)

        # Jedi executable name
        # --------------------
        jedi_executable = \
            model_component_meta['executables'][f'{jedi_application}']
        jedi_executable_path = os.path.join(self.experiment_path(), 'jedi_bundle',
                                            'build', 'bin', jedi_executable)

        np = 1
        # Run the JEDI executable
        # -----------------------
        if not generate_yaml_and_exit:
            self.logger.info('Running '+jedi_executable_path+' with '+str(np)+' processors.')
            run_executable(self.logger, self.cycle_dir(), np, jedi_executable_path,
                           jedi_config_file, output_log_file)
        else:
            self.logger.info('YAML generated, now exiting.')
# --------------------------------------------------------------------------------------------------
