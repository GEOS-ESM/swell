# --------------------------------------------------------------------------------------------------
#  @package configuration
#
#  Class containing the configuration. This is a dictionary that is converted from
#  an input yaml configuration file. Various function are included for interacting with the
#  dictionary.
#
# --------------------------------------------------------------------------------------------------


from swell.utilities.swell_questions import QuestionList
import swell.configuration.question_defaults as qd
from swell.suites.base.suite_questions import common
from swell.suites.base.suite_attributes import suite_configs


# --------------------------------------------------------------------------------------------------

suite_name = 'hofx_cf'

hofx_cf = QuestionList(
    questions=[
        common,
        qd.swell_static_files(
            "/discover/nobackup/projects/gmao/geos_cf_dev/GEOS-CF3-dev/SwellStaticFiles"
            ),
        qd.start_cycle_point("2023-08-05T18:00:00Z"),
        qd.final_cycle_point("2023-08-05T18:00:00Z"),
        qd.jedi_build_method("use_existing"),
        qd.model_components(['geos_cf']),
        qd.check_for_obs(False)  # don't check empty for empty obs
    ],

    geos_cf=[
        qd.window_type("3D"),
        qd.window_length("PT6H"),
    ]
)

suite_configs.register(suite_name, 'hofx_cf', hofx_cf)

# --------------------------------------------------------------------------------------------------

hofx_cf_tier1 = QuestionList(
    questions=[
        hofx_cf
    ]
)

suite_configs.register(suite_name, 'hofx_cf_tier1', hofx_cf_tier1)

# --------------------------------------------------------------------------------------------------

# HofX of WOUDC ozonesondes (evaluation only: `monitoring only: true` in
# observations/ozonesonde.yaml). The sondes must first be ingested into R2D2
# with the ingest_obs_cf suite for the same cycles; most windows have no
# sonde, which GetObservations and the HofX handle as empty obs.
hofx_cf_ozonesonde = QuestionList(
    questions=[
        hofx_cf,
        qd.start_cycle_point("2025-03-01T12:00:00Z"),
        qd.final_cycle_point("2025-03-01T12:00:00Z"),
    ],
    geos_cf=[
        qd.observations(['ozonesonde']),
    ]
)

suite_configs.register(suite_name, 'hofx_cf_ozonesonde', hofx_cf_ozonesonde)

# --------------------------------------------------------------------------------------------------
