#!/usr/bin/env bash
# The load-test runner: fresh world → k6 score-entry burst → summary.
# Usage: infra/load/run_load.sh [k6-script]
set -e
REPO=/home/recoding/markbook
K6=$HOME/k6/k6-v1.4.0-linux-amd64/k6
SCRIPT="${1:-$REPO/infra/load/score-entry.js}"

cd "$REPO/apps/api"
MARKBOOK_USER_RATE_LIMIT_PER_WINDOW=0 \
MARKBOOK_SENSITIVE_RATE_LIMIT_PER_WINDOW=0 \
  .venv/bin/python "$REPO/infra/load/seed_load.py" > "$REPO/infra/load/world.json"
echo "world seeded: $(python3 -c "import json;w=json.load(open('$REPO/infra/load/world.json'));print(w['tag'], len(w['subject_enrolment_ids']),'enrolments')")"

"$K6" run --env WORLD="$REPO/infra/load/world.json" "$SCRIPT"
