"""Turn an upload into page images for OCR, one page at a time.

Supported uploads
-----------------
* a single photo or scan: JPG, PNG, WEBP  -> 1 page
* a ZIP of photos (one per page)          -> pages in natural file-name order
                                              (page2.jpg before page10.jpg)
* a scanned PDF (no selectable text)      -> one image per PDF page

Pages are produced lazily (a generator) so page 1 can be read and spoken while
later pages are still waiting: the first audio does not wait for the whole file.

Every image is downscaled so its longest side is at most ``OCR_MAX_IMAGE_SIDE``
pixels. The vision model's work grows with the pixel count, so this is the
single biggest speed lever on a CPU; 1280 px keeps phone photos of handwriting
legible.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator

from app.core.config import settings

IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
ZIP_MIMES = {"application/zip"}
_IMAGE_EXT_RE = re.compile(r"\.(jpe?g|png|webp)$", re.IGNORECASE)


class PageImageError(ValueError):
    """The upload has no usable page images."""


def is_image_upload(mime: str) -> bool:
    """True when the upload must go through OCR without trying text extraction."""
    return mime.lower() in IMAGE_MIMES | ZIP_MIMES


def _natural_key(name: str) -> list[object]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def zip_image_names(data: bytes) -> list[str]:
    """Image files inside a ZIP, in natural order, skipping folders and macOS junk."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [
                n for n in zf.namelist()
                if _IMAGE_EXT_RE.search(n) and not n.endswith("/")
                and "__MACOSX/" not in n and not n.rsplit("/", 1)[-1].startswith(".")
            ]
    except zipfile.BadZipFile as exc:
        raise PageImageError("The ZIP file is damaged") from exc
    # Sort by file name (page2 before page10), then by folder, so folders do not reorder pages.
    return sorted(names, key=lambda n: (_natural_key(n.rsplit("/", 1)[-1]), n))


def normalise_image(raw: bytes, max_side: int | None = None) -> bytes:
    """Fix phone rotation, convert to RGB, shrink to *max_side*, return PNG bytes."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    max_side = max_side or settings.OCR_MAX_IMAGE_SIDE
    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)  # phone photos are often stored sideways
    except (UnidentifiedImageError, OSError) as exc:
        raise PageImageError("A page image could not be opened") from exc
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))  # keeps aspect ratio, never enlarges
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def count_pages(data: bytes, mime: str) -> int:
    mime = mime.lower()
    if mime in IMAGE_MIMES:
        return 1
    if mime in ZIP_MIMES:
        return len(zip_image_names(data))
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        return len(pdf)
    finally:
        pdf.close()


def iter_page_images(data: bytes, mime: str, max_pages: int | None = None) -> Iterator[bytes]:
    """Yield one normalised PNG per page, in reading order."""
    mime = mime.lower()
    limit = max_pages or settings.OCR_MAX_PAGES

    if mime in IMAGE_MIMES:
        yield normalise_image(data)
        return

    if mime in ZIP_MIMES:
        names = zip_image_names(data)
        if not names:
            raise PageImageError("The ZIP file contains no JPG, PNG or WEBP images")
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for name in names[:limit]:
                yield normalise_image(zf.read(name))
        return

    # Scanned PDF: render each page. Scale so the longest side is ~OCR_MAX_IMAGE_SIDE.
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        for i in range(min(len(pdf), limit)):
            page = pdf[i]
            width, height = page.get_size()  # PDF points (1/72 inch)
            scale = settings.OCR_MAX_IMAGE_SIDE / max(width, height, 1)
            bitmap = page.render(scale=scale)
            out = io.BytesIO()
            bitmap.to_pil().convert("RGB").save(out, format="PNG")
            page.close()
            yield out.getvalue()
    finally:
        pdf.close()
