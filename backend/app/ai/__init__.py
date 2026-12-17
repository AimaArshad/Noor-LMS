"""AI building blocks for Noor LMS: handwriting OCR and grounded voice Q&A.

Everything here talks to a local Ollama server (offline, no API keys).
Each capability sits behind a small interface so a different engine can be
plugged in later without touching the rest of the app:

* ``ocr.OcrProvider``   reads a page image -> Markdown text + page description
* ``qa.QaEngine``       answers a question from retrieved passages, with page citations
* ``ollama_client``     the shared HTTP client (sync for Celery, async for FastAPI)
"""
