mkdir -p ../data/data_catalog
dbt run --profiles-dir . --threads 1 --select +nfl_elo_rollforward
python /steps/export.py ../data/data_catalog/mdsbox.duckdb nfl_elo_rollforward
