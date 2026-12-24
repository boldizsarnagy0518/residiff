[ -e committed.csv ] || mv source_databases_csv/database_IND.csv committed.csv
cd build_databases
python build_database_IND.py
cp ../source_databases_csv/database_IND.csv /work/result.csv
