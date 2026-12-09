from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils.cache import get_conditional_response
from django.utils.http import http_date
from django.views.decorators.http import require_safe

from .models import StoredFile

MEDIA_CACHE_SECONDS = 24 * 60 * 60


def show_main(request):
    context = {
        'app_name': 'Urban Harvest Community',
    }
    return render(request, 'landing.html', context)


@require_safe
def media_file(request, path):
    """Serve an uploaded photo stored in the database by DatabaseStorage."""
    try:
        stored = StoredFile.objects.get(name=path)
    except StoredFile.DoesNotExist:
        raise Http404('File tidak ditemukan') from None

    last_modified = int(stored.updated_at.timestamp())
    etag = f'"{stored.pk}-{stored.size}-{last_modified}"'
    response = get_conditional_response(request, etag=etag, last_modified=last_modified)
    if response is None:
        response = HttpResponse(bytes(stored.content), content_type=stored.content_type)
        response['Content-Length'] = stored.size
    response['ETag'] = etag
    response['Last-Modified'] = http_date(last_modified)
    response['Cache-Control'] = f'public, max-age={MEDIA_CACHE_SECONDS}'
    return response
