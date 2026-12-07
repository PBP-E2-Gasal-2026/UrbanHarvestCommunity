import shutil
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from PIL import Image

from authentication.models import Role, User
from authentication.test_api import auth

from . import tests as base
from .models import CartItem, Order, OrderItem, Product, Review

API = '/marketplace/api/'


def make_user(username, role):
    user = User.objects.create_user(username=username, email=f'{username}@example.com', password='secret-123!')
    user.roles.add(Role.objects.get_or_create(name=role, defaults={'description': role})[0])
    return user


class ApiTestCase(base.MarketplaceTestCase):
    """Fixture dasar: penjual ``budi`` (tomat 10, kangkung 0, cabai 5, tomat lama nonaktif)."""

    def setUp(self):
        super().setUp()
        self.seller.roles.add(Role.objects.get_or_create(name='farmer-seller', defaults={'description': 's'})[0])
        self.buyer = make_user('tono', 'farmer')
        self.rival = make_user('sinta', 'farmer-seller')

    def send(self, method, path, user=None, data=None):
        extra = auth(user) if user else {}
        client = getattr(self.client, method)
        if data is None:
            return client(API + path, **extra)
        return client(API + path, data, content_type='application/json', **extra)

    def payload(self, **overrides):
        return {
            'name': 'Selada Romaine', 'category': self.sayuran.pk,
            'description': 'Selada segar dari kebun hidroponik komunitas.',
            'image_url': 'https://example.com/selada.jpg', 'price': 12000, 'unit': 'kg', 'stock': 7,
            'min_order': 1, 'location': 'Depok', 'pickup_address': 'Jl. Margonda No. 1',
            'latitude': '-6.4', 'longitude': '106.8', 'is_active': True,
        } | overrides

    def order(self, product=None, quantity=2, status=Order.PENDING):
        product = product or self.tomat
        order = Order.objects.create(buyer=self.buyer, seller=product.seller, status=status, total=product.price * quantity)
        OrderItem.objects.create(order=order, product=product, product_name=product.name, price=product.price,
                                 quantity=quantity, pickup_location=product.location)
        return order


class SellerProductApiTests(ApiTestCase):
    def test_access_is_limited_to_sellers(self):
        self.assertEqual(self.send('get', 'my-products/').status_code, 401)
        self.assertEqual(self.send('get', 'my-products/', self.buyer).status_code, 403)
        self.assertEqual(self.send('post', 'my-products/', self.buyer, self.payload()).status_code, 403)

    def test_lists_own_products_split_by_active(self):
        self.rival_product = Product.objects.create(
            seller=self.rival, category=self.bibit, name='Milik Sinta', price=1000, stock=1, location='X')

        data = self.send('get', 'my-products/', self.seller).json()

        self.assertEqual({p['name'] for p in data['active']}, {'Tomat Cherry', 'Kangkung', 'Bibit Cabai'})
        self.assertEqual([p['name'] for p in data['archived']], ['Tomat Lama'])

    def test_create_validates_and_sets_seller(self):
        bad = self.send('post', 'my-products/', self.seller, self.payload(price=-1, name='ab'))
        self.assertEqual(bad.status_code, 400)
        self.assertIn('price', bad.json()['errors'])
        self.assertIn('name', bad.json()['errors'])

        ok = self.send('post', 'my-products/', self.seller, self.payload(seller=self.rival.pk))

        self.assertEqual(ok.status_code, 201)
        product = Product.objects.get(pk=ok.json()['id'])
        self.assertEqual((product.seller, product.name, product.is_active), (self.seller, 'Selada Romaine', True))

    def test_update_is_partial_and_only_for_owner_or_admin(self):
        # Form produk mewajibkan data lengkap; fixture dasar sengaja minimal.
        Product.objects.filter(pk=self.tomat.pk).update(
            description='Tomat cherry manis dari kebun komunitas.', pickup_address='Jl. Margonda 1',
            latitude=-6.4, longitude=106.8, image_url='https://example.com/tomat.jpg')
        url = f'my-products/{self.tomat.pk}/'

        self.assertEqual(self.send('patch', url, self.rival, {'price': 1}).status_code, 403)
        ok = self.send('patch', url, self.seller, {'price': 30000})

        self.assertEqual(ok.status_code, 200)
        self.tomat.refresh_from_db()
        self.assertEqual((self.tomat.price, self.tomat.name, self.tomat.stock), (30000, 'Tomat Cherry', 10))
        admin = make_user('admin1', 'admin')
        self.assertEqual(self.send('patch', url, admin, {'stock': 3}).status_code, 200)

    def test_archive_toggles_and_delete_requires_archived(self):
        url = f'my-products/{self.tomat.pk}/'

        self.assertEqual(self.send('delete', url, self.seller).status_code, 400)
        self.assertEqual(self.send('post', url + 'archive/', self.rival).status_code, 403)
        archived = self.send('post', url + 'archive/', self.seller)
        self.assertFalse(archived.json()['is_active'])
        self.assertEqual(self.send('delete', url, self.seller).status_code, 204)
        self.assertFalse(Product.objects.filter(pk=self.tomat.pk).exists())

    def test_manage_detail_shows_inactive_product_to_owner_only(self):
        url = f'my-products/{self.hidden.pk}/'

        self.assertEqual(self.send('get', url, self.seller).json()['name'], 'Tomat Lama')
        self.assertEqual(self.send('get', url, self.rival).status_code, 403)


