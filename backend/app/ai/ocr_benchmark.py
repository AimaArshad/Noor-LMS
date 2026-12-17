"""Side-by-side OCR test: speed AND accuracy for different settings.

Run inside the worker container (it has the model client and image tools)::

    docker compose cp page.pdf worker:/tmp/page.pdf
    docker compose exec worker python -m app.ai.ocr_benchmark /tmp/page.pdf --sizes 1280,1024 --threads 0,4

For every combination it reads the same page, prints where the time went, and
compares the words with the first run (the reference). A setting is only safe
to adopt when its words match the reference.

``--base-url`` points at another Ollama server, e.g. Ollama installed natively
on Windows (it can use the Intel GPU) at http://host.docker.internal:11434.
"""

from __future__ import annotations

import argparse
import difflib
import mimetypes
import re
import sys
import time
from pathlib import Path

from app.ai.ocr import OcrPage, OllamaVisionOcr
from app.ai.ollama_client import OllamaClient, OllamaError, describe_timings
from app.ai.page_images import iter_page_images
from app.core.config import settings


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def compare(reference: str, other: str) -> tuple[float, list[str]]:
    """Word similarity (0-100) and a short list of the differences."""
    a, b = _words(reference), _words(other)
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    diffs = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            diffs.append(f"{' '.join(a[i1:i2]) or '-'}  ->  {' '.join(b[j1:j2]) or '-'}")
    return round(matcher.ratio() * 100, 1), diffs


def _page_image(data: bytes, mime: str, page: int) -> bytes:
    for i, image in enumerate(iter_page_images(data, mime)):
        if i == page - 1:
            return image
    raise SystemExit(f"The file has fewer than {page} pages")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="image, ZIP or scanned PDF")
    ap.add_argument("--page", type=int, default=1, help="page to test (default 1)")
    ap.add_argument("--sizes", default=str(settings.OCR_MAX_IMAGE_SIDE), help="longest image side(s), e.g. 1280,1024")
    ap.add_argument("--threads", default="0", help="CPU thread count(s); 0 = Ollama's choice, e.g. 0,4,8")
    ap.add_argument("--base-url", default=settings.OLLAMA_BASE_URL)
    ap.add_argument("--show-text", action="store_true", help="print every transcript in full")
    args = ap.parse_args(argv)

    path = Path(args.file)
    data = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    client = OllamaClient(base_url=args.base_url)
    ocr = OllamaVisionOcr(client=client)

    reference: OcrPage | None = None
    print(f"Model {ocr.model} at {args.base_url}, page {args.page} of {path.name}\n")
    for size in [int(x) for x in args.sizes.split(",")]:
        for threads in [int(x) for x in args.threads.split(",")]:
            settings.OCR_MAX_IMAGE_SIDE = size
            settings.OLLAMA_NUM_THREAD = threads
            label = f"size {size}px, threads {threads or 'auto'}"
            image = _page_image(data, mime, args.page)

            started = time.monotonic()
            client.warm_up(ocr.model)  # (re)loads with these settings; not counted below
            load = time.monotonic() - started

            started = time.monotonic()
            first_chunk = None
            page: OcrPage | None = None
            try:
                for item in ocr.stream_page(image, args.page):
                    if isinstance(item, OcrPage):
                        page = item
                    elif first_chunk is None:
                        first_chunk = time.monotonic() - started
            except OllamaError as exc:
                print(f"== {label}: FAILED {exc}\n")
                continue
            total = time.monotonic() - started
            assert page is not None

            print(f"== {label}")
            print(f"   load {load:.1f}s | first paragraph {first_chunk or total:.1f}s | whole page {total:.1f}s")
            print(f"   {describe_timings(page.timings)}")
            if reference is None:
                reference = page
                print("   (reference run)")
            else:
                score, diffs = compare(reference.markdown, page.markdown)
                print(f"   words matching the reference: {score}%")
                for d in diffs[:15]:
                    print(f"     {d}")
                if len(diffs) > 15:
                    print(f"     ... {len(diffs) - 15} more differences")
            if args.show_text or page is reference:
                print("   --- text ---")
                print("   " + page.markdown.replace("\n", "\n   "))
                print(f"   --- picture: {page.page_description or 'none'} | legibility: {page.legibility}")
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
