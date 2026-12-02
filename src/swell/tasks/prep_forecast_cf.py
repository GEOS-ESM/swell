# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------

import math
import os
import re
import shutil

import isodate
import xarray as xr
import yaml

from swell.configuration.jedi.interfaces.geos_cf.model.shared import (
    boundary_conditions_tag, forecast_collections, forecast_history, increment_template_name)
from swell.configuration.jedi.interfaces.geos_cf.slurm import FACES, mpi_settings
from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes
import swell.configuration.question_defaults as qd

from swell.utilities.shell_commands import run_subprocess

# --------------------------------------------------------------------------------------------------

task_name = 'PrepForecastCf'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.task_time_limit = True
        self.is_cycling = True
        self.model_dep = True
        self.questions = [
            qd.additional_forecast_collections(),
            qd.analysis_variables(),
            qd.forecast_length(),
            qd.forecast_output_frequency(),
            qd.geos_cf_install_dir(),
            qd.geos_cf_rc_dir(),
            qd.geos_cf_sbatch_account(),
            qd.geos_cf_sbatch_constraint(),
            qd.geos_cf_sbatch_qos(),
            qd.horizontal_resolution(),
            qd.iau(),
            qd.inc_template_dir(),
            qd.met_replay_exp(),
            qd.met_replay_root(),
            qd.window_length(),
            qd.rst_experiment()
        ]


# --------------------------------------------------------------------------------------------------

