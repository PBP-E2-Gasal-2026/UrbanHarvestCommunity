from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from authentication.api import _merchant_data, form_data, form_errors
from authentication.permissions import drf_permission

from . import cart
from .forms import ProductForm
from .models import CartItem, Order, OrderItem, Product
from .permissions import can_manage, is_seller
from .serializers import (
    CartItemSerializer,
    FacetSerializer,
    ManagedProductSerializer,
    OrderSerializer,
    StoreProductSerializer,
)
from .services import category_facets, search_products
from .views import (
    ORDER_TABS,
    PAGE_SIZE,
    _get_order_for,
    get_store_seller,
    store_data,
)

IsSeller = drf_permission(is_seller)


def _int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _cart_error(error):
    return Response({'error': str(error)}, status=400)


# ---------------------------------------------------------------- produk penjual


def _managed_product(request, pk):
    product = get_object_or_404(Product.objects.select_related('category', 'seller', 'seller__merchant'), pk=pk)
    if not can_manage(request.user, product):
        raise PermissionDenied('Kamu hanya dapat mengelola produk milikmu sendiri.')
    return product


def _product_data(product):
    return ManagedProductSerializer(product).data


def _product_form_data(request, instance):
    data = form_data(ProductForm, instance, request)
    if hasattr(request.data, 'getlist'):
        data['remove_images'] = request.data.getlist('remove_images')
    return data


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated, IsSeller])
def api_my_products(request):
    if request.method == 'POST':
        form = ProductForm({'is_active': True, **_product_form_data(request, None)}, request.FILES)
        if not form.is_valid():
            return form_errors(form)
        product = form.save(commit=False)
        product.seller = request.user
        product.save()
        form.save_images(product)
        return Response(_product_data(product), status=201)
    products = Product.objects.filter(seller=request.user).select_related('category', 'seller', 'seller__merchant')
    return Response({
        'active': [_product_data(p) for p in products if p.is_active],
        'archived': [_product_data(p) for p in products if not p.is_active],
    })


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated, IsSeller])
def api_my_product(request, pk):
    product = _managed_product(request, pk)
    if request.method == 'DELETE':
        if product.is_active:
            return Response({'error': 'Arsipkan produk terlebih dahulu sebelum menghapus permanen.'}, status=400)
        product.delete()
        return Response(status=204)
    if request.method != 'GET':
        form = ProductForm(_product_form_data(request, product), request.FILES, instance=product)
        if not form.is_valid():
            return form_errors(form)
        product = form.save()
    return Response(_product_data(product))


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsSeller])
def api_product_archive(request, pk):
    product = _managed_product(request, pk)
    product.is_active = not product.is_active
    product.save(update_fields=['is_active', 'updated_at'])
    return Response(_product_data(product))


# ------------------------------------------------------------ etalase & katalog


@api_view(['GET'])
def api_store(request, username):
    seller = get_store_seller(username)
    data = store_data(seller, request.query_params)
    page = Paginator(data['products'], PAGE_SIZE).get_page(request.query_params.get('page'))
    merchant = getattr(seller, 'merchant', None)
    return Response({
        'seller': seller.username,
        'merchant': _merchant_data(merchant, request.user == seller) if merchant else None,
        **{key: data[key] for key in (
            'product_count', 'available_count', 'sold_total', 'rating_avg', 'rating_count', 'main_location')},
        'categories': [{'name': c.name, 'slug': c.slug} for c in data['store_categories']],
        'page': page.number,
        'num_pages': page.paginator.num_pages,
        'count': page.paginator.count,
        'results': StoreProductSerializer(page, many=True).data,
    })


@api_view(['GET'])
def api_facets(request):
    """Jumlah produk per kategori untuk filter yang sedang berlaku (padanan facets katalog web)."""
    _, params = search_products(request.query_params)
    categories = FacetSerializer(category_facets(params), many=True).data
    return Response({'all_count': sum(c['count'] for c in categories), 'categories': categories})


