from django.contrib.auth import authenticate
from django.db import IntegrityError, transaction
from django.forms.models import model_to_dict
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.authtoken.models import Token
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .forms import MerchantForm, ProfileForm, RegistrationForm, SellerReviewForm
from .models import Merchant, Profile, SellerApplication, User
from .permissions import IsAdmin, IsFarmer, IsSellerRole, has_role
from .views import _revoke_sessions, create_member, review_application


def exception_handler(exc, context):
    """Kontrak 401 lama (error_code/message) berlaku untuk semua API."""
    response = drf_exception_handler(exc, context)
    if isinstance(exc, (NotAuthenticated, AuthenticationFailed)):
        response.data = {'error_code': 'login_required', 'message': 'Silakan masuk terlebih dahulu.'}
    return response


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        user = authenticate(self.context['request'], **attrs)
        # Aturan sama dengan LoginForm: akun tanpa peran tidak boleh masuk.
        if user is None or not (user.is_superuser or user.roles.exists()):
            raise serializers.ValidationError('Username atau password tidak valid.')
        return {'user': user}


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def api_login(request):
    serializer = LoginSerializer(data=request.data, context={'request': request})
    serializer.is_valid(raise_exception=True)
    user = serializer.validated_data['user']
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        _revoke_sessions(user)  # satu login aktif per akun, sama seperti login web
        token = Token.objects.create(user=user)
    return Response({'token': token.key})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_logout(request):
    with transaction.atomic():
        User.objects.select_for_update().get(pk=request.user.pk)
        _revoke_sessions(request.user)
    return Response(status=204)


def form_errors(form):
    return Response({'errors': {field: list(errors) for field, errors in form.errors.items()}}, status=400)


def form_data(form_class, instance, request):
    """Isi form = nilai tersimpan ditimpa input: PATCH/PUT parsial tidak mengosongkan field lain."""
    stored = model_to_dict(instance, fields=form_class._meta.fields) if instance else {}
    return {**stored, **request.data.dict()} if hasattr(request.data, 'dict') else {**stored, **request.data}


def _merchant_data(merchant, is_owner):
    # Lokasi/kontak yang disembunyikan hanya terlihat oleh pemilik (sama seperti profile.html).
    data = {
        'name': merchant.name,
        'description': merchant.description,
        'location': merchant.location if merchant.show_location or is_owner else '',
        'contact': merchant.contact if merchant.show_contact or is_owner else '',
    }
    if is_owner:
        data |= {'show_location': merchant.show_location, 'show_contact': merchant.show_contact}
    return data


def _profile_data(request, user, profile):
    is_owner = request.user == user
    is_seller = has_role(user, 'farmer-seller')
    merchant = Merchant.objects.filter(owner=user).first() if is_seller else None
    return {
        'username': user.username,
        'photo': request.build_absolute_uri(profile.photo.url) if profile.photo else None,
        'bio': profile.bio,
        'location': profile.location,
        'community': profile.community,
        'is_owner': is_owner,
        'is_seller': is_seller,
        'merchant': _merchant_data(merchant, is_owner) if merchant else None,
    }


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def api_register(request):
    form = RegistrationForm(request.data)
    if not form.is_valid():
        return form_errors(form)
    user = create_member(form.cleaned_data)
    return Response({'id': user.pk, 'username': user.username, 'email': user.email}, status=201)


@api_view(['GET'])
def api_profile(request, username):
    user = get_object_or_404(User, username=username)
    profile, _ = Profile.objects.get_or_create(user=user)
    return Response(_profile_data(request, user, profile))


@api_view(['GET', 'PUT', 'PATCH'])
@permission_classes([IsAuthenticated])
def api_profile_me(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if request.method != 'GET':
        form = ProfileForm(form_data(ProfileForm, profile, request), request.FILES, instance=profile)
        if not form.is_valid():
            return form_errors(form)
        profile = form.save()
    return Response(_profile_data(request, request.user, profile))


def _application_data(application):
    return {
        'id': application.pk,
        'applicant': application.applicant.username,
        'status': application.status,
        'admin_note': application.admin_note,
        'created_at': application.created_at,
        'reviewed_at': application.reviewed_at,
    }


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated, IsFarmer])
def api_seller_apply(request):
    if request.method == 'POST':
        if has_role(request.user, 'farmer-seller'):
            return Response({'error': 'Kamu sudah menjadi penjual.'}, status=400)
        try:
            with transaction.atomic():
                application = SellerApplication.objects.create(applicant=request.user)
        except IntegrityError:
            return Response({'error': 'Pengajuanmu masih menunggu tinjauan Admin.'}, status=400)
        return Response(_application_data(application), status=201)
    applications = request.user.seller_applications.select_related('applicant')
    return Response({'applications': [_application_data(a) for a in applications]})


@api_view(['GET', 'PUT', 'PATCH'])
@permission_classes([IsAuthenticated, IsSellerRole])
def api_merchant(request):
    merchant = Merchant.objects.filter(owner=request.user).first()
    if request.method != 'GET':
        form = MerchantForm(form_data(MerchantForm, merchant, request), instance=merchant)
        if not form.is_valid():
            return form_errors(form)
        merchant = form.save(commit=False)
        merchant.owner = request.user
        merchant.save()
    return Response({'merchant': _merchant_data(merchant, True) if merchant else None})


@api_view(['GET'])
@permission_classes([IsAuthenticated, IsAdmin])
def api_seller_applications(request):
    pending = (SellerApplication.objects.filter(status=SellerApplication.Status.PENDING)
               .select_related('applicant').order_by('created_at'))
    return Response({'applications': [_application_data(a) | {'email': a.applicant.email} for a in pending]})


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsAdmin])
def api_seller_application_review(request, pk):
    form = SellerReviewForm(request.data)
    if not form.is_valid():
        return form_errors(form)
    if not review_application(pk, form.cleaned_data, request.user):
        return Response({'error': 'Pengajuan ini sudah ditinjau.'}, status=400)
    return Response(status=200)
