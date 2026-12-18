#!/usr/bin/env bash
# Start one capture session through the existing radar acquisition project.
set -euo pipefail
umask 077

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
state="${RADAR_STATE_DIR:-$HOME/.local/share/campus-risk-radar}"
project="${RADAR_PROJECT:-$state/capture}"
infer_python="${RADAR_INFER_PYTHON:-$state/.venv/bin/python}"
capture_python="${RADAR_CAPTURE_PYTHON:-$infer_python}"
models="${RADAR_MODEL_DIR:-$state/models}"
cfg_sha=cea2a84aeed62d3a65850b85e0d6eafea23cb44402afb72deb811e9a4cde3cdc

if (( $# < 3 )); then
    echo "Usage: bash radar_trial.sh BATCH {empty-cal|empty-check|stand-check|shadow|live} SECONDS [CENTER_URL TOKEN_FILE]" >&2
    exit 2
fi
batch="$(realpath -m -- "$1")"
mode="$2"
seconds="$3"
case "$mode" in
    empty-cal|empty-check|stand-check|shadow|live) ;;
    *) echo "Unknown capture type: $mode" >&2; exit 2 ;;
esac
[[ "$seconds" =~ ^[1-9][0-9]*$ ]]
mkdir -p -- "$batch"
if [[ ! -e "$batch/radar.cfg" ]]; then
    cp -- "$here/configs/radar.cfg" "$batch/radar.cfg"
fi
printf '%s  %s\n' "$cfg_sha" "$batch/radar.cfg" | sha256sum -c -
if [[ "$mode" == live ]]; then
    [[ $# -eq 5 && -r "$5" ]]
    if ! [[ "${RADAR_DEVICE_ID:-}" =~ ^[a-zA-Z0-9_.-]{1,64}$ && "${RADAR_SITE_ID:-}" =~ ^site-[1-9][0-9]{0,3}$ ]]; then
        echo "Set RADAR_DEVICE_ID and RADAR_SITE_ID from the center registry" >&2
        exit 2
    fi
    for name in empty-cal empty-check stand-check; do
        [[ -r "$batch/$name/status.json" ]]
    done
fi

if [[ "$mode" == shadow || "$mode" == live ]]; then
    capture="$(mktemp -d "$batch/$mode-XXXXXX")"
else
    capture="$batch/$mode"
    mkdir -- "$capture"
fi
"$capture_python" - "$here/configs/capture.example.json" "$capture" <<'PY'
import json
from pathlib import Path
import sys

template, capture = map(Path, sys.argv[1:])
config = json.loads(template.read_text(encoding='utf-8-sig'))
config.update(cfg_path=str(capture.parent/'radar.cfg'), out_dir=str(capture/'data'),
              status_file=str(capture/'status.json'), raw_enabled=True)
(capture/'capture.json').write_text(json.dumps(config, indent=2), encoding='utf-8')
PY

printf '采集目录 %s\n' "$capture"
capture_args=(--config "$capture/capture.json" --seconds "$seconds")
if [[ "$mode" != shadow && "$mode" != live ]]; then
    "$capture_python" -u "$project/radar_smoke.py" "${capture_args[@]}" 2>&1 | tee "$capture/capture.log"
    exit
fi

"$capture_python" -u "$project/radar_smoke.py" "${capture_args[@]}" >"$capture/capture.log" 2>&1 &
pid=$!
stop_capture() {
    if kill -0 "$pid" 2>/dev/null; then
        kill -TERM "$pid" 2>/dev/null || true
        wait "$pid" || true
    fi
}
trap stop_capture EXIT
trap 'exit 130' INT TERM
for ((attempt=0; attempt<150; attempt++)); do
    [[ -s "$capture/status.json" ]] && compgen -G "$capture/data/radar_raw/*.bin" >/dev/null && break
    if ! kill -0 "$pid" 2>/dev/null; then
        tail -n 30 "$capture/capture.log"
        exit 1
    fi
    sleep .2
done
if ! [[ -s "$capture/status.json" ]] || ! compgen -G "$capture/data/radar_raw/*.bin" >/dev/null; then
    tail -n 30 "$capture/capture.log"
    exit 1
fi
args=(--capture-project "$project" --capture "$capture" --models "$models" --threads 3 --seconds "$((seconds+30))")
if [[ "$mode" == live ]]; then
    args+=(--empty-cal "$batch/empty-cal" --empty-check "$batch/empty-check" --stand-check "$batch/stand-check"
           --center-url "$4" --token-file "$5" --outbox "$state/outbox"
           --device "$RADAR_DEVICE_ID" --site "$RADAR_SITE_ID")
fi
export OMP_NUM_THREADS=3 OPENBLAS_NUM_THREADS=1
taskset -c 4,5,6 "$infer_python" -u "$here/run_dual_radar_live.py" "${args[@]}" | tee "$capture/screening.jsonl"
wait "$pid"