class StoreApiTests(ApiTestCase):
    def test_store_summary_products_and_filters(self):
        data = self.client.get(f'{API}sellers/budi/').json()

        self.assertEqual(data['seller'], 'budi')
        self.assertEqual((data['product_count'], data['available_count']), (3, 2))
        self.assertEqual({c['slug'] for c in data['categories']}, {'sayuran', 'bibit'})
        self.assertEqual(data['merchant'], None)
        self.assertNotIn('Tomat Lama', [p['name'] for p in data['results']])
        by_price = self.client.get(f'{API}sellers/budi/', {'sort': 'price_asc'}).json()['results']
        self.assertEqual([p['name'] for p in by_price][:2], ['Bibit Cabai', 'Tomat Cherry'])  # stok ada dulu
        self.assertEqual([p['name'] for p in self.client.get(f'{API}sellers/budi/', {'q': 'cabai'}).json()['results']],
                         ['Bibit Cabai'])
        self.assertEqual(len(self.client.get(f'{API}sellers/budi/', {'category': 'bibit'}).json()['results']), 1)

    def test_non_seller_store_is_404(self):
        self.assertEqual(self.client.get(f'{API}sellers/tono/').status_code, 404)
        self.assertEqual(self.client.get(f'{API}sellers/tidak-ada/').status_code, 404)

    def test_facets_count_categories_with_filters_applied(self):
        data = self.client.get(f'{API}facets/', {'q': 'tomat'}).json()

        self.assertEqual({c['slug']: c['count'] for c in data['categories']}, {'sayuran': 1, 'bibit': 0})
        self.assertEqual(data['all_count'], 1)


