import logging
import threading

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import OperationalError, close_old_connections, transaction
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import ParseError, UnsupportedMediaType
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .exceptions import InvalidSearch, QueueFull, RateLimited
from .jobs import process_job, submit_job
from .models import SearchJob
from .openrouter import load_json
from .service import SearchService

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 12000

ERROR_MESSAGES = {
    "marketplace_unavailable": "Data marketplace belum tersedia. Silakan coba lagi nanti.",
    "provider_unavailable": "Pencarian cerdas sedang tidak tersedia. Coba lagi atau gunakan pencarian marketplace.",
    "invalid_search": "Permintaan belum dapat dipahami. Perjelas pencarian Anda.",
    "unsafe_search": "Permintaan memuat operasi yang tidak diizinkan.",
    "search_failed": "Pencarian belum dapat diselesaikan. Silakan coba lagi.",
}


def _run_job_inline(job_id):
    """Proses job di thread web bila tidak ada worker terpisah (mis. di PWS).

    claim_job memakai lease atomik, jadi aman walau worker sungguhan ikut berjalan.
    """
    try:
        process_job(job_id, SearchService())
    except Exception:  # noqa: BLE001 - thread latar tidak boleh menjatuhkan proses web
        logger.error("Inline LLM search job crashed", extra={"job_id": str(job_id)})
    finally:
        close_old_connections()


def _start_inline_job(job_id):
    threading.Thread(target=_run_job_inline, args=(job_id,), daemon=True).start()


@login_required(login_url="authentication:login")
@require_GET
def search(request):
    return render(request, "llm_searching/search.html")


class StrictJSONParser(JSONParser):
    """Tolak body besar, kunci ganda, dan NaN/Infinity (``load_json``), bukan json.loads biasa."""

    def parse(self, stream, media_type=None, parser_context=None):
        raw = stream.read(MAX_BODY_BYTES + 1)
        if len(raw) > MAX_BODY_BYTES:
            raise InvalidSearch("Kirim prompt sebagai JSON yang valid.")
        try:
            return load_json(raw.decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise ParseError("JSON tidak valid.") from exc


@never_cache
@api_view(["POST"])
@parser_classes([StrictJSONParser])
@permission_classes([IsAuthenticated])
def create_job(request):
    try:
        payload = request.data
        if not isinstance(payload, dict) or set(payload) != {"prompt"}:
            raise InvalidSearch("Kirim satu field prompt.")
        job = submit_job(request.user.pk, payload["prompt"])
        if settings.LLM_INLINE_JOBS:
            transaction.on_commit(lambda: _start_inline_job(job.pk))
    except (InvalidSearch, ParseError, UnsupportedMediaType) as exc:
        message = (
            "Kirim prompt sebagai JSON yang valid."
            if isinstance(exc, UnsupportedMediaType)
            else str(exc.detail if isinstance(exc, ParseError) else exc)
        )
        return Response({"error_code": "invalid_search", "message": message}, status=400)
    except RateLimited as exc:
        return Response(
            {"error_code": exc.code, "message": str(exc), "retry_after": exc.retry_after},
            status=429,
            headers={"Retry-After": str(exc.retry_after)},
        )
    except QueueFull as exc:
        return Response({"error_code": exc.code, "message": str(exc)}, status=429)
    except OperationalError:
        return Response(
            {
                "error_code": "temporarily_unavailable",
                "message": "Pencarian sedang sibuk. Silakan coba lagi.",
            },
            status=503,
        )
    return Response(
        {
            "id": str(job.pk),
            "status": job.status,
            "status_url": reverse("llm_searching:job_status", args=[job.pk]),
        },
        status=202,
    )


@never_cache
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def job_status(request, job_id):
    job = get_object_or_404(SearchJob, pk=job_id, owner_id=request.user.pk)
    result = dict(job.result)
    result.update(id=str(job.pk), status=job.status, error_code=job.error_code)
    if job.status == "failed":
        result["explanation"] = ERROR_MESSAGES.get(
            job.error_code, ERROR_MESSAGES["search_failed"]
        )
    return Response(result)
