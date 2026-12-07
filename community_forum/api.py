from django.db.models import Count
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response

from authentication.api import form_errors

from .forms import CommentForm, PostForm
from .models import Comment, Post
from .views import FEED_ORDERING


def _comment_data(comment):
    return {
        'id': str(comment.pk),
        'creator': comment.creator.username,
        'content': comment.content,
        'created_at': comment.created_at,
    }


def _post_data(post, liked_ids, comments=False):
    data = {
        'id': str(post.pk),
        'creator': post.creator.username,
        'content': post.content,
        'created_at': post.created_at,
        'updated_at': post.updated_at,
        'is_edited': post.is_edited,
        'like_count': post.like_count,
        'comment_count': post.comment_count,
        'liked': post.pk in liked_ids,
    }
    if comments:
        data['comments'] = [_comment_data(c) for c in post.comments.all()]
    return data


def _liked_ids(user):
    return set(user.liked_posts.values_list('pk', flat=True)) if user.is_authenticated else set()


def _posts():
    return Post.objects.select_related('creator').annotate(
        like_count=Count('likes', distinct=True), comment_count=Count('comments', distinct=True),
    )


def _own_post(request, post_id):
    return get_object_or_404(_posts(), pk=post_id, creator=request.user)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticatedOrReadOnly])
def api_posts(request):
    if request.method == 'POST':
        form = PostForm(request.data)
        if not form.is_valid():
            return form_errors(form)
        post = form.save(commit=False)
        post.creator = request.user
        post.save()
        post = _posts().get(pk=post.pk)
        return Response(_post_data(post, set()), status=201)

    urut = request.query_params.get('urut')
    posts = _posts().order_by(*FEED_ORDERING[urut if urut in FEED_ORDERING else 'terbaru'])
    if creator := request.query_params.get('creator'):
        posts = posts.filter(creator__username=creator)
    liked = _liked_ids(request.user)
    return Response({'results': [_post_data(p, liked) for p in posts]})


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticatedOrReadOnly])
def api_post(request, post_id):
    if request.method == 'GET':
        post = get_object_or_404(_posts().prefetch_related('comments__creator'), pk=post_id)
        return Response(_post_data(post, _liked_ids(request.user), comments=True))
    post = _own_post(request, post_id)
    if request.method == 'DELETE':
        post.delete()
        return Response(status=204)
    form = PostForm({'content': post.content, **request.data}, instance=post)
    if not form.is_valid():
        return form_errors(form)
    form.save()
    return Response(_post_data(_own_post(request, post_id), _liked_ids(request.user)))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_like(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    liked = not post.likes.filter(pk=request.user.pk).exists()
    if liked:
        post.likes.add(request.user)
    else:
        post.likes.remove(request.user)
    return Response({'liked': liked, 'count': post.likes.count()})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_comments(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    form = CommentForm(request.data)
    if not form.is_valid():
        return form_errors(form)
    comment = form.save(commit=False)
    comment.post = post
    comment.creator = request.user
    comment.save()
    return Response(_comment_data(comment), status=201)


@api_view(['PUT', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def api_comment(request, post_id, comment_id):
    comment = get_object_or_404(Comment, pk=comment_id, post_id=post_id, creator=request.user)
    if request.method == 'DELETE':
        comment.delete()
        return Response(status=204)
    form = CommentForm({'content': comment.content, **request.data}, instance=comment)
    if not form.is_valid():
        return form_errors(form)
    return Response(_comment_data(form.save()))
