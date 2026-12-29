"""Download the offline Urdu voice (run once, needs internet).

    docker compose exec worker python -m app.ai.download_urdu_voice

Files land in URDU_TTS_DIR (the Piper voices volume, so backend and worker
both see them and they survive rebuilds):

* matcha_tts.onnx, vocab.json  <- AhsanTalal/urdu-matcha-tts (Apache-2.0;
  trained on UrduSpeech from AI4Bharat Rasa, CC-BY-4.0)
* vocos-mel-22khz.onnx         <- BSC-LT/vocos-mel-22khz (Apache-2.0)
"""

from __future__ import annotations

import shutil
import sys

from huggingface_hub import hf_hub_download, list_repo_files

from app.ai.urdu_tts import MATCHA_FILE, VOCAB_FILE, VOCODER_FILE
from app.core.config import settings

ACOUSTIC_REPO = "AhsanTalal/urdu-matcha-tts"
VOCODER_REPO = "BSC-LT/vocos-mel-22khz"


def main() -> int:
    dest = settings.URDU_TTS_DIR
    dest.mkdir(parents=True, exist_ok=True)
    for repo, name, target in (
        (ACOUSTIC_REPO, MATCHA_FILE, MATCHA_FILE),
        (ACOUSTIC_REPO, VOCAB_FILE, VOCAB_FILE),
    ):
        print(f"Downloading {repo}/{name} ...")
        shutil.copyfile(hf_hub_download(repo, name), dest / target)

    onnx_files = [f for f in list_repo_files(VOCODER_REPO) if f.endswith(".onnx")]
    if not onnx_files:
        print(f"No ONNX vocoder found in {VOCODER_REPO}", file=sys.stderr)
        return 1
    print(f"Downloading {VOCODER_REPO}/{onnx_files[0]} ...")
    shutil.copyfile(hf_hub_download(VOCODER_REPO, onnx_files[0]), dest / VOCODER_FILE)
    print(f"Done. Urdu voice files are in {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
