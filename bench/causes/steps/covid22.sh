export OWID_COVID_PROJECT_DIR=/work PYTHONPATH=/work/scripts/src
mkdir -p public/data/jhu
# Case 9 checks that these are set. The steps that use them are left out.
touch empty.yaml
export OWID_COVID_CONFIG=/work/empty.yaml OWID_COVID_SECRETS=/work/empty.yaml
python /steps/covid22.py
cp "public/data/jhu/COVID-19 - Johns Hopkins University.csv" result.csv
