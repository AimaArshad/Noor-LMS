"""Listening test: speak a sentence (Urdu, English or mixed) to an MP3 file.

    docker compose exec worker python -m app.ai.urdu_say "یہ ایک آزمائشی جملہ ہے۔ Python میں loop کیا ہے؟" /tmp/test.mp3
    docker compose cp worker:/tmp/test.mp3 .
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path


async def _main(text: str, out: Path) -> None:
    from app.ai.urdu_tts import inline_english, split_by_script
    from app.services.tts_service import TTSService

    for run in inline_english(split_by_script(text)):
        print(f"  {'Urdu voice   ' if run.lang == 'ur' else 'English voice'}: {run.text.strip()}")
    started = time.monotonic()
    mp3 = await TTSService().synthesize(text)
    out.write_bytes(mp3)
    print(f"Wrote {out} ({len(mp3) // 1024} KB) in {time.monotonic() - started:.1f}s")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    asyncio.run(_main(sys.argv[1], Path(sys.argv[2])))
