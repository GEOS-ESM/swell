# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.

# --------------------------------------------------------------------------------------------------

import os
from collections.abc import Mapping
from abc import ABC, abstractmethod
from ruamel.yaml import YAML
from swell.utilities.run_jedi_executables import check_obs

from swell.swell_path import get_swell_path
from swell.utilities.render_jedi_interface_files import JediConfigRendering

# --------------------------------------------------------------------------------------------------


class OopsConfig(ABC):
    """Abstract class that contains render information for JEDI oops configurations.

    Attributes:
    jedi_rendering: JediConfigRendering object
    window_type: String of window dimensionality (e.g. '3D' or '4D')
    cycle_time: ISO datetime (e.g. 20210701T120000Z)
    cycle_dir: Location of cycle directory in the experiment
    jedi_forecast_model: forecast model to be used by the experiment (e.g. pseudo_model)
    observing_system_records_path: output path for geos_mksi
    """

    def __init__(self,
                 jedi_rendering: JediConfigRendering,
                 window_type: str,
                 cycle_time: str,
                 cycle_dir: str,
                 jedi_forecast_model: str,
                 observing_system_records_path: str,
                 obs_list: list,
                 check_for_obs: bool) -> None:

        self.jedi_rendering = jedi_rendering
        self.logger = jedi_rendering.logger
        self.jedi_interface = jedi_rendering.jedi_interface
        self.template_dict = jedi_rendering.__template_dict__

        self.window_type = window_type
        self.cycle_time = cycle_time
        self.cycle_dir = cycle_dir
        self.jedi_forecast_model = jedi_forecast_model
        self.observing_system_records_path = observing_system_records_path

        self.obs_list = obs_list
        self.check_for_obs = check_for_obs

        self.jedi_config_path = os.path.join(get_swell_path(), 'configuration', 'jedi')

    # --------------------------------------------------------------------------------------------------

    def special_observations(self) -> Mapping:
        '''
        Render the observers portion of the JEDI config yaml

        Returns:
        List of dictionaries corresponding to each observation used by the experiment.
        '''
        observations = []

        for ob in self.obs_list:

            # Dynamic setting for IO pool size based on current runtime paremters
            io_max_pool_size_obs = self.jedi_rendering.render_interface_model('io_pool_size')
            self.jedi_rendering.add_key('io_max_pool_size_obs', io_max_pool_size_obs)

            # Renders observation dictionary
            obs_dict = self.jedi_rendering.render_interface_observations(ob)
            obs_dict['observation_name'] = ob

            # Check for existence of obs
            if self.check_for_obs:
                use_observation = check_obs(self.observing_system_records_path, ob,
                                            obs_dict, self.cycle_time)
            else:
                print(f'Not checking for obs {ob}')
                use_observation = True
            
            if use_observation:
                observations.append(obs_dict)

        return observations

    # --------------------------------------------------------------------------------------------------

    def interface_model(self, config_name: str) -> Mapping:
        """
        Method used to reference interface files.

        Returns:
        Rendered dictionary of interface data
        """

        # Pass through to jedi rendering render method
        config_value = self.jedi_rendering.render_interface_model(config_name)

        return config_value

    # --------------------------------------------------------------------------------------------------

    @abstractmethod
    def render_oops(self) -> Mapping:
        """Abstract method used to construct contents of OOPs file

        Returns:
        JEDI configuration dictionary
        """
        return {}

# --------------------------------------------------------------------------------------------------
