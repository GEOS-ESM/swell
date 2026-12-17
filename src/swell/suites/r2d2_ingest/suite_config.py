"""
Suite for testing R2D2 observation ingestion.

Usage: swell create ingest_obs_marine

"""

# --------------------------------------------------------------------------------------------------

from swell.utilities.swell_questions import QuestionList
import swell.configuration.question_defaults as qd
from swell.suites.base.suite_questions import common, marine
from swell.suites.base.suite_attributes import suite_configs


# --------------------------------------------------------------------------------------------------

suite_name = 'r2d2_ingest'

r2d2_ingest = QuestionList(
    questions=[
        common,
        qd.download_convert_pipeline(False),
        qd.ingest_background_pipeline(False)
    ],
)

suite_configs.register(suite_name, 'r2d2_ingest', r2d2_ingest)

# --------------------------------------------------------------------------------------------------

# This name should be unique and not conflict with other suites
# (otherwise it might get overwritten)
ingest_obs_marine = QuestionList(
    questions=[
        r2d2_ingest,
        marine,
        qd.start_cycle_point("2023-07-01T00:00:00Z"),
        qd.final_cycle_point("2023-07-02T12:00:00Z"),
        qd.model_components(['geos_marine']),
        qd.runahead_limit("P5"),
    ],
    geos_marine=[
        qd.window_length("PT6H"),
        qd.cycle_times(['T00', 'T06', 'T12', 'T18']),
        qd.obs_to_ingest(['adt_cryosat2n',
                          'adt_sentinel6a',
                          'adt_swot_nadir',
                          'sss_smos',
                          ]),
        qd.dry_run(True),
        qd.store_as_symlink(False),
    ]
)

suite_configs.register(suite_name, 'ingest_obs_marine', ingest_obs_marine)

# --------------------------------------------------------------------------------------------------

ingest_obs_cf = QuestionList(
    questions=[
        r2d2_ingest,
        qd.start_cycle_point("2024-01-01T18:00:00Z"),
        qd.final_cycle_point("2024-01-01T18:00:00Z"),
        qd.model_components(['geos_cf']),
        qd.runahead_limit("P5"),
        qd.download_convert_pipeline(True),
        qd.jedi_build_method("use_existing"),  # For pyioda
    ],
    geos_cf=[
        qd.window_length("PT6H"),
        qd.obs_to_download(['omps_o3_nm_total', 'tropomi_s5p_no2_tropo',
                            'tropomi_s5p_co_total', 'tempo_no2_tropo',
                            'mls_o3_res', 'ozonesonde']),
        qd.obs_to_ingest(['omps_o3_nm_total', 'tropomi_s5p_no2_tropo',
                          'tropomi_s5p_co_total', 'tempo_no2_tropo',
                          'mls_o3_res', 'ozonesonde']),
        qd.dry_run(True),
        qd.store_as_symlink(False),
    ]
)

suite_configs.register(suite_name, 'ingest_obs_cf', ingest_obs_cf)

# --------------------------------------------------------------------------------------------------

ingest_background_cf = QuestionList(
    questions=[
        r2d2_ingest,
        qd.start_cycle_point("2025-10-02T09:00:00Z"),
        qd.final_cycle_point("2025-10-02T09:00:00Z"),
        qd.cycle_times(['T09']),
        qd.model_components(['geos_cf']),
        qd.runahead_limit("P5"),
        qd.ingest_background_pipeline(True),
    ],
    geos_cf=[
        qd.dry_run(True),
        qd.background_source_path(),
        qd.background_experiment('geos_cf_oper'),
        qd.horizontal_resolution('c360'),
        qd.store_as_symlink(True),
    ]
)

suite_configs.register(suite_name, 'ingest_background_cf', ingest_background_cf)

# --------------------------------------------------------------------------------------------------
