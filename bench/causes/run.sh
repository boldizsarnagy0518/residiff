#!/usr/bin/env bash
# Runs the old and the new version of one case in a container and writes their result.* files.
#   bash bench/causes/run.sh 01
# "again" is a second run of the old version. It has to give the same table as "old". If not,
# some of the differences come from chance and not from the code.
# The code of both versions and the input are in bench/data/causes (see PROTOCOL.txt).
set -eu
export MSYS_NO_PATHCONV=1
root="$(cd "$(dirname "$0")/../data/causes" && (pwd -W 2>/dev/null || pwd))"
here="$(cd "$(dirname "$0")" && (pwd -W 2>/dev/null || pwd))"
case_id="$1"
versions="${2:-old new again}"

# box IMAGE VERSION FOLDER SCRIPT [docker options]: no network, no privileges.
box() {
    local image="$1" version="$2" folder="$3" script="$4"; shift 4
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
        --memory "${MEMORY:-2300m}" --cpus 3 --pids-limit 512 -e PYTHONHASHSEED=0 -e DO_NOT_TRACK=1 "$@" \
        -v "$root/$case_id/$version:/work" -v "$here/steps:/steps:ro" -w "/work/$folder" \
        "causes-$image" bash -eu "/steps/$script"
}

# deps IMAGE VERSION FOLDER: installs dbt packages. The only step with a network.
deps() {
    docker run --rm --cap-drop ALL --security-opt no-new-privileges -e DO_NOT_TRACK=1 \
        -v "$root/$case_id/$2:/work" -v "$here/steps:/steps:ro" -w "/work/$3" \
        "causes-$1" dbt deps --profiles-dir "${4:-.}" --quiet
}

both() {
    for version in $versions; do
        "$@" "$version" > "$root/$case_id/$version.log" 2>&1 &
    done
    wait
    for version in $versions; do echo "$case_id $version: $(tail -n 1 "$root/$case_id/$version.log")"; done
}

football() {
    mkdir -p "$root/$case_id/$1/data/raw" "$root/$case_id/$1/data/prep"
    deps tm "$1" dbt
    box tm "$1" dbt football.sh -e "TABLE=$table" -v "$root/tm_raw:/work/data/raw:ro"
}
basketball() { deps nba "$1" transform; box nba "$1" transform basketball.sh; }
health() { deps synthea "$1" . /steps/health; box synthea "$1" . health.sh -e "TABLE=$table"; }
plants() { box ppm "$1" . plants.sh -v "$root/opsd:/opsd:ro"; }

lifting() { box opl "$1" transform lifting.sh -v "$root/opl_raw:/data:ro"; }
covid22() { box covid22 "$1" . covid22.sh; }
covid20() { box covid20 "$1" . covid20.sh; }
american_football() { deps nfl "$1" transform; box nfl "$1" transform american_football.sh; }
india() { box india "$1" . india.sh; }

[ -d "$root/$case_id/again" ] || cp -r "$root/$case_id/old" "$root/$case_id/again"

case "$case_id" in
    01) table=games; both football ;;
    02) cp -r "$root/02/old/data/." "$root/02/new/data/"; both basketball ;;  # the commit also added games
    03) table=condition_occurrence; both health ;;
    04) table=player_valuations; both football ;;
    05) table=payer_plan_period; both health ;;
    06) both plants ;;
    07) both lifting ;;
    08 | 09) both covid22 ;;
    10) both india ;;
    11) both covid20 ;;
    12) table=games; both football ;;
    R1) both american_football ;;
    *) echo "unknown case $case_id"; exit 2 ;;
esac
