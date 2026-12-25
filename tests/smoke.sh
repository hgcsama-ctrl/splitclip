#!/usr/bin/env bash
# Install a built wheel into an empty environment and use it the way a new user would.
set -euo pipefail
wheel=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
work=$(mktemp -d)
cd "$work"
python3 -m venv env
bin=$work/env/bin
"$bin/pip" install -q "$wheel"

"$bin/splitclip" --version
"$bin/splitclip" doctor
"$bin/splitclip" skill | grep -q "splitclip brief"
"$bin/splitclip" demo -o demo
"$bin/splitclip" audit demo/demo.mp4

# The editor page is inside the package and the server answers.
SPLITCLIP_HOME=$work/home "$bin/splitclip" ui --no-browser --json > ui.txt &
server=$!
trap 'kill $server; rm -rf "$work"' EXIT
for _ in $(seq 50); do [ -s ui.txt ] && break; sleep 0.2; done
url=$("$bin/python" -c 'import json; print(json.loads(open("ui.txt").readline())["url"].split("#")[0])')
curl -fsS -o page.html "$url"  # a pipe into `grep -q` would break off a long page
grep -q "<title>splitclip" page.html
echo "the package works"
