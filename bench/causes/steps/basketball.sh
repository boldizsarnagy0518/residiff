export MELTANO_PROJECT_ROOT=/work DBT_DUCKDB_PATH=/work/out.db
dbt run --profiles-dir . --threads 1 --select +nba_elo_rollforward
python /steps/export.py /work/out.db nba_elo_rollforward