class PrepForecastCf(taskBase):

    # ----------------------------------------------------------------------------------------------

    def execute(self) -> None:

        """
        Prepares scratch directory for running the model by creating the directory
        within the run directory and updating the .rc files.
        """

        # Create scratch directory under the current cycle run directory
        # ------------------------------------------------------------------------------------
        cycle_dir = self.cycle_dir()
        self.scratch_dir = os.path.join(cycle_dir, 'scratch')

        if os.path.isdir(self.scratch_dir):
            shutil.rmtree(self.scratch_dir)
            self.logger.info(f'Remove existing {self.scratch_dir}')

        os.makedirs(self.scratch_dir, mode=0o755)
        self.logger.info(f'Creating scratch directory: {self.scratch_dir}')

        # Gather config values
        # --------------------
        self.expid = self.experiment_id()
        self.window_length = self.config.window_length()
        self.forecast_length = self.config.forecast_length()
        self.forecast_output_frequency = self.config.forecast_output_frequency()
        self.resolution = self.config.horizontal_resolution()
        self.additional_forecast_collections = self.config.additional_forecast_collections()
        self.an_vars_long = self.config.analysis_variables()

        self.geos_cf_rc_dir = self.config.geos_cf_rc_dir()
        self.geos_cf_install_dir = self.config.geos_cf_install_dir()
        self.geos_cf_sbatch_constraint = self.config.geos_cf_sbatch_constraint()
        self.geos_cf_sbatch_account = self.config.geos_cf_sbatch_account()
        self.geos_cf_sbatch_qos = self.config.geos_cf_sbatch_qos()

        self.namelists_dir = os.path.join(self.experiment_config_path(),
                                          'jedi', 'interfaces', 'geos_cf', 'namelists')

        self.met_replay_exp = self.config.met_replay_exp()
        self.met_replay_root = self.config.met_replay_root()

        # Derive window times
        # -------------------
        self.parse_andate = self.cycle_time_dto()
        self.parse_wbegin = self.da_window_params.window_begin(self.window_length, dto=True)
        self.parse_wend = self.da_window_params.window_end_iso(self.window_length, dto=True)
        self.parse_wlen = isodate.parse_duration(self.window_length)
        self.parse_fclen = isodate.parse_duration(self.forecast_length)

        # Determine active GEOS-Chem composition species for this experiment: every
        # '<species>_analysis.yaml' file under namelists/geoschem_analysis/ is a candidate,
        # and it is active if 'volume_mixing_ratio_of_<species>' is in analysis_variables.
        # -------------------------------------------------------------------------------------
        geoschem_analysis_dir = os.path.join(self.namelists_dir, 'geoschem_analysis')
        self.geoschem_species_files = sorted(
            f for f in os.listdir(geoschem_analysis_dir) if f.endswith('_analysis.yaml')
        )

        self.an_vars_compo = []
        for fname in self.geoschem_species_files:
            species = fname[:-len('_analysis.yaml')]
            if f'volume_mixing_ratio_of_{species}' in self.an_vars_long:
                self.an_vars_compo.append(species.upper())

        # Section 2: Create GEOS-CF increment files
        # ------------------------------------------
        self.logger.info('Creating GEOS-CF increment files')
        self.create_geos_cf_increments()

        # Section 3: Get meteorology replay analysis files
        # -------------------------------------------------
        self.logger.info('Fetching meteorology replay analysis files')
        self.get_met_replay_files()

        # Meteorology REPLAY settings for AGCM.rc: files are staged into scratch_dir
        # under their original name, so location/file are the same for any source
        # (GEOS FP, GEOS-IT, ...).
        # ---------------------------------------------------------------------------
        self.replay_expid = self.met_replay_exp
        self.replay_location = self.scratch_dir
        self.replay_file = f'{self.met_replay_exp}.ana.eta.%y4%m2%d2_%h200z.nc4'
        self.replay_file09 = self.replay_file

        # Section 4: Copy and update GEOS-CF namelist files
        # ---------------------------------------------------
        self.logger.info('Copying and updating GEOS-CF namelist/RC files')
        self.prepare_namelists()

        # Section 5: Check the nodes requested for RunForecast are sufficient
        # --------------------------------------------------------------------
        self.check_runforecast_nodes()

    # ----------------------------------------------------------------------------------------------

    def check_runforecast_nodes(self) -> None:
        """Abort if the nodes requested for RunForecast in flow.cylc are fewer than the nodes
        required by the selected resolution (GCM_MPI)."""

        required_nodes = mpi_settings('gcm', self.resolution, self.config.geos_cf_mpi())['nodes']
        model = self.get_model()

        cylc_file = os.path.join(self.experiment_path(), self.experiment_id() + '-suite',
                                 'flow.cylc')
        with open(cylc_file, 'r') as f:
            content = f.read()

        # Isolate the RunForecast section (up to the next [[task]] header) and read its nodes
        section = re.search(rf'\[\[\s*RunForecast-{model}\s*\]\]([\s\S]*?)(?=\n\s*\[\[[^\[]|\Z)',
                            content)
        node_match = re.search(r'--nodes\s*=\s*(\d+)', section.group(1)) if section else None
        if node_match is None:
            self.logger.warning(f'Could not ascertain the number of nodes assigned to '
                                f'`RunForecast-{model}` in flow.cylc. Please check that at least '
                                f'{required_nodes} nodes are requested.')
            return

        cylc_nodes = int(node_match.group(1))
        if cylc_nodes < required_nodes:
            self.logger.abort(f'Insufficient number of nodes requested for RunForecast at '
                              f'resolution {self.resolution}. Needed: ({required_nodes}), '
                              f'Requested: ({cylc_nodes}). Please set `nodes` for RunForecast in '
                              'the slurm file: https://geos-esm.github.io/swell/#/'
                              'configuration_reference/slurm_configuration?id=slurm-configuration')
        self.logger.info(f'RunForecast requests {cylc_nodes} nodes (required: {required_nodes})')

    # ----------------------------------------------------------------------------------------------

    def replace_string(self, filename: str, string1: str, string2: str) -> None:
        """Replace string1 with string2 in-place in filename."""

        with open(filename, 'r') as f:
            content = f.read()
        with open(filename, 'w') as f:
            f.write(content.replace(string1, string2))

    # ----------------------------------------------------------------------------------------------

    def create_geos_cf_increments(self) -> None:
        """Convert JEDI increment files to GEOS-CF format using the increment template."""

        # The template is on the grid of the forecast, so it follows the horizontal resolution
        inc_template = os.path.join(self.config.inc_template_dir(),
                                    increment_template_name(self.resolution))

        tstring_date = (self.parse_andate.strftime('%Y-%m-%d') + ' ' +
                        self.parse_andate.strftime('%H:%M:%S'))
        tstring = f'minutes since {tstring_date}'

        # jedi.inc.%y4%m2%d2.%h2z.nc
        output_date = (self.parse_andate.strftime('%Y%m%d') + '.' +
                       self.parse_andate.strftime('%H') + 'z')

        jedi_date = self.parse_andate.strftime('%Y%m%d_%H%M%Sz')
        jedifile = os.path.join(self.cycle_dir(), f'{self.expid}.inc.{jedi_date}.nc4')
        jedigeosfile = os.path.join(self.scratch_dir, f'jedi.inc.{output_date}.nc')

        if not os.path.exists(jedifile):
            self.logger.info(f'Increment file {jedifile} not found, skipping increment creation')
            return

        self.logger.assert_abort(os.path.exists(inc_template), f'Increment template '
                                 f'{inc_template} not found for resolution {self.resolution}.')

        inc = xr.open_dataset(jedifile)
        template_ds = xr.open_dataset(inc_template)
        out = template_ds.copy()
        for var in self.an_vars_compo:
            if var in inc and var in out:
                out[var].values[:] = inc[var].values[:]
        out.to_netcdf(jedigeosfile)

        run_subprocess(self.logger, ['/bin/bash', '-c',
                                     f'ncatted -O -a units,time,o,c,"{tstring}" {jedigeosfile}'])

    # ----------------------------------------------------------------------------------------------

    def write_geoschem_analysis_yml(self, analysis_dst: str) -> None:
        """Assemble geoschem_analysis.yml from one YAML fragment per species.
        """

        species_dir = os.path.join(self.namelists_dir, 'geoschem_analysis')

        species_config = {}
        for i, fname in enumerate(self.geoschem_species_files, start=1):
            with open(os.path.join(species_dir, fname), 'r') as f:
                species_def = yaml.safe_load(f)
            species_def['Active'] = species_def['SpeciesName'] in self.an_vars_compo
            species_config[f'Spc{i:03d}'] = species_def

        analysis_config = {
            'general': {
                'runphase': 2,
                'nspecies': len(self.geoschem_species_files),
            },
            'species': species_config,
        }

        with open(analysis_dst, 'w') as f:
            yaml.dump(analysis_config, f, sort_keys=False)

    # ----------------------------------------------------------------------------------------------

    def get_met_replay_files(self) -> None:
        """Fetch meteorology replay analysis files needed over the forecast length.

        Works for any replay source (GEOS FP, GEOS-IT, ...) since they share the same
        archive layout: <met_replay_root>/<met_replay_exp>/run/.../archive/ana/Y%y4/M%m2/
        <met_replay_exp>.ana.eta.%y4%m2%d2_%h200z.nc4
        """

        n_win_step = math.ceil(self.parse_fclen / self.parse_wlen)
        for wstep in range(n_win_step):
            fc_date = self.parse_andate + wstep * self.parse_wlen
            anYYYY = fc_date.strftime('%Y')
            anMM = fc_date.strftime('%m')
            anDD = fc_date.strftime('%d')
            anHH = fc_date.strftime('%H')

            replay_file = f'{self.met_replay_exp}.ana.eta.{anYYYY}{anMM}{anDD}_{anHH}00z.nc4'
            replay_src = os.path.join(self.met_replay_root, self.met_replay_exp, 'run', '...',
                                      'archive', 'ana', f'Y{anYYYY}', f'M{anMM}', replay_file)

            shutil.copy(replay_src, self.scratch_dir)

    # ----------------------------------------------------------------------------------------------

    def prepare_namelists(self) -> None:
        """Copy GEOS-CF namelist/RC files into scratch_dir and update placeholders."""

        scratch_dir = self.scratch_dir
        namelists_dir = self.namelists_dir

        resolution = self.resolution
        parse_wbegin = self.parse_wbegin
        parse_wend = self.parse_wend
        parse_fclen = self.parse_fclen

        # Copy all static files in GEOS-CF RC directory to scratch
        # ---------------------------------------------------------
        src_rc = self.geos_cf_rc_dir
        self.logger.info(f'Copy files from {src_rc} to {scratch_dir}')

        for item in os.listdir(src_rc):
            src = os.path.join(src_rc, item)
            dst = os.path.join(scratch_dir, item)

            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)

        # Copy template namelist files
        # --------------------------
        for fname in ['logging.yaml', 'GEOSCHEMchem_ExtData.yaml',
                      'HEMCO_Config.rc', 'geoschem_config.yml', 'fvcore_layout.rc']:

            src = os.path.join(namelists_dir, fname)
            self.logger.info(f'Copy {src} to {scratch_dir}')

            if os.path.exists(src):
                shutil.copy(src, scratch_dir)

        shutil.copy(os.path.join(namelists_dir, 'AGCM.rc'),
                    os.path.join(scratch_dir, 'AGCM.rc'))

        # Update AGCM.rc placeholders
        # ---------------------------
        agcm_rc = os.path.join(scratch_dir, 'AGCM.rc')
        self.replace_string(agcm_rc, '>>>SWELL_REPLAY_EXPID<<<', self.replay_expid)
        self.replace_string(agcm_rc, '>>>SWELL_REPLAY_LOCATION<<<', self.replay_location)
        self.replace_string(agcm_rc, '>>>SWELL_REPLAY_FILE09<<<', self.replay_file09)
        self.replace_string(agcm_rc, '>>>SWELL_REPLAY_FILE<<<', self.replay_file)

        weYYYY = parse_wend.strftime('%Y')
        weMM = parse_wend.strftime('%m')
        weDD = parse_wend.strftime('%d')
        weHH = parse_wend.strftime('%H')
        self.replace_string(agcm_rc, '>>>SWELL_FC6H_DATE<<<', f'{weYYYY}{weMM}{weDD}')
        self.replace_string(agcm_rc, '>>>SWELL_FC6H_H<<<', f'{weHH}0000')

        # AGCM_IM/AGCM_JM follow the cube-sphere resolution directly (e.g. 'c90' -> 90, JM = 6*IM);
        # the rest of the HPC/model-tuning parameters come from the GCM_MPI table (with the
        # experiment overrides), whose layout is per cube face while AGCM.rc takes the layout over
        # the whole globe (NY = 6 * ny).
        tuning = mpi_settings('gcm', resolution, self.config.geos_cf_mpi())
        agcm_im = int(resolution.lstrip('c'))
        agcm_jm = agcm_im * 6

        self.replace_string(agcm_rc, '>>>SWELL_GEOSCF_NX<<<', str(tuning['nx']))
        self.replace_string(agcm_rc, '>>>SWELL_GEOSCF_NY<<<', str(tuning['ny'] * FACES))
        self.replace_string(agcm_rc, '>>>SWELL_GEOSCF_AGCM_IM<<<', str(agcm_im))
        self.replace_string(agcm_rc, '>>>SWELL_GEOSCF_AGCM_JM<<<', str(agcm_jm))

        # Update HISTORY.rc placeholders
        # ------------------------------
        history_src = os.path.join(namelists_dir, 'HISTORY.rc')
        history_dst = os.path.join(scratch_dir, 'HISTORY.rc')
        shutil.copy(history_src, history_dst)

        # Collection names are always computed for bkg/chm/met (so every attribute block in the
        # file is fully substituted), but only the enabled ones are actually listed under
        # COLLECTIONS: so GEOS only writes those out. The chm/met lat-lon output grid always
        # follows the forecast's cube-sphere horizontal_resolution.
        all_file_types = ['bkg', 'chm', 'met']
        history = forecast_history(resolution, self.additional_forecast_collections)
        all_names = forecast_collections(resolution, all_file_types)

        self.replace_string(history_dst, '>>>SWELL_GEOSCF_FORECAST_EXPID<<<',
                            history['expid'])
        collection_placeholders = {
            'bkg': '>>>SWELL_GEOSCF_FORECAST_COLLECTION<<<',
            'chm': '>>>SWELL_GEOSCF_FORECAST_CHM_COLLECTION<<<',
            'met': '>>>SWELL_GEOSCF_FORECAST_MET_COLLECTION<<<',
        }
        for file_type, placeholder in collection_placeholders.items():
            self.replace_string(history_dst, placeholder, all_names[file_type])
        self.replace_string(history_dst, '>>>SWELL_GEOSCF_FORECAST_TEMPLATE<<<',
                            history['template'])

        enabled_names = [all_names[file_type] for file_type in history['collections']]
        collections_list = '\n             '.join(f"'{name}'" for name in enabled_names)
        self.replace_string(history_dst, '>>>SWELL_GEOSCF_FORECAST_COLLECTIONS_LIST<<<',
                            collections_list)

        grid = history['grid']
        self.replace_string(history_dst, '>>>SWELL_GEOSCF_GRID_LABEL<<<', grid['grid_label'])
        self.replace_string(history_dst, '>>>SWELL_GEOSCF_IM_WORLD<<<', str(grid['im']))
        self.replace_string(history_dst, '>>>SWELL_GEOSCF_JM_WORLD<<<', str(grid['jm']))

        freq_dur = isodate.parse_duration(self.forecast_output_frequency)
        freq_total_secs = int(freq_dur.total_seconds())
        freq_hh = freq_total_secs // 3600
        freq_mm = (freq_total_secs % 3600) // 60
        freq_ss = freq_total_secs % 60
        freq_geoscf = f'{freq_hh:02d}{freq_mm:02d}{freq_ss:02d}'
        self.replace_string(history_dst, '>>>SWELL_FC_OUTPUT_FREQ<<<', freq_geoscf)

        # Update GEOSCHEMchem_GridComp.rc placeholders
        # --------------------------------------------
        num_an_vars = len(self.an_vars_compo)
        gridcomp_src = os.path.join(namelists_dir, 'GEOSCHEMchem_GridComp.rc')
        gridcomp_dst = os.path.join(scratch_dir, 'GEOSCHEMchem_GridComp.rc')
        shutil.copy(gridcomp_src, gridcomp_dst)
        self.replace_string(gridcomp_dst, '>>>SWELL_NUM_AN_VARS<<<', str(num_an_vars))

        # Assemble geoschem_analysis.yml from per-species YAML fragments
        # -----------------------------------------------------------------------------
        analysis_dst = os.path.join(scratch_dir, 'geoschem_analysis.yml')
        self.write_geoschem_analysis_yml(analysis_dst)
        self.replace_string(analysis_dst, '>>>SWELL_RUNDIR<<<', scratch_dir)

        # Write cap_restart with window begin date
        # -----------------------------------------
        cap_restart = os.path.join(scratch_dir, 'cap_restart')
        forecast_date = (parse_wbegin.strftime('%Y%m%d') + ' ' +
                         parse_wbegin.strftime('%H%M%S'))
        with open(cap_restart, 'w') as f:
            f.write(forecast_date)

        # Copy and configure gcm_run.j
        # -----------------------------
        gcm_run_src = os.path.join(namelists_dir, 'gcm_run_geoscf.j')
        gcm_run_dst = os.path.join(scratch_dir, 'gcm_run_geoscf.j')
        shutil.copy(gcm_run_src, gcm_run_dst)
        self.replace_string(gcm_run_dst, '>>>SWELL_CYCLEDIR<<<', scratch_dir)
        self.replace_string(gcm_run_dst, '>>>SWELL_GEOSINSTALL<<<', self.geos_cf_install_dir)
        self.replace_string(gcm_run_dst, '>>>SWELL_SBATCH_NODES<<<', str(tuning['nodes']))
        self.replace_string(gcm_run_dst, '>>>SWELL_SBATCH_NTASKS_PER_NODE<<<',
                            str(tuning['ntasks_per_node']))
        self.replace_string(gcm_run_dst, '>>>SWELL_SBATCH_TIME<<<', tuning['sbatch_time'])
        self.replace_string(gcm_run_dst, '>>>SWELL_SBATCH_JOBNAME<<<', f'gcm_cf_{resolution}')
        self.replace_string(gcm_run_dst, '>>>SWELL_SBATCH_CONSTRAINT<<<',
                            self.geos_cf_sbatch_constraint)
        self.replace_string(gcm_run_dst, '>>>SWELL_SBATCH_ACCOUNT<<<', self.geos_cf_sbatch_account)
        self.replace_string(gcm_run_dst, '>>>SWELL_SBATCH_QOS<<<', self.geos_cf_sbatch_qos)
        self.replace_string(gcm_run_dst, '>>>SWELL_BCRSLV<<<', boundary_conditions_tag(resolution))
        os.chmod(gcm_run_dst, 0o755)

        # Update CAP.rc with forecast length
        # ------------------------------------
        fc_days = str(parse_fclen.days).zfill(8)
        sub_day_secs = int(parse_fclen.total_seconds()) % 86400
        fc_hh = sub_day_secs // 3600
        fc_mm = (sub_day_secs % 3600) // 60
        fc_ss = sub_day_secs % 60
        fc_len_geoscf = f'{fc_days} {fc_hh:02d}{fc_mm:02d}{fc_ss:02d}'
        cap_src = os.path.join(namelists_dir, 'CAP.rc')
        cap_dst = os.path.join(scratch_dir, 'CAP.rc')
        shutil.copy(cap_src, cap_dst)
        self.replace_string(cap_dst, '>>>SWELL_FC_LENGTH<<<', fc_len_geoscf)

# --------------------------------------------------------------------------------------------------
