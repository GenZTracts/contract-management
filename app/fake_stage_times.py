"""TEMPORARY sample figures for the "days at each approval stage" graph on the Dashboard.

NOTHING HERE IS REAL. The app does not yet record when a contract enters or leaves a
stage, so there is nothing to average.

To use real figures: record each stage's start and finish, work out the averages, pass
them to build_stage_times(), then delete this file and the lines marked "TEMPORARY" in
app/main.py, and the "Sample data" note in app/templates/_stage_times.html.
"""

from app import workflow as wf

SAMPLE_STAGE_DAYS = {
    wf.PRE_CONTRACT["name"]: [1.0, 3.5, 5.0, 8.0, 1.5, 0.5],
    wf.CONTRACT["name"]: [2.0, 3.0, 6.5, 0.5, 7.0, 4.0, 3.0, 1.0, 0.5],
}
