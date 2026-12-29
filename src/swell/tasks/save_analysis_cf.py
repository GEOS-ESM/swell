# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------

import os

import swell.configuration.question_defaults as qd
from swell.configuration.jedi.interfaces.geos_cf.model.r2d2 import r2d2
from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
from swell.utilities.r2d2_utils import load_r2d2_credentials

# --------------------------------------------------------------------------------------------------

task_name = 'SaveAnalysisCf'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True
        self.questions = [
            qd.horizontal_resolution(),
        ]

# --------------------------------------------------------------------------------------------------


class SaveAnalysisCf(taskBase):

    def execute(self) -> None:

        """Store the GEOS-CF analysis products of the JEDI variational run in R2D2.

           The files to store are listed under ['store']['an'] of the geos_cf r2d2 interface: the
           cube sphere analysis and the lat-lon diagnostic increment. Analysis files are stored at
           their exact valid time, which is the analysis (cycle) time.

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
        expid = self.config.r2d2_experiment_id()
        resolution = self.config.horizontal_resolution()
        self.jedi_rendering.add_key('horizontal_resolution', resolution)
        an_store_list = r2d2(self.jedi_rendering.__template_dict__)['store']['an']

        analysis_time_dto = self.da_window_params.analysis_time_iso()[1]

        # Check that all files exist before storing any of them
        # ------------------------------------------------------
        source_files = {}
        for an_store in an_store_list:
            source_file = analysis_time_dto.strftime(an_store['filename'])
            if not os.path.isfile(source_file):
                self.logger.abort(f'Expected analysis file not found: {source_file}')
            source_files[an_store['file_type']] = source_file

        # Store the files
        # ---------------
        for an_store in an_store_list:
            source_file = source_files[an_store['file_type']]

            self.logger.info(f'Storing {os.path.basename(source_file)} as '
                             f'{an_store["file_type"]} at '
                             f'{analysis_time_dto.strftime("%Y-%m-%d %H:%M:%S")}')

            store(
                item='analysis',
                model=an_store['r2d2_model'],
                experiment=expid,
                resolution=resolution,
                date=analysis_time_dto.strftime('%Y-%m-%d %H:%M:%S'),
                source_file=source_file,
                file_extension='nc4',
                file_type=an_store['file_type'],
                store_as_symlink=False,
            )

# --------------------------------------------------------------------------------------------------
