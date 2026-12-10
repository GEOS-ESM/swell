# (C) Copyright 2021- United States Government as represented by the Administrator of the
# National Aeronautics and Space Administration. All Rights Reserved.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.

# --------------------------------------------------------------------------------------------------

from collections.abc import Mapping

# --------------------------------------------------------------------------------------------------


FORECAST_EXPID = 'CF2'
FORECAST_TEMPLATE = '%y4%m2%d2_%h2%n2z.nc4'

# HISTORY.rc collections that can be written by the forecast, keyed by the R2D2 file_type they are
# stored under. 'bkg' is the collection used to make backgrounds and is always written; the others
# are optional lat-lon diagnostics, enabled via the additional_forecast_collections question.
FORECAST_COLLECTIONS = {
    'bkg': 'jdi_inst_1hr_glo_C90x90x6_v72',
    'chm': 'chm_inst_1hr_glo_L360x181_v72',
    'met': 'met_inst_1hr_glo_L360x181_v72',
}


def forecast_collections(additional_collections: list = None) -> Mapping:
    """Collections to write: 'bkg' always, plus any listed in additional_collections."""

    additional_collections = additional_collections or []

    return {file_type: name for file_type, name in FORECAST_COLLECTIONS.items()
            if file_type == 'bkg' or file_type in additional_collections}


def forecast_history(additional_collections: list = None) -> Mapping:

    return {
        'expid': FORECAST_EXPID,
        'collections': forecast_collections(additional_collections),
        'template': FORECAST_TEMPLATE,
    }


def forecast_filename(file_time, file_type: str = 'bkg') -> str:

    filename = FORECAST_TEMPLATE
    replacements = {
        '%y4': file_time.strftime('%Y'),
        '%m2': file_time.strftime('%m'),
        '%d2': file_time.strftime('%d'),
        '%h2': file_time.strftime('%H'),
        '%n2': file_time.strftime('%M'),
        '%s2': file_time.strftime('%S'),
    }

    for token, value in replacements.items():
        filename = filename.replace(token, value)

    return f'{FORECAST_EXPID}.{FORECAST_COLLECTIONS[file_type]}.{filename}'


def r2d2(template_dict: Mapping, additional_collections: list = None) -> Mapping:

    cycle_dir = template_dict['cycle_dir']
    experiment_id = template_dict['experiment_id']

    r2d2 = {
        'fetch': {
            'an': [
                {'file_type': 'bkg',
                 'r2d2_model': 'geos_cf',
                 'filename': f'{cycle_dir}/bkg.%Y%m%dT%H%M%SZ.nc4'}
            ],
            'fc': [
                {'file_type': 'bkg',
                 'r2d2_model': 'geos_cf',
                 'filename': f'{cycle_dir}/bkg.%Y%m%dT%H%M%SZ.nc4'}
            ]
        },
        'store': {
            # Filenames are strftime patterns resolved with the analysis (cycle) time.
            # 'an' is the cube sphere analysis written by JEDI ('output' in the oops config) and
            # 'inc.latlon' is the lat-lon diagnostic increment of the first inner iteration written
            # by the online diagnostics (see varincrement1.py). Its grid follows the geometry.
            'an': [
                {'file_type': 'an',
                 'r2d2_model': 'geos_cf',
                 'filename': f'{cycle_dir}/{experiment_id}.analysis.%Y%m%d_%H%M%Sz.nc4'},
                {'file_type': 'inc.latlon',
                 'r2d2_model': 'geos_cf',
                 'filename': f'{cycle_dir}/{experiment_id}.increment-iter1.%Y%m%d_%H%M%Sz.nc4'},
            ],
            'fc': [
                {'file_type': file_type,
                 'filename': f'{cycle_dir}/{file_type}.%Y%m%dT%H%M%SZ.nc4',
                 'r2d2_model': 'geos_cf'}
                for file_type in forecast_collections(additional_collections)
            ]
        }
    }

    return r2d2
