from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from main.models import StoredFile
from main.storage import guess_content_type


class Command(BaseCommand):
    help = (
        'Copy files from the old filesystem media folder into the database storage, '
        'keeping their names so existing ImageField values keep working.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--source',
            default=str(Path(settings.BASE_DIR) / 'media'),
            help='Folder to import from (default: <project>/media).',
        )

    def handle(self, *args, source, **options):
        root = Path(source)
        if not root.is_dir():
            raise CommandError(f'Folder tidak ditemukan: {root}')

        imported = skipped = 0
        for path in sorted(p for p in root.rglob('*') if p.is_file()):
            name = path.relative_to(root).as_posix()
            if StoredFile.objects.filter(name=name).exists():
                skipped += 1
                continue
            data = path.read_bytes()
            StoredFile.objects.create(
                name=name, content=data, content_type=guess_content_type(name), size=len(data),
            )
            imported += 1

        self.stdout.write(self.style.SUCCESS(
            f'{imported} file diimpor, {skipped} file sudah ada dan dilewati.'
        ))
