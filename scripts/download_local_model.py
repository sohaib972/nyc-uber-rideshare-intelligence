"""Optional llama.cpp model download. Use Ollama setup in README as the simpler path.
Usage: python scripts/download_local_model.py
This downloads model weights, not a platform-specific executable.
"""

import hashlib
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
url = "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
target = ROOT / "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
target.parent.mkdir(exist_ok=True)
if not target.exists():
    temp = target.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=180) as r, temp.open("wb") as f:
        while chunk := r.read(2**20):
            f.write(chunk)
    temp.replace(target)
h = hashlib.sha256()
with target.open("rb") as f:
    while chunk := f.read(2**20):
        h.update(chunk)
(target.parent / "qwen_manifest.json").write_text(
    json.dumps(
        {
            "url": url,
            "bytes": target.stat().st_size,
            "sha256": h.hexdigest(),
            "model": "Qwen2.5-1.5B-Instruct Q4_K_M",
            "license": "Apache-2.0; see original model repository",
        },
        indent=2,
    )
)
print(target)
