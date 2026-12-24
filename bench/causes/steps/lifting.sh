export OPL_DATA_DIR=/data
dbt run --profiles-dir /steps/lifting --select +int_attempt_checks
python /steps/export.py /work/out.db int_attempt_checks