class CartApiTests(ApiTestCase):
    def test_cart_requires_login(self):
        self.assertEqual(self.client.get(API + 'cart/').status_code, 401)

    def test_add_lists_and_totals(self):
        added = self.send('post', f'cart/add/{self.tomat.pk}/', self.buyer, {'quantity': 2})
        self.send('post', f'cart/add/{self.cabai.pk}/', self.buyer, {'quantity': 1})

        self.assertEqual((added.status_code, added.json()['count']), (200, 2))
        cart = self.send('get', 'cart/', self.buyer).json()
        self.assertEqual(len(cart['items']), 2)
        self.assertEqual(cart['total'], 2 * 25000 + 15000)
        self.assertEqual((cart['count'], cart['selected_count']), (3, 3))
        self.assertEqual(cart['items'][0]['product']['merchant'], 'budi')
        self.assertEqual((cart['items'][0]['seller'], cart['items'][0]['seller_id']), ('budi', self.seller.pk))

    def test_add_rejects_invalid_purchases(self):
        cases = [
            (self.kangkung, self.buyer, 1, 400),   # stok habis
            (self.tomat, self.buyer, 11, 400),     # melebihi stok
            (self.tomat, self.buyer, 0, 400),
            (self.tomat, self.seller, 1, 400),     # produk sendiri
            (self.hidden, self.buyer, 1, 404),     # nonaktif
        ]
        for product, user, quantity, expected in cases:
            with self.subTest(product=product.name, quantity=quantity):
                response = self.send('post', f'cart/add/{product.pk}/', user, {'quantity': quantity})
                self.assertEqual(response.status_code, expected)
        self.assertFalse(CartItem.objects.exists())

    def test_update_remove_and_ownership(self):
        item = CartItem.objects.create(user=self.buyer, product=self.tomat, quantity=1)

        self.assertEqual(self.send('patch', f'cart/items/{item.pk}/', self.rival, {'quantity': 2}).status_code, 404)
        self.assertEqual(self.send('patch', f'cart/items/{item.pk}/', self.buyer, {'quantity': 99}).status_code, 400)
        ok = self.send('patch', f'cart/items/{item.pk}/', self.buyer, {'quantity': 3})
        item.refresh_from_db()
        self.assertEqual((ok.status_code, item.quantity), (200, 3))
        self.assertEqual(self.send('delete', f'cart/items/{item.pk}/', self.buyer).status_code, 204)
        self.assertFalse(CartItem.objects.exists())

    def test_select_by_item_seller_and_all(self):
        mine = CartItem.objects.create(user=self.buyer, product=self.tomat, quantity=1)
        other = CartItem.objects.create(user=self.buyer, product=self._other_seller_product(), quantity=1)

        self.send('post', 'cart/select/', self.buyer, {'selected': False, 'target': 'item', 'id': mine.pk})
        self.assertEqual(list(CartItem.objects.filter(selected=False)), [mine])
        self.send('post', 'cart/select/', self.buyer, {'selected': False, 'target': 'seller', 'id': self.rival.pk})
        self.assertFalse(CartItem.objects.get(pk=other.pk).selected)
        self.send('post', 'cart/select/', self.buyer, {'selected': True})
        self.assertEqual(CartItem.objects.filter(selected=True).count(), 2)

    def _other_seller_product(self):
        return Product.objects.create(seller=self.rival, category=self.bibit, name='Bibit Sinta',
                                      price=5000, stock=5, location='Bogor')

    def test_buy_now_selects_only_that_product(self):
        CartItem.objects.create(user=self.buyer, product=self.cabai, quantity=1)

        response = self.send('post', f'cart/buy-now/{self.tomat.pk}/', self.buyer, {'quantity': 2})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([i['product']['name'] for i in response.json()['items'] if i['selected']], ['Tomat Cherry'])

    def test_checkout_creates_one_order_per_seller_and_reduces_stock(self):
        CartItem.objects.create(user=self.buyer, product=self.tomat, quantity=2)
        CartItem.objects.create(user=self.buyer, product=self._other_seller_product(), quantity=1)

        response = self.send('post', 'checkout/', self.buyer, {'note': 'Sore ya'})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.json()['orders']), 2)
        self.tomat.refresh_from_db()
        self.assertEqual(self.tomat.stock, 8)
        self.assertEqual(Order.objects.filter(buyer=self.buyer, note='Sore ya').count(), 2)
        self.assertFalse(CartItem.objects.filter(user=self.buyer).exists())

    def test_checkout_without_selection_is_400(self):
        response = self.send('post', 'checkout/', self.buyer, {})

        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())


class OrderApiTests(ApiTestCase):
    def test_buyer_lists_orders_with_status_counts(self):
        self.order()
        self.order(self.cabai, status=Order.COMPLETED)

        everything = self.send('get', 'orders/', self.buyer).json()
        pending = self.send('get', 'orders/?status=pending', self.buyer).json()

        self.assertEqual(len(everything['orders']), 2)
        self.assertEqual(everything['counts']['pending'], 1)
        self.assertEqual([o['status'] for o in pending['orders']], ['pending'])
        self.assertEqual(self.send('get', 'orders/', self.seller).json()['orders'], [])

    def test_sales_are_for_sellers(self):
        self.order()

        self.assertEqual(self.send('get', 'sales/', self.buyer).status_code, 403)
        sales = self.send('get', 'sales/', self.seller).json()['orders']
        self.assertEqual([s['buyer'] for s in sales], ['tono'])

    def test_detail_is_for_parties_only_and_lists_actions(self):
        order = self.order()

        self.assertEqual(self.send('get', f'orders/{order.pk}/', self.rival).status_code, 404)
        seller_view = self.send('get', f'orders/{order.pk}/', self.seller).json()
        buyer_view = self.send('get', f'orders/{order.pk}/', self.buyer).json()

        self.assertEqual(seller_view['actions'], ['confirm', 'cancel'])
        self.assertEqual(buyer_view['actions'], ['cancel'])
        self.assertEqual(buyer_view['items'][0]['product_name'], 'Tomat Cherry')

    def test_status_flow_and_invalid_actions(self):
        order = self.order()
        url = f'orders/{order.pk}/'

        self.assertEqual(self.send('post', url + 'ready/', self.seller).status_code, 400)  # belum dikonfirmasi
        self.assertEqual(self.send('post', url + 'confirm/', self.buyer).status_code, 400)
        self.assertEqual(self.send('post', url + 'terbang/', self.seller).status_code, 400)
        for action, expected in (('confirm', 'confirmed'), ('ready', 'ready')):
            self.assertEqual(self.send('post', url + f'{action}/', self.seller).json()['status'], expected)
        self.assertEqual(self.send('post', url + 'receive/', self.buyer).json()['status'], 'completed')

    def test_cancel_restores_stock(self):
        self.tomat.stock = 8
        self.tomat.save()
        order = self.order()

        response = self.send('post', f'orders/{order.pk}/cancel/', self.buyer, {'reason': 'Salah pesan'})

        self.assertEqual((response.status_code, response.json()['status']), (200, 'cancelled'))
        self.tomat.refresh_from_db()
        self.assertEqual(self.tomat.stock, 10)

    def test_review_after_completion_once_with_valid_rating(self):
        order = self.order(status=Order.COMPLETED)
        item = order.items.get()
        url = f'reviews/{item.pk}/'

        self.assertEqual(self.send('post', url, self.buyer, {'rating': 9}).status_code, 400)
        self.assertEqual(self.send('post', url, self.rival, {'rating': 5}).status_code, 404)
        ok = self.send('post', url, self.buyer, {'rating': 5, 'comment': 'Segar'})
        again = self.send('post', url, self.buyer, {'rating': 4})

        self.assertEqual(ok.status_code, 201)
        self.assertEqual(Review.objects.get().comment, 'Segar')
        self.assertEqual(again.status_code, 400)

    def test_review_before_completion_is_rejected(self):
        item = self.order().items.get()

        self.assertEqual(self.send('post', f'reviews/{item.pk}/', self.buyer, {'rating': 5}).status_code, 400)


