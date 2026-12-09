from django.conf import settings
from django.shortcuts import render
from django.views.decorators.http import require_safe
from django.views.static import serve


def show_main(request):
    context = {
        'app_name': 'Urban Harvest Community',
    }
    return render(request, 'landing.html', context)


@require_safe
def media_file(request, path):
    """Serve an uploaded photo from MEDIA_ROOT, also when DEBUG is off.

    serve() rejects path traversal, and the only upload fields are ImageFields,
    which accept image extensions only.
    """
    return serve(request, path, document_root=settings.MEDIA_ROOT)
