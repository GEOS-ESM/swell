# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.


# --------------------------------------------------------------------------------------------------


import subprocess
from pathlib import Path
import shutil

from swell.tasks.base.task_base import taskBase
from swell.tasks.base.task_setup import TaskSetup
from swell.tasks.base.task_attributes import task_attributes

# --------------------------------------------------------------------------------------------------

# # Dictionary linking each obs type to the appropriate yaml template
# '''
# obs_classes from GetBufr:
# -------------------------
# obs_class = "disc_airs_bufr,disc_amsua_bufr,gmao_amsr2_bufr,gmao_gmi_bufr,mls_nrt_nc,"
# + "ncep_1bamua_bufr,ncep_acftpfl_bufr,ncep_atms_bufr,ncep_aura_omi_bufr,ncep_avcsam_bufr,"
# + "ncep_avcspm_bufr,ncep_crisfsr_bufr,ncep_goesfv_bufr,ncep_gpsro_bufr,ncep_mhs_bufr,"
# + "ncep_mtiasi_bufr,ncep_prep_bufr,ncep_satwnd_bufr,ncep_ssmis_bufr,ncep_tcvitals,"
# + "npp_ompsnm_bufr,r21c_npp_ompslp_nc,m2scr_n21_ompslp_nc,gmao_mlst_bufr"
# '''

obs_builder_dict = {
    '1bamua': 'radiance_amsua_1bamua.py',
    '1bmhs': 'radiance_mhs_1bmhs.py',
    'atms': 'radiance_atms.py',

    # avhrr
    'avhrr': 'radiance_avhrr.py',
    'ncep_avcsam_bufr': 'radiance_avhrr.py',
    'ncep_avcspm_bufr': 'radiance_avhrr.py',
    'avcsam': 'radiance_avhrr.py',
    'avcspm': 'radiance_avhrr.py',

    # cris
    # 'cris': 'spoc_radiance_cris-fsr.py',
    # 'crisf4': 'spoc_radiance_cris-fsr.py',
    # 'ncep_crisfsr_bufr': 'spoc_radiance_cris-fsr.py',

    'mtiasi': 'radiance_iasi.py',
    'ssmis': 'radiance_ssmis.py',
    # 'ssmisu': 'spoc_radiance_ssmis.py',

    # gpsro
    'ncep_gpsro_bufr': 'gnssro.py',
    'gpsro': 'gnssro.py',

    # Rest of obs_classes from GetBufr
    # 'gmao_amsr2_bufr': 'spoc_radiance_amsr2.py',
    # 'gmao_gmi_bufr': 'spoc_radiance_gmi.py',
    # 'ncep_1bamua_bufr': 'spoc_radiance_amsua_1bamua.py',
    # 'ncep_acftpfl_bufr': 'spoc_prepbufr_aircraft.py',
    # 'ncep_atms_bufr': 'spoc_radiance_atms.py',
    # 'ncep_aura_omi_bufr': 'spoc_retrieval_ozone_omi.py',
    # 'ncep_avcsam_bufr': 'spoc_radiance_avhrr.py',
    # 'ncep_avcspm_bufr': 'spoc_radiance_avhrr.py',
    # 'ncep_crisfsr_bufr': 'spoc_radiance_cris-fsr.py',
    # 'ncep_gpsro_bufr': 'spoc_gnssro.py',
    # 'ncep_mhs_bufr': 'spoc_radiance_mhs_1bmhs.py',
    # 'ncep_mtiasi_bufr': 'spoc_radiance_iasi.py',
    # 'ncep_ssmis_bufr': 'spoc_radiance_ssmis.py',
    # 'npp_ompsnm_bufr': 'spoc_retrieval_ozone_ompstc.py',
    # 'r21c_npp_ompslp_nc': 'spoc_retrieval_ozone_ompslp.py',
    # 'm2scr_n21_ompslp_nc': 'spoc_retrieval_ozone_ompslp.py',
    # 'disc_amsua_bufr': 'spoc_radiance_amsua_esamua.py'
}
# --------------------------------------------------------------------------------------------------

task_name = 'BufrToIoda'


@task_attributes.register(task_name)
class Setup(TaskSetup):
    def set_defaults(self):
        self.base_name = task_name
        self.is_cycling = True
        self.model_dep = True

# --------------------------------------------------------------------------------------------------


