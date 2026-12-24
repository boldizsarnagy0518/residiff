"""Downloads the raw football data that the old version of cases 1, 4 and 12 used.

    python bench/causes/get_football.py TARGET_FOLDER

The files are in the public store of the project. The two hashes are those in
data/raw/*.dvc at commit 0804a91^, 3232e48^ and e8a1976^.
"""

import concurrent.futures as futures
import json
import os
import sys
import urllib.request

STORE = "https://pub-e682421888d945d684bcae8890b0ec20.r2.dev/dvc/files/md5/"
SOURCES = {
    "transfermarkt-scraper": "1a3fe77fea04e24845b6ba9d5d471b1b.dir",
    "transfermarkt-api": "700957fff035e1048d988fdc954f8c09.dir",
}
NEEDED = ("games", "game_lineups", "clubs", "players", "market_values", "transfers")


def get(md5, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        request = urllib.request.Request(STORE + md5[:2] + "/" + md5[2:], headers={"User-Agent": "curl/8"})
        with urllib.request.urlopen(request, timeout=300) as source, open(path + ".part", "wb") as target:
            while block := source.read(1 << 20):
                target.write(block)
        os.replace(path + ".part", path)


target = sys.argv[1]
jobs = []
for name, md5 in SOURCES.items():
    listing = f"{target}/{name}.dir.json"
    get(md5, listing)
    with open(listing) as file:
        entries = json.load(file)
    jobs += [
        (e["md5"], f"{target}/{name}/{e['relpath']}") for e in entries if any(n in e["relpath"] for n in NEEDED)
    ]
with futures.ThreadPoolExecutor(8) as pool:
    list(pool.map(lambda job: get(*job), jobs))
print(len(jobs), "files")
