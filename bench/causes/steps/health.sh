dbt seed --profiles-dir /steps/health
dbt run --profiles-dir /steps/health --select "+$TABLE"
python /steps/export.py /work/out.db "$TABLE"
