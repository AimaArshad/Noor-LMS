# OCR integration (extraction contract)

Text for the study assistant comes from `get_or_extract_text(db, file_id)` in
`backend/app/services/text_extraction_service.py`. Order of preference:

1. A `file_extractions` row with non-empty text (a cache, or text written by OCR).
2. Born-digital extraction (PDF text layer, DOCX, PPTX, TXT).
3. OCR, only when born-digital text is missing or under 40 characters.

If nothing is found, an empty row is stored and the API answers
`422 "extraction unavailable"`. A later call retries, so OCR can fix it once it exists.

## The OCR contract (owned by the OCR teammate)

`backend/app/services/ocr_service.py` must expose:

```python
async def extract_text(data: bytes, mime_type: str) -> str   # a plain def also works
```

* Returns `""` when nothing is found.
* Raises `RuntimeError` if tesseract or poppler is not installed.
* The caller never crashes: `ImportError` / `RuntimeError` log a warning, any other
  exception is logged and ignored, and born-digital text is used instead.
* Only `text_extraction_service._try_ocr` calls this module.

## `file_extractions` table

| column | type | notes |
| --- | --- | --- |
| `file_id` | UUID PK, FK `files.id` ON DELETE CASCADE | one row per file |
| `extracted_text` | TEXT, nullable | |
| `language` | VARCHAR(8), nullable | `"en"` for now |
| `char_count` | INT, nullable | |
| `created_at` | TIMESTAMPTZ | server default `now()` |

`get_or_extract_text()` reads and writes it (an upsert, safe for concurrent requests).

## Merge-day checklist (for whoever merges second)

1. `alembic heads`. If there are two heads:
   `alembic merge -m "merge extraction branches" <head1> <head2>`.
2. Keep ONE `FileExtraction` model class and ONE `file_extractions` table
   (the migration here skips creation if the table already exists).
3. If the teammate's function name or signature differs, adapt only the single call in
   `text_extraction_service._try_ocr`.
4. Run `python -m pytest -q` and `python -m alembic check`.
