import io
import shutil
import tempfile
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from authentication.models import Profile, Role, User

from .models import StoredFile
from .storage import DatabaseStorage


def png_bytes():
    buffer = io.BytesIO()
    Image.new('RGB', (4, 4), 'green').save(buffer, format='PNG')
    return buffer.getvalue()


class LandingPageTestCase(TestCase):
    def setUp(self):
        self.client = Client()

    def test_landing_page_url_exists_at_root(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)

    def test_landing_page_uses_correct_template(self):
        response = self.client.get(reverse('main:show_main'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'landing.html')
        self.assertTemplateUsed(response, 'base.html')
        self.assertTemplateUsed(response, 'includes/navbar.html')
        self.assertTemplateUsed(response, 'includes/footer.html')

    def test_landing_page_contains_key_elements(self):
        response = self.client.get('/')
        self.assertContains(response, 'Urban Harvest')
        self.assertContains(response, 'Growing The')
        self.assertContains(response, 'Future of Agriculture')
        self.assertContains(response, 'Marketplace')
        self.assertContains(response, 'Peta Kebun')
        self.assertContains(response, 'AI Search')




class DatabaseStorageTests(TestCase):
    def setUp(self):
        self.storage = DatabaseStorage()

    def test_default_storage_is_database(self):
        self.assertIsInstance(default_storage, DatabaseStorage)

    def test_save_open_and_metadata_round_trip(self):
        name = self.storage.save('profiles/sari.png', ContentFile(png_bytes()))

        self.assertEqual(name, 'profiles/sari.png')
        self.assertTrue(self.storage.exists(name))
        self.assertEqual(self.storage.size(name), len(png_bytes()))
        with self.storage.open(name) as file:
            self.assertEqual(file.read(), png_bytes())
        self.assertEqual(StoredFile.objects.get(name=name).content_type, 'image/png')
        self.assertEqual(self.storage.url(name), '/media/profiles/sari.png')

    def test_content_type_comes_from_extension_not_upload_header(self):
        upload = SimpleUploadedFile('foto.png', png_bytes(), content_type='text/html')

        name = self.storage.save('profiles/foto.png', upload)

        self.assertEqual(StoredFile.objects.get(name=name).content_type, 'image/png')

    def test_same_name_gets_unique_alternative(self):
        first = self.storage.save('profiles/sari.png', ContentFile(b'1'))
        second = self.storage.save('profiles/sari.png', ContentFile(b'2'))

        self.assertNotEqual(first, second)
        self.assertEqual(StoredFile.objects.count(), 2)

    def test_delete_removes_file(self):
        name = self.storage.save('profiles/sari.png', ContentFile(b'1'))

        self.storage.delete(name)

        self.assertFalse(self.storage.exists(name))

    def test_missing_file_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            self.storage.open('profiles/tidak-ada.png')
        with self.assertRaises(FileNotFoundError):
            self.storage.size('profiles/tidak-ada.png')

    def test_open_for_writing_is_refused(self):
        name = self.storage.save('profiles/sari.png', ContentFile(b'1'))

        with self.assertRaises(ValueError):
            self.storage.open(name, 'wb')

    def test_listdir_splits_directories_and_files(self):
        self.storage.save('products/2026/12/a.png', ContentFile(b'1'))
        self.storage.save('products/b.png', ContentFile(b'2'))

        self.assertEqual(self.storage.listdir('products'), (['2026'], ['b.png']))
        self.assertEqual(self.storage.listdir(''), (['products'], []))


class MediaServingTests(TestCase):
    """Uploaded photos are stored in the database and served with DEBUG off."""

    def setUp(self):
        override = override_settings(DEBUG=False)
        override.enable()
        self.addCleanup(override.disable)

        self.user = User.objects.create_user(
            username='sari', email='sari@example.com', password='secret-123'
        )
        self.user.roles.add(Role.objects.create(name='farmer', description='Petani'))
        self.client.post(reverse('authentication:login'), {
            'username': 'sari', 'password': 'secret-123'
        })

    def upload_photo(self):
        photo = SimpleUploadedFile('sari.png', png_bytes(), content_type='image/png')
        self.client.post(reverse('authentication:profile_edit'), {
            'photo': photo, 'bio': '', 'location': '', 'community': '',
        })
        return Profile.objects.get(user=self.user).photo

    def test_uploaded_profile_photo_is_stored_in_database(self):
        photo = self.upload_photo()

        stored = StoredFile.objects.get(name=photo.name)
        self.assertEqual(bytes(stored.content), png_bytes())

    def test_uploaded_profile_photo_is_served_without_debug(self):
        photo = self.upload_photo()

        response = self.client.get(photo.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertIn('max-age=', response['Cache-Control'])
        self.assertEqual(response.content, png_bytes())

    def test_matching_etag_returns_not_modified(self):
        photo = self.upload_photo()
        etag = self.client.get(photo.url)['ETag']

        response = self.client.get(photo.url, HTTP_IF_NONE_MATCH=etag)

        self.assertEqual(response.status_code, 304)
        self.assertEqual(response.content, b'')

    def test_clearing_photo_unlinks_it_but_keeps_the_file(self):
        photo = self.upload_photo()

        self.client.post(reverse('authentication:profile_edit'), {
            'photo-clear': 'on', 'bio': '', 'location': '', 'community': '',
        })

        self.assertFalse(Profile.objects.get(user=self.user).photo)
        # Like FileSystemStorage, Django never deletes the old file itself.
        self.assertTrue(StoredFile.objects.filter(name=photo.name).exists())

    def test_missing_file_returns_404(self):
        response = self.client.get('/media/profiles/tidak-ada.png')

        self.assertEqual(response.status_code, 404)

    def test_only_safe_methods_allowed(self):
        photo = self.upload_photo()

        self.assertEqual(self.client.post(photo.url).status_code, 405)
        self.assertEqual(self.client.head(photo.url).status_code, 200)


class ImportMediaCommandTests(TestCase):
    def setUp(self):
        self.source = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.source)
        (self.source / 'products' / '2026').mkdir(parents=True)
        (self.source / 'products' / '2026' / 'selada.png').write_bytes(png_bytes())
        (self.source / 'profiles').mkdir()
        (self.source / 'profiles' / 'sari.jpg').write_bytes(b'jpeg')

    def run_import(self):
        out = io.StringIO()
        call_command('import_media', source=str(self.source), stdout=out)
        return out.getvalue()

    def test_imports_files_keeping_their_names(self):
        output = self.run_import()

        self.assertIn('2 file diimpor', output)
        selada = StoredFile.objects.get(name='products/2026/selada.png')
        self.assertEqual(bytes(selada.content), png_bytes())
        self.assertEqual(selada.content_type, 'image/png')
        self.assertEqual(StoredFile.objects.get(name='profiles/sari.jpg').content_type, 'image/jpeg')

    def test_running_twice_skips_existing_files(self):
        self.run_import()

        output = self.run_import()

        self.assertIn('0 file diimpor, 2 file sudah ada', output)
        self.assertEqual(StoredFile.objects.count(), 2)

    def test_missing_source_folder_fails(self):
        with self.assertRaises(CommandError):
            call_command('import_media', source=str(self.source / 'tidak-ada'))
