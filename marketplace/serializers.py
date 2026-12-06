from rest_framework import serializers

from . import cart
from .models import CartItem, Category, Order, OrderItem, Product, ProductImage, Review


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ('name', 'slug')


class FacetSerializer(serializers.ModelSerializer):
    count = serializers.IntegerField(source='product_count')

    class Meta:
        model = Category
        fields = ('id', 'name', 'slug', 'count')


class CoordinateField(serializers.Field):
    def to_representation(self, value):
        return float(value)


class ProductSerializer(serializers.ModelSerializer):
    image_url = serializers.CharField(source='photo_url')
    is_available = serializers.BooleanField()
    category = CategorySerializer()
    merchant = serializers.CharField(source='merchant_name')
    latitude = CoordinateField()
    longitude = CoordinateField()
    updated_at = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'description', 'image_url', 'price', 'unit', 'stock', 'min_order', 'is_available',
            'category', 'merchant', 'location', 'latitude', 'longitude', 'updated_at',
        )

    def get_updated_at(self, product):
        return product.updated_at.isoformat()


class ProductImageSerializer(serializers.ModelSerializer):
    url = serializers.CharField(source='image.url')

    class Meta:
        model = ProductImage
        fields = ('id', 'url')


class ManagedProductSerializer(ProductSerializer):
    images = ProductImageSerializer(many=True)

    class Meta(ProductSerializer.Meta):
        fields = (
            *ProductSerializer.Meta.fields,
            'is_active', 'category_id', 'harvested_at', 'pickup_address', 'pickup_notes', 'images',
        )


class StoreProductSerializer(ProductSerializer):
    sold_count = serializers.IntegerField()
    rating_avg = serializers.FloatField(allow_null=True)
    rating_count = serializers.IntegerField()

    class Meta(ProductSerializer.Meta):
        fields = (*ProductSerializer.Meta.fields, 'sold_count', 'rating_avg', 'rating_count')


class ProductReviewSerializer(serializers.ModelSerializer):
    buyer = serializers.CharField(source='buyer.username')

    class Meta:
        model = Review
        fields = ('buyer', 'rating', 'comment', 'created_at')


class CartItemSerializer(serializers.ModelSerializer):
    subtotal = serializers.IntegerField()
    seller_id = serializers.IntegerField(source='product.seller_id')
    seller = serializers.CharField(source='product.seller.username')
    product = ProductSerializer()

    class Meta:
        model = CartItem
        fields = ('id', 'quantity', 'selected', 'subtotal', 'seller_id', 'seller', 'product')


class ItemReviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = Review
        fields = ('rating', 'comment', 'created_at')


class OrderItemSerializer(serializers.ModelSerializer):
    subtotal = serializers.IntegerField()
    can_review = serializers.SerializerMethodField()
    review = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = (
            'id', 'product_id', 'product_name', 'price', 'quantity', 'subtotal', 'pickup_location',
            'can_review', 'review',
        )

    def get_can_review(self, item):
        return cart.can_review(item, self.context['user'])

    def get_review(self, item):
        review = getattr(item, 'review', None)
        return ItemReviewSerializer(review).data if review else None


class OrderSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display')
    buyer = serializers.CharField(source='buyer.username')
    seller = serializers.CharField(source='seller.username', allow_null=True)
    actions = serializers.SerializerMethodField()
    items = OrderItemSerializer(many=True)

    class Meta:
        model = Order
        fields = (
            'id', 'status', 'status_label', 'note', 'cancel_reason', 'total', 'created_at', 'updated_at',
            'buyer', 'seller', 'actions', 'items',
        )

    def get_actions(self, order):
        return cart.allowed_actions(order, self.context['user'])
