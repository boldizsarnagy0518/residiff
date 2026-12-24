mkdir -p public/data/ecdc
cd scripts/scripts
python - <<'PY'
import ecdc
name = "latest.csv"  # the default choice of the script
assert ecdc.check_data_correctness(name)
assert ecdc.export(name)
PY
cp "/work/public/data/ecdc/COVID-2019 - ECDC (2020).csv" /work/result.csv
