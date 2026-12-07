import uuid

from django.test import TestCase

from authentication.test_api import auth, make_user

from .models import Comment, Post


class ForumApiTestCase(TestCase):
    def setUp(self):
        self.rani = make_user('rani', 'farmer')
        self.budi = make_user('budi', 'farmer')
        self.post = Post.objects.create(creator=self.rani, content='Tomat saya kena hama')
        self.comment = Comment.objects.create(post=self.post, creator=self.rani, content='Coba pestisida nabati')

    def send(self, method, url, user=None, data=None):
        extra = auth(user) if user else {}
        return getattr(self.client, method)(url, data, content_type='application/json', **extra) \
            if data is not None else getattr(self.client, method)(url, **extra)


class PostListApiTests(ForumApiTestCase):
    url = '/forum/api/posts/'

    def test_guest_reads_feed_with_counts(self):
        self.post.likes.add(self.budi)

        data = self.client.get(self.url).json()['results']

        self.assertEqual(len(data), 1)
        post = data[0]
        self.assertEqual((post['creator'], post['content']), ('rani', 'Tomat saya kena hama'))
        self.assertEqual((post['like_count'], post['comment_count'], post['liked']), (1, 1, False))

    def test_liked_flag_follows_token_user(self):
        self.post.likes.add(self.budi)

        self.assertTrue(self.client.get(self.url, **auth(self.budi)).json()['results'][0]['liked'])
        self.assertFalse(self.client.get(self.url, **auth(self.rani)).json()['results'][0]['liked'])

    def test_ordering_and_creator_filter(self):
        newer = Post.objects.create(creator=self.budi, content='Post baru')
        self.post.likes.add(self.budi)

        latest = [p['id'] for p in self.client.get(self.url).json()['results']]
        popular = [p['id'] for p in self.client.get(self.url, {'urut': 'populer'}).json()['results']]
        mine = [p['id'] for p in self.client.get(self.url, {'creator': 'budi'}).json()['results']]

        self.assertEqual(latest[0], str(newer.pk))
        self.assertEqual(popular[0], str(self.post.pk))
        self.assertEqual(mine, [str(newer.pk)])
        unknown_order = self.client.get(self.url, {'urut': 'asal'}).json()['results']
        self.assertEqual(unknown_order[0]['id'], str(newer.pk))

    def test_create_requires_login_and_validates(self):
        self.assertEqual(self.send('post', self.url, data={'content': 'x'}).status_code, 401)
        self.assertEqual(self.send('post', self.url, self.budi, {'content': ''}).status_code, 400)
        too_long = self.send('post', self.url, self.budi, {'content': 'kata ' * 1001})
        self.assertEqual(too_long.status_code, 400)
        self.assertIn('content', too_long.json()['errors'])

        created = self.send('post', self.url, self.budi, {'content': 'Halo kebun'})

        self.assertEqual(created.status_code, 201)
        self.assertEqual(Post.objects.get(pk=created.json()['id']).creator, self.budi)


class PostDetailApiTests(ForumApiTestCase):
    def url(self, pk=None):
        return f'/forum/api/posts/{pk or self.post.pk}/'

    def test_detail_includes_comments(self):
        data = self.client.get(self.url()).json()

        self.assertEqual([c['content'] for c in data['comments']], ['Coba pestisida nabati'])
        self.assertEqual(data['comments'][0]['creator'], 'rani')
        self.assertEqual(self.client.get(self.url(uuid.uuid4())).status_code, 404)

    def test_owner_edits_and_deletes_others_cannot(self):
        self.assertEqual(self.send('patch', self.url(), self.budi, {'content': 'curang'}).status_code, 404)
        self.assertEqual(self.send('delete', self.url(), self.budi).status_code, 404)
        self.assertEqual(self.send('patch', self.url(), data={'content': 'x'}).status_code, 401)

        edited = self.send('patch', self.url(), self.rani, {'content': 'Sudah teratasi'})
        self.assertEqual((edited.status_code, edited.json()['content']), (200, 'Sudah teratasi'))
        self.assertEqual(self.send('patch', self.url(), self.rani, {'content': ''}).status_code, 400)

        self.assertEqual(self.send('delete', self.url(), self.rani).status_code, 204)
        self.assertFalse(Post.objects.exists())


class LikeApiTests(ForumApiTestCase):
    def test_like_toggles(self):
        url = f'/forum/api/posts/{self.post.pk}/like/'

        liked = self.send('post', url, self.budi)
        unliked = self.send('post', url, self.budi)

        self.assertEqual(liked.json(), {'liked': True, 'count': 1})
        self.assertEqual(unliked.json(), {'liked': False, 'count': 0})

    def test_like_needs_login_and_existing_post(self):
        self.assertEqual(self.send('post', f'/forum/api/posts/{self.post.pk}/like/').status_code, 401)
        self.assertEqual(self.send('post', f'/forum/api/posts/{uuid.uuid4()}/like/', self.budi).status_code, 404)


class CommentApiTests(ForumApiTestCase):
    def url(self, comment=None):
        base = f'/forum/api/posts/{self.post.pk}/comments/'
        return f'{base}{comment.pk}/' if comment else base

    def test_create_comment(self):
        self.assertEqual(self.send('post', self.url(), data={'content': 'x'}).status_code, 401)
        self.assertEqual(self.send('post', self.url(), self.budi, {'content': ''}).status_code, 400)

        created = self.send('post', self.url(), self.budi, {'content': 'Coba abu dapur'})

        self.assertEqual(created.status_code, 201)
        self.assertEqual(self.post.comments.count(), 2)
        self.assertEqual(created.json()['creator'], 'budi')

    def test_owner_edits_and_deletes_own_comment_only(self):
        self.assertEqual(self.send('patch', self.url(self.comment), self.budi, {'content': 'x'}).status_code, 404)
        self.assertEqual(self.send('delete', self.url(self.comment), self.budi).status_code, 404)

        edited = self.send('patch', self.url(self.comment), self.rani, {'content': 'Revisi'})
        self.assertEqual((edited.status_code, edited.json()['content']), (200, 'Revisi'))
        self.assertEqual(self.send('delete', self.url(self.comment), self.rani).status_code, 204)
        self.assertFalse(Comment.objects.exists())

    def test_comment_must_belong_to_post(self):
        other = Post.objects.create(creator=self.budi, content='Lain')
        url = f'/forum/api/posts/{other.pk}/comments/{self.comment.pk}/'

        self.assertEqual(self.send('delete', url, self.rani).status_code, 404)
