"""Celery application factory for EduConnect background workers.

Design decisions
----------------
* JSON serializer — no pickle: safe, human-readable, language-agnostic.
* ``acks_late=True`` — the task is acknowledged *after* it finishes; a
  worker crash re-queues the task rather than silently dropping it.
* ``worker_prefetch_multiplier=1`` — one task at a time per worker process;
  avoids head-of-line blocking when a slow task is in-flight.
* Soft + hard time limits — tasks must not run forever.
* The broker URL defaults to ``REDIS_URL`` (same Redis, different DB) so the
  dev setup requires no extra services.

Import path
-----------
Run the worker from the ``backend/`` directory::

    celery -A app.worker.celery_app worker --loglevel=info

Auto-discovery imports ``app.worker.tasks.*`` so all ``@celery_app.task``
decorated functions in that package are registered automatically.
"""

from __future__ import annotations

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "educonnect",
    broker=settings.CELERY_BROKER_URL,
    # Result backend is not used yet; set to None to avoid unnecessary Redis
    # round-trips.  Enable when task results are needed.
    backend=None,
    include=[
        "app.worker.tasks.system",
        "app.worker.audiobook_tasks",
    ],
)

celery_app.conf.update(
    # Serialization
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    # Reliability
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    # Time limits (seconds): soft sends SIGTERM so the task can clean up;
    # hard sends SIGKILL after an additional 30 s.
    task_soft_time_limit=300,   # 5 minutes
    task_time_limit=330,        # 5 minutes + 30 s grace
    # Broker: keep unacknowledged tasks visible for 12 h (longer than the audiobook task limit)
    broker_transport_options={"visibility_timeout": 43200},
    # Timezone
    timezone="UTC",
    enable_utc=True,
    # Per-task overrides: audiobook.build can run for up to 6 hours
    task_annotations={
        "audiobook.build": {
            "soft_time_limit": 21600,  # 6 hours
            "time_limit": 21900,       # 6 hours + 5 min grace
        }
    },
)



# --------------------------------------------------------------------------- #
# Keep the vision model warm
# --------------------------------------------------------------------------- #
# Loading qwen3-vl into RAM takes several seconds on a laptop CPU. The worker
# loads it as soon as it starts (and Ollama keeps it loaded), so the first
# upload after a restart does not pay that cost. Runs in a background thread
# and retries while the ollama container is still starting.
from celery.signals import worker_process_init, worker_ready


def warm_up_ocr_model(attempts: int = 10, wait_seconds: float = 6.0) -> bool:
    import logging
    import time

    from app.ai.ollama_client import OllamaClient

    log = logging.getLogger("educonnect.warm_up")
    client = OllamaClient()
    for attempt in range(1, attempts + 1):
        started = time.monotonic()
        if client.warm_up(settings.OCR_MODEL):
            log.info("Model %s is loaded and warm (%.1fs)", settings.OCR_MODEL, time.monotonic() - started)
            return True
        if attempt < attempts:
            time.sleep(wait_seconds)
    log.warning("Could not warm up %s; the first upload will load it instead", settings.OCR_MODEL)
    return False


@worker_ready.connect
def _warm_up_on_start(**_: object) -> None:
    import threading

    if not settings.OCR_WARM_UP_ON_START:
        return
    threading.Thread(target=warm_up_ocr_model, name="ollama-warm-up", daemon=True).start()


@worker_process_init.connect
def _warm_up_embedder_in_child(**_: object) -> None:
    """The search-index embedder lives inside each worker process, so load it there."""
    import threading

    if not settings.OCR_WARM_UP_ON_START:
        return
    from app.ai.embeddings import warm_up_embedder
    from app.ai.urdu_tts import get_urdu_voice

    threading.Thread(target=warm_up_embedder, name="embedder-warm-up", daemon=True).start()
    threading.Thread(target=get_urdu_voice, name="urdu-voice-load", daemon=True).start()
