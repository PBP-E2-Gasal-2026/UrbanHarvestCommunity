from django.db import models


class StoredFile(models.Model):
    """An uploaded file (profile or product photo) kept in the database.

    Uploads live here instead of on disk so they survive redeploys, which wipe
    the container's filesystem. See main.storage.DatabaseStorage.
    """

    name = models.CharField(max_length=255, unique=True)
    content = models.BinaryField()
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name