class BufrToIoda(taskBase):

    def find_obstype_match(self, bufr_path_file: Path) -> str:
        """
        Find the observation type from obs_builder_dict

        Parameters:
        bufr_path_file: Path to input bufr file (e.g. "gdas1.20231010.t00z.atms.tm00.bufr_d")

        Returns:
        obs type matching the filename (e.g. "atms")
        """

        parts = bufr_path_file.name.split('.')
        for part in parts:
            if part in obs_builder_dict:
                self.logger.info(f'Match found: {part}')
                return part

        valid_obs_types = list(obs_builder_dict.keys())
        self.logger.info(f"No match found in file `{bufr_path_file}`. "
                         f"A valid obs_type part must be one of {valid_obs_types}")
        return None

    # --------------------------------------------------------------------------------------------------

    def get_conventional_obs_builders(self, bufr_path_file: Path):
        """
        For conventional data in prepbufr / prepbufr profile input files - returns input file type,
        obs spaces produced, and name of obs builder conversion script
        """

        filename = bufr_path_file.name

        # Aircraft profiles: a single bufr source that maps to a single
        # builder script.
        if 'acft_profiles' in filename or 'acftpfl' in filename:
            return [('acft_profiles', ('aircraft_wind',), 'prepbufr_aircraft_wind.py'),
                    ('acft_profiles', ('aircraft_temperature',),
                     'prepbufr_aircraft_temperature.py'),]

        # Conventional prepbufr (everything except aircraft): a single bufr
        # source that has to be run through two separate builder scripts to
        # produce all of its ioda output types.
        if 'prepbufr' in filename and 'acft' not in filename:
            return [
                # produces sonde and pibal ioda files
                ('prepbufr', ('sonde', 'pibal'), 'prepbufr_adpupa.py'),
                # produces sfc and sfcship ioda files
                ('prepbufr', ('sfc', 'sfcship'), 'prepbufr_sfc.py'),
            ]

        return None

    # --------------------------------------------------------------------------------------------------

    def get_obs_builder_file(self,
                             spoc_script_path: Path,
                             obs_builder_file: str) -> Path:
        """
        Returns the path to the ObsBuilder python file

        Parameters:
        spoc_script_path: Path to the spoc scripts
        obs_builder_file: Filename of the ObsBuilder script (e.g. "radiance_atms.py")

        Returns:
        Path to the specific ObsBuilder python file
        """

        obs_builder_glob = list(spoc_script_path.glob(obs_builder_file))
        if len(obs_builder_glob) > 0:
            return obs_builder_glob[0]
        else:
            self.logger.info(f'ObsBuilder file `{obs_builder_file}` not '
                             'found in config directory.')

        return None

    # --------------------------------------------------------------------------------------------------

    def process_bufr_file_conventional(self,
                                       bufr_path_file: Path,
                                       obs_type: str,
                                       obs_spaces: tuple,
                                       obs_builder_filename: str,
                                       spoc_script_path: Path,
                                       ioda_dir: Path) -> None:
        """
        Handles subprocess call for conventional obs spaces - to handle scripts producing
        multiple obs spaces, conv ioda files are sent to temp directories based on obs_type
        and then sent to respective obs space directories after conversion
        """

        obs_builder_file = self.get_obs_builder_file(spoc_script_path, obs_builder_filename)

        if obs_builder_file is None:
            self.logger.info(f'SKIPPING: ObsBuilder file `{obs_builder_filename}` '
                             f'not found for {bufr_path_file}')
            return

        self.logger.info(f' MATCH FOUND: [ {obs_builder_file} ]')

        # Get the name of the output directory
        obs_type_dir = ioda_dir / obs_type
        obs_type_dir.mkdir(mode=0o755, exist_ok=True)

        self.logger.info(f'obs_type_dir: {obs_type_dir}')

        if bufr_path_file.suffix == '.bufr_d':
            bufr_file_parts = bufr_path_file.name.rsplit('.', 2)
            base_name = bufr_file_parts[0]
        else:
            bufr_file_parts = [bufr_path_file.name]
            base_name = bufr_path_file.name

        # Output IODA filepath
        if 'aircraft' in obs_builder_filename:
            ioda_file_target = obs_type_dir / (bufr_file_parts[0] + '.{}'.format(
                obs_spaces[0]) + '.tm00.nc4')
        else:
            ioda_file_target = obs_type_dir / (bufr_file_parts[0] +
                                               '.{splits/obsType}.tm00.nc4')

        existing_files = list(obs_type_dir.glob(f'{base_name}*'))
        if len(existing_files) > 0:
            self.logger.info(f'SKIPPING: Output files already exist for {bufr_path_file}: '
                             f'{existing_files}')
            return

        subprocess.run(['python', obs_builder_file, '--input', bufr_path_file,
                        '--output', ioda_file_target], cwd=spoc_script_path, check=True)

        # Remove temporary obs_type directories and move ioda files to new directories
        # for each obs space
        for obs_space in obs_spaces:
            obs_space_dir = ioda_dir / obs_space
            self.logger.info(f'obs_space_dir: {obs_space_dir}')
            obs_space_dir.mkdir(mode=0o755, exist_ok=True)
            output_file = list(obs_type_dir.glob(f"*{base_name}*{obs_space}.tm00.nc4"))[0]
            output_file.rename(obs_space_dir / output_file.name)

        obs_type_dir.rmdir()

    # --------------------------------------------------------------------------------------------------

    def execute(self):
        """
        Converts collected bufr files to ioda using ObsBuilder python files
        """

        # Copy the mapping yaml's to the script path
        # ------------------------------------------
        spoc_exp_path = Path(self.experiment_path()) / 'spoc'
        config_path = spoc_exp_path / 'dump' / 'config' / 'atmosphere'
        script_path = spoc_exp_path / 'dump' / 'scripts' / 'atmosphere'

        spoc_script_path = Path(self.cycle_dir()) / 'spoc'
        spoc_script_path.mkdir(exist_ok=True)

        for config_file in list(config_path.glob('*yaml')):
            shutil.copy(config_file, spoc_script_path)

            # SPECIAL HANDLING
            # Disable all METOP in radiance_avhrr.yaml
            if config_file.name == 'radiance_avhrr.yaml':
                with open(config_file, 'r') as f:
                    avhrr_lines = f.readlines()

                out_lines = []

                for line in avhrr_lines:
                    if any(x in line for x in ['metop-a', 'metop-b', 'metop-c']):
                        line = '#' + line
                    out_lines.append(line)

                out_file = spoc_script_path / config_file.name

                with open(out_file, 'w') as f:
                    for line in out_lines:
                        f.write(line)

        for script in list(script_path.glob('*py')):
            shutil.copy(script, spoc_script_path)

        bufr_dir = Path(self.cycle_dir()) / 'bufr'

        ioda_dir = Path(self.cycle_dir()) / 'ioda'

        ioda_dir.mkdir(mode=0o755, parents=True, exist_ok=True)

        # Get the list of bufr files to convert
        bufr_path_files = list(bufr_dir.glob('*bufr*'))

        for bufr_path_file in bufr_path_files:

            conventional_builders = self.get_conventional_obs_builders(bufr_path_file)

            if conventional_builders is not None:
                for obs_type, obs_spaces, obs_builder_filename in conventional_builders:
                    self.process_bufr_file_conventional(bufr_path_file, obs_type, obs_spaces,
                                                        obs_builder_filename, spoc_script_path,
                                                        ioda_dir)
                continue

            obs_type = self.find_obstype_match(bufr_path_file)
            obs_builder_file = self.get_obs_builder_file(spoc_script_path,
                                                         obs_builder_dict[obs_type])

            if obs_builder_file is None:
                self.logger.info(f'SKIPPING: No valid observation type '
                                 f'mapping found for {bufr_path_file}')
                continue

            self.logger.info(f' MATCH FOUND: [ {obs_builder_file} ]')

            # Get the name of the output directory
            obs_type_dir = ioda_dir / obs_type
            obs_type_dir.mkdir(mode=0o755, exist_ok=True)
            self.logger.info(f'obs_type_dir: {obs_type_dir}')

            if bufr_path_file.suffix == '.bufr_d':
                bufr_file_parts = bufr_path_file.name.rsplit('.', 2)
                base_name = bufr_path_file.name.rsplit('.', 2)[0]
            else:
                bufr_file_parts = bufr_path_file.name
                base_name = bufr_path_file.name

            # Output IODA filepath
            ioda_file_target = obs_type_dir / (bufr_file_parts[0] + '.{splits/satId}.tm00.nc4')

            existing_files = list(obs_type_dir.glob(f'{base_name}*'))
            if len(existing_files) > 0:
                self.logger.info(f'SKIPPING: Output files already exist for {bufr_path_file}: '
                                 f'{existing_files}')
                continue

            subprocess.run(['python', obs_builder_file, '--input', bufr_path_file,
                            '--output', ioda_file_target], cwd=spoc_script_path, check=True)

# --------------------------------------------------------------------------------------------------
