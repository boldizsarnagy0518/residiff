dbt run --profiles-dir /steps/football --select "+$TABLE"
python /steps/export.py duck.db "$TABLE"
