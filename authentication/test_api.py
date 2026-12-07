import shutil
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.urls import reverse
from PIL import Image
from rest_framework.authtoken.models import Token

from .models import Merchant, Profile, Role, SellerApplication, User


def make_user(username, *roles):
    user = User.objects.create_user(username=username, email=f'{username}@example.com', password='secret-123!')
    for name in roles:
        user.roles.add(Role.objects.get_or_create(name=name, defaults={'description': name})[0])
    return user


def auth(user):
    return {'HTTP_AUTHORIZATION': f'Token {Token.objects.get_or_create(user=user)[0].key}'}


def png(size=(10, 10)):
    buffer = BytesIO()
    Image.new('RGB', size).save(buffer, 'PNG')
    return SimpleUploadedFile('foto.png', buffer.getvalue(), content_type='image/png')


class RegisterApiTests(TestCase):
    url = '/auth/api/register/'

    def payload(self, **extra):
        return {'username': 'sari', 'email': 'sari@example.com', 'password': 'rahasia-123!',
                'password_confirm': 'rahasia-123!', **extra}

    def test_register_creates_farmer_with_profile_who_can_log_in(self):
        response = self.client.post(self.url, self.payload(), content_type='application/json')

        self.assertEqual(response.status_code, 201)
        user = User.objects.get(username='sari')
        self.assertEqual(list(user.roles.values_list('name', flat=True)), ['farmer'])
        self.assertTrue(Profile.objects.filter(user=user).exists())
        login = self.client.post(reverse('authentication:api_login'),
                                 {'username': 'sari', 'password': 'rahasia-123!'}, content_type='application/json')
        self.assertEqual(login.status_code, 200)

    def test_register_reports_field_errors(self):
        make_user('sari')
        response = self.client.post(
            self.url, self.payload(password_confirm='beda'), content_type='application/json')

        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        self.assertIn('username', errors)
        self.assertIn('password_confirm', errors)
        self.assertEqual(User.objects.count(), 1)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ProfileApiTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(cls._overridden_settings['MEDIA_ROOT'], ignore_errors=True)

    def setUp(self):
        self.me = make_user('sari', 'farmer')
        self.seller = make_user('budi', 'farmer-seller')
        self.merchant = Merchant.objects.create(
            owner=self.seller, name='Toko Budi', location='Depok', show_location=False,
            contact='0811', show_contact=False)

    def test_public_profile_hides_private_merchant_fields(self):
        data = self.client.get('/auth/api/profile/budi/').json()

        self.assertEqual((data['username'], data['is_owner'], data['is_seller']), ('budi', False, True))
        self.assertEqual(data['merchant']['name'], 'Toko Budi')
        self.assertEqual((data['merchant']['location'], data['merchant']['contact']), ('', ''))

    def test_owner_sees_hidden_merchant_fields(self):
        data = self.client.get('/auth/api/profile/budi/', **auth(self.seller)).json()

        self.assertTrue(data['is_owner'])
        self.assertEqual((data['merchant']['location'], data['merchant']['contact']), ('Depok', '0811'))

    def test_non_seller_has_no_merchant_and_unknown_user_is_404(self):
        self.assertIsNone(self.client.get('/auth/api/profile/sari/').json()['merchant'])
        self.assertEqual(self.client.get('/auth/api/profile/tidak-ada/').status_code, 404)

    def test_own_profile_requires_token(self):
        self.assertEqual(self.client.get('/auth/api/profile/').status_code, 401)

    def test_patch_updates_only_given_fields(self):
        Profile.objects.create(user=self.me, bio='lama', location='Depok')

        response = self.client.patch('/auth/api/profile/', {'bio': 'baru'},
                                     content_type='application/json', **auth(self.me))

        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()['bio'], response.json()['location']), ('baru', 'Depok'))

    def patch_photo(self, photo):
        return self.client.patch('/auth/api/profile/', encode_multipart(BOUNDARY, {'photo': photo}),
                                 content_type=MULTIPART_CONTENT, **auth(self.me))

    def test_photo_upload_and_size_limit(self):
        ok = self.patch_photo(png())
        self.assertEqual(ok.status_code, 200)
        self.assertIn('profiles/', ok.json()['photo'])

        big = SimpleUploadedFile('besar.png', png().read() + b'0' * (2 * 1024 * 1024), content_type='image/png')
        rejected = self.patch_photo(big)
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('photo', rejected.json()['errors'])


