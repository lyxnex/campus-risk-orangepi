#!/usr/bin/env bash
set -euo pipefail
umask 077

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
state="${RADAR_STATE_DIR:-$HOME/.local/share/campus-risk-radar}"
capture="$state/capture"
revision=bbc7ca91b653f1b19f53b7bbcd9d96dce0e95f99
upstream=https://github.com/naive0409/mmWAVE_radar.git
archive="${1:-}"

if [[ "$(uname -s)" != Linux || "$(uname -m)" != aarch64 || -z "$archive" || ! -r "$archive" ]]; then
    echo "Usage on Linux ARM64: bash deploy/install_radar_board.sh /path/to/orangepi_dual_radar_live.zip" >&2
    exit 2
fi

mkdir -p "$state/models"
python3 "$repo/edge/radar/import_models.py" "$archive" "$state/models"

if [[ ! -e "$capture" ]]; then
    git init --quiet "$capture"
    git -C "$capture" remote add origin "$upstream"
    git -C "$capture" fetch --depth=1 origin "$revision"
    git -C "$capture" checkout --quiet --detach FETCH_HEAD
elif [[ "$(git -C "$capture" config --get remote.origin.url)" == "$upstream" ]] &&
     [[ -z "$(git -C "$capture" status --porcelain)" ]] &&
     ! git -C "$capture" rev-parse --verify HEAD >/dev/null 2>&1; then
    # Resume an interrupted first fetch.
    git -C "$capture" fetch --depth=1 origin "$revision"
    git -C "$capture" checkout --quiet --detach FETCH_HEAD
fi
if [[ "$(git -C "$capture" rev-parse HEAD)" != "$revision" ]]; then
    echo "Unexpected capture checkout: $capture. Use a separate RADAR_STATE_DIR." >&2
    exit 2
fi

python3 -m venv "$state/.venv"
python="$state/.venv/bin/python"
"$python" -m pip install numpy==2.2.6 pyserial==3.5
"$python" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.9.1+cpu
"$python" -m pip check
RECORDER="$capture" RADAR_MODELS="$state/models" "$python" - <<'PY'
import os
from pathlib import Path
import sys

import numpy as np
import torch
from serial import Serial

sys.path.insert(0, os.environ['RECORDER'])
from radar_framing import FrameSyncer
from radar_parse import parse_frame, points_rows

root = Path(os.environ['RADAR_MODELS'])
for name in ('radhar_frames.ts', 'radhar_embedding.ts', 'xrf55_sparse_source.ts'):
    torch.jit.load(str(root/name), map_location='cpu').eval()
with np.load(root/'live_heads.npz', allow_pickle=False) as heads:
    if not {'rad_weight', 'xrf_weight'} <= set(heads.files):
        raise ValueError('Risk readout weights missing')
print('RADAR_INSTALL_OK', torch.__version__, np.__version__)
PY
"$python" "$capture/radar_smoke.py" --help >/dev/null
printf '采集器、环境和模型已安装到 %s\n' "$state"
