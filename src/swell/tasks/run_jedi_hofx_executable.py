# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------


import glob
import os
from ruamel.yaml import YAML

from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
import swell.configuration.question_defaults as qd
from swell.utilities.run_jedi_executables import run_executable


# --------------------------------------------------------------------------------------------------

task_name = 'RunJediHofxExecutable'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True
        self.task_time_limit = 'PT40M'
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
            qd.marine_models(),
            qd.save_geovals(),
            qd.total_processors(),
            qd.comparison_log_type('ensemblehofx'),
            qd.check_for_obs(),
            qd.mock_experiment()
        ]

# --------------------------------------------------------------------------------------------------


class RunJediHofxExecutable(taskBase):

    # ----------------------------------------------------------------------------------------------

    def execute(self, ensemble_members: list | None = None) -> None:

        # Jedi application name
        # ---------------------
        jedi_application = 'hofx'

        from swell.utilities.netcdf_files import combine_files_without_groups

        # Parse configuration
        # -------------------
        window_type = self.config.window_type()
        window_length = self.config.window_length()
        forecast_length = self.config.forecast_length(window_length)
        background_time_offset = self.config.background_time_offset()
        observations = self.config.observations()
        jedi_forecast_model = self.config.jedi_forecast_model(None)
        generate_yaml_and_exit = self.config.generate_yaml_and_exit(False)
        save_geovals = self.config.save_geovals(False)
        marine_models = self.config.marine_models(None)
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
        self.jedi_rendering.add_key('forecast_length', forecast_length)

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
        self.jedi_rendering.add_key('npx', self.config.npx(None))
        self.jedi_rendering.add_key('npy', self.config.npy(None))
        self.jedi_rendering.add_key('marine_models', marine_models)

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

        # Use GEOS utility to generate states for marine model
        # -----------------------------------
        if marine_models is not None:
            states = self.geos.states_generator(self.config.background_frequency(), window_length,
                                                window_begin_iso, self.get_model(), marine_models)
            self.jedi_rendering.add_dynamic_key('states', states)

        # Get the JEDI interface metadata
        # -------------------------------
        model_component_meta = self.jedi_rendering.render_interface_meta()

        # Compute number of processors
        # ----------------------------
        np = eval(str(model_component_meta['total_processors']))

        # Run the JEDI executable - or render hofx templates for each ensemble member
        # ---------------------------------------------------------------------------
        if ensemble_members is None:

            # Jedi configuration file
            # -----------------------
            jedi_config_file = os.path.join(self.cycle_dir(),
                                            f'jedi_{jedi_application}_config.yaml')

            # Output log file
            # ---------------
            output_log_file = os.path.join(self.cycle_dir(), f'jedi_{jedi_application}_log.log')

            # Open the JEDI config file and fill templates
            # ----------------------------------------------------
            jedi_config_dict = \
                self.jedi_rendering.render_oops_file(f'{jedi_application}{window_type}',
                                                     window_type,
                                                     jedi_forecast_model,
                                                     observations=observations,
                                                     check_for_obs=check_for_obs)

            # If window type is 4D add time interpolation to each observer
            # ------------------------------------------------------------
            if window_type == '4D':
                for observer in jedi_config_dict['observations']['observers']:
                    observer['get values'] = {
                        'time interpolation': 'linear'
                    }
                self.jedi_rendering.add_key('forecast_length',
                                            self.config.forecast_length(window_length))

            # Update config filters to save the GeoVaLs from the model interface.
            # Add GOMsaver to either obs filters OR obs prior filters, if neither
            # exists then create obs prior filters and add GOMsaver
            # ------------------------------------------------------------------
            if save_geovals:
                self.append_gomsaver(observations, jedi_config_dict, window_begin)

            yaml = YAML()
            yaml.default_flow_style = False

            # Write the expanded dictionary to YAML file
            # ------------------------------------------
            with open(jedi_config_file, 'w') as jedi_config_file_open:
                yaml.dump(jedi_config_dict, jedi_config_file_open)

            # Jedi executable name
            # --------------------
            jedi_executable = \
                model_component_meta['executables'][f'{jedi_application}{window_type}']
            jedi_executable_path = os.path.join(self.experiment_path(), 'jedi_bundle',
                                                'build', 'bin', jedi_executable)

            # Run the JEDI executable
            # -----------------------
            if not generate_yaml_and_exit:
                self.logger.info('Running '+jedi_executable_path+' with '+str(np)+' processors.')
                run_executable(self.logger, self.cycle_dir(), np, jedi_executable_path,
                               jedi_config_file, output_log_file)
            else:
                self.logger.info('YAML generated, now exiting.')
                return

            # If saving the geovals they need to be combined
            # ----------------------------------------------
            if save_geovals:

                # Combine the GeoVaLs
                # -------------------
                for observer in jedi_config_dict['observations']['observers']:
                    observation = observer['observation_name']

                    self.logger.info(f'Combining GeoVaLs files for {observation}')

                    # List of GeoVaLs input files
                    input_files = f'{observation}-geovals.{window_begin}_*.nc4'
                    output_file = \
                        f'{self.experiment_id()}.{observation}-geovals.{window_begin}.nc4'
                    output_file = os.path.join(self.cycle_dir(), output_file)

                    # Build list of input files
                    geovals_files = sorted(glob.glob(os.path.join(self.cycle_dir(), input_files)))

                    # Assert that there are np files
                    self.logger.assert_abort(len(geovals_files) == np, f'Number of GeoVaLs' +
                                             f' for observtion type {observation}:\n' +
                                             f' does not match number of processors:\n' +
                                             f' np={np}, len(geovals_files) = {len(geovals_files)}')

                    # Write the concatenated dataset to a new file
                    combine_files_without_groups(self.logger, geovals_files, output_file, 'nlocs',
                                                 True)

        else:
            for mem in ensemble_members:
                # Jedi configuration file
                # -----------------------
                jedi_config_file = os.path.join(self.cycle_dir(),
                                                f'jedi_{jedi_application}_mem{mem}_config.yaml')

                # Output log file
                # ---------------
                output_log_file = os.path.join(self.cycle_dir(),
                                               f'jedi_{jedi_application}_mem{mem}_log.log')

                # Open the JEDI config file and fill templates
                # --------------------------------------------
                jedi_config_dict = \
                    self.jedi_rendering.render_oops_file(f'{jedi_application}{window_type}',
                                                         window_type,
                                                         jedi_forecast_model)

                # Continue with the yaml edits below some of which need to be
                # done for each observation and ensemble member

                # If window type is 4D add time interpolation to each observer
                # ------------------------------------------------------------
                if window_type == '4D':
                    for observer in jedi_config_dict['observations']['observers']:
                        observer['get values'] = {
                            'time interpolation': 'linear'
                        }

                # For each observation, add the ensemble member to the output
                # filename to create seperate files for each ensemble member
                # ------------------------------------------------------------
                for observer in jedi_config_dict['observations']['observers']:

                    observation = observer['observations_name']

                    # Get the output file string
                    outfile = observer['obs space']['obsdataout']['engine']['obsfile']

                    # Replace '.nc4' with '_mem.nc4' and update the 'obsfile' string in the observer
                    observer['obs space']['obsdataout']['engine']['obsfile'] = \
                        outfile.replace('.nc4', f'_{mem:02}.nc4')

                # Update config filters to save the GeoVaLs from the model interface.
                # Add GOMsaver to either obs filters OR obs prior filters, if neither
                # exists then create obs prior filters and add GOMsaver
                # ------------------------------------------------------------------
                if save_geovals:
                    self.append_gomsaver(observations, jedi_config_dict, window_begin, mem=mem)

                # Write the expanded dictionary to YAML file
                # ------------------------------------------
                with open(jedi_config_file, 'w') as jedi_config_file_open:
                    yaml.dump(jedi_config_dict, jedi_config_file_open)

    # ----------------------------------------------------------------------------------------------

    def append_gomsaver(
        self,
        observations: list,
        jedi_config_dict: dict,
        window_begin: str,
        mem: str | None = None
    ) -> None:

        # We may need to save the GeoVaLs for ensemble members. This will
        # prevent code repetition.
        # ----------------------------------------------------------------------

        # Add mem to the filename if it is not None
        mem_str = f'_mem{mem}' if mem is not None else ''

        if not self.config.mock_experiment(False):
            cycle_dir = self.cycle_dir()
        else:
            cycle_dir = 'cycle_dir'

        for observer in jedi_config_dict['observations']['observers']:

            observation = observer['observation_name']

            # Define the GeoVaLs saver dictionary
            gom_saver_dict = {
                'filter': 'GOMsaver',
                'filename': os.path.join(cycle_dir,
                                         f'{observation}-geovals.{window_begin}{mem_str}.nc4')
            }

            # Check if observer has obs filters and if so add them to the jedi_config_dict
            if 'obs filters' in observer:
                filter_dict = 'obs filters'
            elif 'obs prior filters' in observer:
                filter_dict = 'obs prior filters'
            else:
                # Create some prior filters
                observer['obs prior filters'] = []
                filter_dict = 'obs prior filters'

            # Append the GOMsaver dictionary to the observer filters
            observer[filter_dict].append(gom_saver_dict)
# --------------------------------------------------------------------------------------------------