class SellerApiTests(TestCase):
    def setUp(self):
        self.farmer = make_user('sari', 'farmer')
        self.admin = make_user('admin', 'admin')
        self.url = '/auth/api/seller/apply/'

    def test_farmer_applies_once_while_pending(self):
        first = self.client.post(self.url, **auth(self.farmer))
        second = self.client.post(self.url, **auth(self.farmer))

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 400)
        listing = self.client.get(self.url, **auth(self.farmer)).json()
        self.assertEqual([a['status'] for a in listing['applications']], ['pending'])

    def test_apply_is_for_farmers_only(self):
        seller = make_user('budi', 'farmer-seller')

        self.assertEqual(self.client.post(self.url).status_code, 401)
        self.assertEqual(self.client.post(self.url, **auth(seller)).status_code, 403)

    def test_admin_lists_pending_and_farmer_cannot(self):
        SellerApplication.objects.create(applicant=self.farmer)

        listing = self.client.get('/auth/api/seller/applications/', **auth(self.admin))

        self.assertEqual([a['applicant'] for a in listing.json()['applications']], ['sari'])
        self.assertEqual(self.client.get('/auth/api/seller/applications/', **auth(self.farmer)).status_code, 403)

    def test_admin_approval_grants_seller_role_once(self):
        application = SellerApplication.objects.create(applicant=self.farmer)
        url = f'/auth/api/seller/applications/{application.pk}/review/'

        ok = self.client.post(url, {'decision': 'approved', 'admin_note': 'oke'},
                              content_type='application/json', **auth(self.admin))
        again = self.client.post(url, {'decision': 'rejected'}, content_type='application/json', **auth(self.admin))

        self.assertEqual(ok.status_code, 200)
        self.assertTrue(self.farmer.roles.filter(name='farmer-seller').exists())
        application.refresh_from_db()
        self.assertEqual((application.status, application.reviewed_by), ('approved', self.admin))
        self.assertEqual(again.status_code, 400)

    def test_review_rejects_invalid_decision_and_non_admin(self):
        application = SellerApplication.objects.create(applicant=self.farmer)
        url = f'/auth/api/seller/applications/{application.pk}/review/'

        bad = self.client.post(url, {'decision': 'maybe'}, content_type='application/json', **auth(self.admin))
        denied = self.client.post(url, {'decision': 'approved'}, content_type='application/json', **auth(self.farmer))

        self.assertEqual((bad.status_code, denied.status_code), (400, 403))
        application.refresh_from_db()
        self.assertEqual(application.status, 'pending')


class MerchantApiTests(TestCase):
    url = '/auth/api/merchant/'

    def setUp(self):
        self.seller = make_user('budi', 'farmer-seller')

    def test_only_sellers_manage_merchant(self):
        farmer = make_user('sari', 'farmer')

        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.get(self.url, **auth(farmer)).status_code, 403)

    def test_seller_creates_then_updates_merchant(self):
        self.assertIsNone(self.client.get(self.url, **auth(self.seller)).json()['merchant'])

        created = self.client.put(self.url, {'name': 'Toko Budi', 'location': 'Depok', 'show_location': True},
                                  content_type='application/json', **auth(self.seller))
        updated = self.client.patch(self.url, {'description': 'Sayur segar'},
                                    content_type='application/json', **auth(self.seller))

        self.assertEqual(created.status_code, 200)
        merchant = Merchant.objects.get(owner=self.seller)
        self.assertEqual((merchant.name, merchant.location, merchant.description),
                         ('Toko Budi', 'Depok', 'Sayur segar'))
        self.assertTrue(merchant.show_location)
        self.assertEqual(updated.json()['merchant']['description'], 'Sayur segar')

    def test_merchant_requires_name(self):
        response = self.client.put(self.url, {'location': 'Depok'}, content_type='application/json',
                                   **auth(self.seller))

        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.json()['errors'])
