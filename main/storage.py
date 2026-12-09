import mimetypes
from urllib.parse import urljoin

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.db import IntegrityError, transaction
from django.utils.deconstruct import deconstructible
from django.utils.encoding import filepath_to_uri

DEFAULT_CONTENT_TYPE = 'application/octet-stream'


def guess_content_type(name):
    # Derived from the extension, never from the client's upload header:
    # ImageField already restricts the extension to image formats.
    return mimetypes.guess_type(name)[0] or DEFAULT_CONTENT_TYPE


@deconstructible
class DatabaseStorage(Storage):
    """Django storage backend that keeps file bytes in main.StoredFile."""

    @staticmethod
    def _model():
        from .models import StoredFile

        return StoredFile

    def _get(self, name, *fields):
        try:
            return self._model().objects.only(*fields).get(name=name)
        except self._model().DoesNotExist:
            raise FileNotFoundError(name) from None

    def _open(self, name, mode='rb'):
        if any(flag in mode for flag in 'wa+'):
            raise ValueError('DatabaseStorage files are read-only; save a new file instead.')
        stored = self._get(name, 'content')
        return ContentFile(bytes(stored.content), name=name)

    def _save(self, name, content):
        if hasattr(content, 'seek'):
            content.seek(0)
        data = b''.join(content.chunks())
        while True:
            try:
                with transaction.atomic():
                    self._model().objects.create(
                        name=name,
                        content=data,
                        content_type=guess_content_type(name),
                        size=len(data),
                    )
                return name
            except IntegrityError:
                # Another upload took this name after get_available_name() ran.
                name = self.get_available_name(name)

    def delete(self, name):
        self._model().objects.filter(name=name).delete()

    def exists(self, name):
        return self._model().objects.filter(name=name).exists()

    def size(self, name):
        return self._get(name, 'size').size

    def get_modified_time(self, name):
        return self._get(name, 'updated_at').updated_at

    def get_created_time(self, name):
        return self._get(name, 'created_at').created_at

    def listdir(self, path):
        prefix = f"{path.strip('/')}/" if path.strip('/') else ''
        directories, files = set(), []
        names = self._model().objects.filter(name__startswith=prefix).values_list('name', flat=True)
        for name in names:
            head, _, tail = name[len(prefix):].partition('/')
            if tail:
                directories.add(head)
            else:
                files.append(head)
        return sorted(directories), sorted(files)

    def url(self, name):
        return urljoin(settings.MEDIA_URL, filepath_to_uri(name))