# --------------------------------------------------------------------- keranjang


def _cart_data(user):
    items = list(cart.cart_items(user))
    return {
        'items': CartItemSerializer(items, many=True).data,
        'total': cart.selected_total(items),
        'selected_count': sum(item.quantity for item in items if item.selected),
        'count': sum(item.quantity for item in items),
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def api_cart(request):
    return Response(_cart_data(request.user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_cart_add(request, pk):
    product = get_object_or_404(Product.objects.active(), pk=pk)
    try:
        cart.add_to_cart(request.user, product, _int(request.data.get('quantity'), 1))
    except cart.CartError as error:
        return _cart_error(error)
    return Response({'message': f'{product.name} ditambahkan ke keranjang.', 'count': cart.cart_count(request.user)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_buy_now(request, pk):
    product = get_object_or_404(Product.objects.active(), pk=pk)
    try:
        cart.buy_now(request.user, product, _int(request.data.get('quantity'), 1))
    except cart.CartError as error:
        return _cart_error(error)
    return Response(_cart_data(request.user))


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def api_cart_item(request, pk):
    item = get_object_or_404(CartItem, pk=pk, user=request.user)
    if request.method == 'DELETE':
        item.delete()
        return Response(status=204)
    try:
        cart.update_quantity(item, _int(request.data.get('quantity'), item.quantity))
    except cart.CartError as error:
        return _cart_error(error)
    return Response(_cart_data(request.user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_cart_select(request):
    selected = str(request.data.get('selected')).lower() in ('1', 'true')
    target, target_id = request.data.get('target', 'all'), _int(request.data.get('id'), None)
    if target == 'item' and target_id:
        cart.set_selected(request.user, selected, item_id=target_id)
    elif target == 'seller' and target_id:
        cart.set_selected(request.user, selected, seller_id=target_id)
    else:
        cart.set_selected(request.user, selected)
    return Response(_cart_data(request.user))


# ----------------------------------------------------------------------- pesanan


def _order_data(order, user):
    return OrderSerializer(order, context={'user': user}).data


def _order_list(request, orders):
    status = request.query_params.get('status', '')
    counts = {key: orders.filter(status=key).count() for key, _ in ORDER_TABS if key}
    if status in counts:
        orders = orders.filter(status=status)
    orders = orders.select_related('buyer', 'seller').prefetch_related('items__review')
    data = OrderSerializer(orders, many=True, context={'user': request.user}).data
    return Response({'orders': data, 'counts': counts})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_checkout(request):
    try:
        orders = cart.checkout(request.user, note=str(request.data.get('note', '')).strip()[:500])
    except cart.CartError as error:
        return _cart_error(error)
    return Response({'orders': [_order_data(order, request.user) for order in orders]}, status=201)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def api_orders(request):
    return _order_list(request, Order.objects.filter(buyer=request.user))


@api_view(['GET'])
@permission_classes([IsAuthenticated, IsSeller])
def api_sales(request):
    return _order_list(request, Order.objects.filter(seller=request.user))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def api_order(request, pk):
    return Response(_order_data(_get_order_for(request, pk), request.user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_order_action(request, pk, action):
    order = _get_order_for(request, pk)
    try:
        cart.change_status(order, request.user, action, reason=str(request.data.get('reason', '')))
    except cart.CartError as error:
        return _cart_error(error)
    return Response(_order_data(order, request.user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_review(request, pk):
    item = get_object_or_404(OrderItem.objects.select_related('order'), pk=pk, order__buyer=request.user)
    try:
        review = cart.add_review(
            item, request.user, _int(request.data.get('rating'), 0), str(request.data.get('comment', '')))
    except cart.CartError as error:
        return _cart_error(error)
    return Response({'id': review.pk, 'rating': review.rating, 'comment': review.comment}, status=201)
