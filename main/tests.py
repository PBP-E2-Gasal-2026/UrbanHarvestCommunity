import io
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from authentication.models import Profile, Role, User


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



class MediaServingTests(TestCase):
    """Uploaded photos must be reachable when DEBUG is off (production)."""

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root)
        override = override_settings(MEDIA_ROOT=self.media_root, DEBUG=False)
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
        buffer = io.BytesIO()
        Image.new('RGB', (4, 4), 'green').save(buffer, format='PNG')
        photo = SimpleUploadedFile('sari.png', buffer.getvalue(), content_type='image/png')
        self.client.post(reverse('authentication:profile_edit'), {
            'photo': photo, 'bio': '', 'location': '', 'community': '',
        })
        return Profile.objects.get(user=self.user).photo

    def test_uploaded_profile_photo_is_served_without_debug(self):
        photo = self.upload_photo()

        response = self.client.get(photo.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertEqual(b''.join(response.streaming_content), photo.open('rb').read())

    def test_missing_file_returns_404(self):
        response = self.client.get('/media/profiles/tidak-ada.png')

        self.assertEqual(response.status_code, 404)

    def test_path_traversal_is_rejected(self):
        response = self.client.get('/media/../config/settings.py')
        self.assertNotEqual(response.status_code, 200)

        response = self.client.get('/media/%2e%2e/config/settings.py')
        self.assertNotEqual(response.status_code, 200)

    def test_only_safe_methods_allowed(self):
        photo = self.upload_photo()

        self.assertEqual(self.client.post(photo.url).status_code, 405)
        self.assertEqual(self.client.head(photo.url).status_code, 200)
