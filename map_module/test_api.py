import os

from django.test import TestCase

from authentication.test_api import auth

from .models import Location
from .tests import make_location, make_user


class LocationManageApiTests(TestCase):
    mine = '/map/api/mine/'

    @classmethod
    def setUpTestData(cls):
        cls.farmer = make_user('farmer', 'farmer')
        cls.seller = make_user('seller', 'farmer-seller')
        cls.other = make_user('farmer2', 'farmer')
        cls.no_role = make_user('norole')
        cls.admin = make_user('boss', 'admin')

    def payload(self, **overrides):
        data = {
            'kind': 'farmer_garden', 'name': '  Kebun Baru  ', 'latitude': '-6.360000', 'longitude': '106.820000',
            'address': 'Jl. Margonda 1', 'area': 'Beji, Depok', 'commodities': 'selada,  kangkung ,,cabai',
            'contact_info': '0812', 'detail_visibility': 'members',
        }
        return data | overrides

    def send(self, method, url, user=None, data=None):
        extra = auth(user) if user else {}
        return getattr(self.client, method)(url, data, content_type='application/json', **extra) \
            if data is not None else getattr(self.client, method)(url, **extra)

    def test_anonymous_gets_401_and_user_without_role_403(self):
        self.assertEqual(self.send('get', self.mine).status_code, 401)
        self.assertEqual(self.send('post', self.mine, data=self.payload()).status_code, 401)
        self.assertEqual(self.send('get', self.mine, self.no_role).status_code, 403)
        self.assertEqual(self.send('post', self.mine, self.no_role, self.payload()).status_code, 403)
        self.assertEqual(Location.objects.count(), 0)

    def test_farmer_creates_own_active_location_with_cleaned_fields(self):
        response = self.send('post', self.mine, self.farmer, self.payload())

        self.assertEqual(response.status_code, 201)
        location = Location.objects.get()
        self.assertEqual((location.owner, location.name, location.is_active), (self.farmer, 'Kebun Baru', True))
        self.assertEqual(location.commodities, 'selada, kangkung, cabai')
        self.assertEqual(response.json()['id'], location.pk)

    def test_kind_is_limited_by_role(self):
        for kind in ('merchant', 'pickup_point'):
            response = self.send('post', self.mine, self.farmer, self.payload(kind=kind))
            self.assertEqual(response.status_code, 400)
            self.assertIn('kind', response.json()['errors'])
        self.assertEqual(Location.objects.count(), 0)

        self.send('post', self.mine, self.seller, self.payload(kind='pickup_point'))
        self.assertEqual(Location.objects.get().kind, 'pickup_point')

    def test_invalid_coordinates_are_rejected(self):
        for lat, lng in [('95', '106'), ('-6', '200'), ('abc', '106'), ('0', '0')]:
            with self.subTest(lat=lat, lng=lng):
                response = self.send('post', self.mine, self.farmer, self.payload(latitude=lat, longitude=lng))
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Location.objects.count(), 0)

    def test_mine_lists_own_including_inactive_and_admin_sees_all(self):
        make_location(name='Saya', owner=self.farmer)
        make_location(name='Saya Nonaktif', owner=self.farmer, is_active=False)
        make_location(name='Orang', owner=self.other)

        own = self.send('get', self.mine, self.farmer).json()['results']
        everyone = self.send('get', self.mine, self.admin).json()['results']

        self.assertEqual([r['name'] for r in own], ['Saya', 'Saya Nonaktif'])
        self.assertEqual(len(everyone), 3)
        self.assertEqual(own[1]['is_active'], False)
        self.assertEqual(own[0]['detail_visibility'], 'members')

    def test_only_owner_or_admin_can_edit_and_delete(self):
        location = make_location(owner=self.farmer)
        url = f'/map/api/locations/{location.pk}/'

        self.assertEqual(self.send('patch', url, self.other, {'name': 'curang'}).status_code, 403)
        self.assertEqual(self.send('delete', url, self.other).status_code, 403)
        self.assertEqual(self.send('patch', url, data={'name': 'x'}).status_code, 401)
        location.refresh_from_db()
        self.assertEqual(location.name, 'Kebun Kota')

        self.assertEqual(self.send('patch', url, self.admin, {'name': 'Diubah Admin'}).status_code, 200)
        location.refresh_from_db()
        self.assertEqual((location.name, location.owner), ('Diubah Admin', self.farmer))

    def test_patch_keeps_other_fields_and_owner_deletes(self):
        location = make_location(owner=self.farmer, area='Menteng')
        url = f'/map/api/locations/{location.pk}/'

        response = self.send('patch', url, self.farmer, {'name': 'Ganti'})

        self.assertEqual(response.status_code, 200)
        location.refresh_from_db()
        self.assertEqual((location.name, location.area, location.is_active), ('Ganti', 'Menteng', True))
        self.assertEqual(self.send('delete', url, self.farmer).status_code, 204)
        self.assertFalse(Location.objects.exists())

    def test_detail_is_public_but_inactive_is_owner_only(self):
        active = make_location(name='Aktif', owner=self.farmer, address='Jl. Rahasia', detail_visibility='members')
        hidden = make_location(name='Tersembunyi', owner=self.farmer, is_active=False)

        guest = self.client.get(f'/map/api/locations/{active.pk}/').json()
        self.assertEqual((guest['name'], guest['address']), ('Aktif', ''))
        self.assertEqual(self.client.get(f'/map/api/locations/{hidden.pk}/').status_code, 404)
        self.assertEqual(self.send('get', f'/map/api/locations/{hidden.pk}/', self.other).status_code, 404)
        self.assertEqual(self.send('get', f'/map/api/locations/{hidden.pk}/', self.farmer).status_code, 200)
        self.assertEqual(self.send('get', f'/map/api/locations/{active.pk}/', self.farmer).json()['address'], 'Jl. Rahasia')


class SerializerAndSeedTests(TestCase):
    def test_public_list_uses_serializer_and_hides_private_details(self):
        make_location(name='Rahasia', detail_visibility='private', contact_info='0812')
        item = self.client.get('/map/api/locations/').json()['results'][0]

        self.assertEqual(item['name'], 'Rahasia')
        self.assertEqual((item['address'], item['contact']), ('', ''))
        self.assertTrue(item['detail_locked'])
        self.assertNotIn('is_active', item)  # field kelola hanya untuk "Lokasi saya"

    def test_seed_map_is_idempotent(self):
        from django.core.management import call_command

        call_command('seed_map', stdout=open(os.devnull, 'w'))  # noqa: SIM115
        first = Location.objects.count()
        call_command('seed_map', stdout=open(os.devnull, 'w'))  # noqa: SIM115

        self.assertGreaterEqual(first, 6)
        self.assertEqual(Location.objects.count(), first)
        self.assertEqual(self.client.get('/map/api/locations/').json()['count'], first)
