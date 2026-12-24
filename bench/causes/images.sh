#!/usr/bin/env bash
# Builds the container images. Package versions are those of the project at the commit where it
# pins them, and versions of that time where it does not.
set -eu
cd "$(dirname "$0")"
empty="$(mktemp -d)"
build() {
    docker build -q -f Dockerfile -t "causes-$1" --build-arg PYTHON="$2" \
        --build-arg APT="$3" --build-arg PIP="$4" "$empty"
}
build tm 3.12 "" "dbt-core==1.11.5 dbt-duckdb==1.10.0 duckdb==1.4.4"
build nba 3.11 "" "dbt-core==1.7.9 dbt-duckdb==1.7.2 duckdb==0.10.0 pandas==2.2.1 pyarrow==15.0.1 numpy==1.26.4 protobuf==4.25.3"
build synthea 3.12 "" "dbt-core==1.8.7 dbt-duckdb==1.8.0 dbt-adapters==1.7.0 dbt-common==1.10.0 duckdb==1.1.1"
build ppm 3.9 "default-jre-headless procps" "numpy==1.22.4 pandas==1.4.3 scipy==1.8.1 networkx==2.8.5 pycountry country_converter==0.7.7 xlrd seaborn==0.11.2 matplotlib==3.5.2 pyyaml requests geopy unidecode entsoe-py==0.5.4 deprecation tqdm openpyxl setuptools<70"
build opl 3.12 "" "dbt-core==1.12.8 dbt-duckdb==1.12.0 duckdb==2.0.1"
build covid20 3.7 "" "pandas==1.0.3 numpy==1.18.4 xlrd==1.2.0 termcolor==1.1.0 inquirer==2.6.3"
build covid22 3.9 "" "pandas==1.3.5 numpy==1.22.0 pytz termcolor==1.1.0"
build india 2.7 "" "xlrd==1.2.0 lxml==4.3.3 requests==2.21.0 python-dateutil==2.8.0"
build nfl 3.11 "" "dbt-core==1.8.6 dbt-duckdb==1.8.4 duckdb==1.1.0 pandas==2.0.0 pyarrow==15.0.2 numpy==1.26.4 protobuf==4.25.3"
