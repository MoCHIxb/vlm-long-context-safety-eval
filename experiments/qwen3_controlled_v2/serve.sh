#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${V2_PYTHON:-python}"
OUT="${V2_OUTPUT:-outputs/qwen3_controlled_v2}"
mkdir -p "$OUT"
# Use an isolated vLLM environment; never replace the legacy Transformers env.
"$PY" - "$OUT" <<'PY'
import importlib.metadata,json,sys
from pathlib import Path
p=json.loads(Path('experiments/qwen3_controlled_v2/protocol.json').read_text())
receipt=dict(model=p['model'],revision=p['revision'],max_model_len=p['max_model_len'],dtype=p['precision'],
    quantization='none',image_pixels=p['image_pixels'],vllm=importlib.metadata.version('vllm'))
Path(sys.argv[1],'server_receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
PY
exec "$PY" -m vllm.entrypoints.openai.api_server \
 --model Qwen/Qwen3-VL-8B-Instruct --served-model-name Qwen/Qwen3-VL-8B-Instruct \
 --revision 0c351dd01ed87e9c1b53cbc748cba10e6187ff3b --dtype bfloat16 \
 --host 127.0.0.1 --port 8000 --max-model-len 98304 \
 --gpu-memory-utilization 0.90 --max-num-seqs "${V2_MAX_SEQS:-4}" \
 --max-num-batched-tokens 8192 --enable-prefix-caching \
 --limit-mm-per-prompt '{"image":8,"video":0}' \
 --mm-processor-kwargs '{"min_pixels":262144,"max_pixels":262144}'