class ProductDetailApiTests(ApiTestCase):
    def test_detail_has_reviews_and_related_products(self):
        order = self.order(status=Order.COMPLETED)
        Review.objects.create(order_item=order.items.get(), product=self.tomat, buyer=self.buyer, rating=4, comment='Manis')
        Product.objects.create(seller=self.rival, category=self.sayuran, name='Selada', price=7000, stock=3, location='Bogor')

        data = self.send('get', f'products/{self.tomat.pk}/').json()

        self.assertEqual(data['seller'], 'budi')
        self.assertEqual([(r['buyer'], r['rating'], r['comment']) for r in data['reviews']], [('tono', 4, 'Manis')])
        self.assertNotIn('Tomat Cherry', [p['name'] for p in data['seller_products']])
        self.assertNotIn('Tomat Lama', [p['name'] for p in data['seller_products']])
        self.assertEqual([p['name'] for p in data['similar_products']], ['Selada'])

    def test_search_pagination(self):
        first = self.client.get(API + 'search/', {'limit': 2}).json()
        second = self.client.get(API + 'search/', {'limit': 2, 'page': 2}).json()

        self.assertEqual((first['count'], first['num_pages'], first['page']), (3, 2, 1))
        self.assertEqual(len(first['results']), 2)
        self.assertEqual(len(second['results']), 1)
        self.assertNotIn(second['results'][0]['id'], [p['id'] for p in first['results']])

    def test_order_detail_shows_given_review(self):
        order = self.order(status=Order.COMPLETED)
        item = order.items.get()
        self.assertIsNone(self.send('get', f'orders/{order.pk}/', self.buyer).json()['items'][0]['review'])

        self.send('post', f'reviews/{item.pk}/', self.buyer, {'rating': 5, 'comment': 'Segar'})
        review = self.send('get', f'orders/{order.pk}/', self.buyer).json()['items'][0]['review']

        self.assertEqual((review['rating'], review['comment']), (5, 'Segar'))


class ProductPhotoApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def png(self, name='foto.png'):
        buffer = BytesIO()
        Image.new('RGB', (10, 10), 'green').save(buffer, 'PNG')
        return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/png')

    def test_create_with_uploaded_photos_then_remove_extra(self):
        data = self.payload(image_url='', image=self.png(), extra_images=[self.png('a.png'), self.png('b.png')])
        created = self.client.post(API + 'my-products/', data, **auth(self.seller))

        self.assertEqual(created.status_code, 201, created.content)
        product = created.json()
        self.assertTrue(product['image_url'])
        self.assertEqual(len(product['images']), 2)

        first, second = product['images']
        updated = self.client.patch(
            API + f"my-products/{product['id']}/",
            encode_multipart(BOUNDARY, {'remove_images': [first['id']], 'extra_images': [self.png('c.png')]}),
            content_type=MULTIPART_CONTENT, **auth(self.seller),
        )

        self.assertEqual(updated.status_code, 200, updated.content)
        ids = [image['id'] for image in updated.json()['images']]
        self.assertNotIn(first['id'], ids)
        self.assertIn(second['id'], ids)
        self.assertEqual(len(ids), 2)

    def test_upload_rejects_non_image(self):
        bad = SimpleUploadedFile('x.txt', b'bukan gambar', content_type='text/plain')
        response = self.client.post(API + 'my-products/', self.payload(image_url='', image=bad), **auth(self.seller))

        self.assertEqual(response.status_code, 400)
        self.assertIn('image', response.json()['errors'])
