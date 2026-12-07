"""Serializer Django REST Framework untuk modul Peta Kebun.

Bentuk JSON satu lokasi tetap didefinisikan di satu tempat, ``services.serialize_location``,
supaya web (Leaflet) dan aplikasi mobile (Flutter) membaca data yang persis sama, termasuk
aturan privasi alamat lengkap & kontak. Serializer ini membungkusnya untuk view DRF.

Validasi input (POST/PATCH) tetap memakai ``LocationForm`` agar aturan web dan mobile sama
persis (lihat README bagian "Alur Integrasi").
"""

from rest_framework import serializers

from .models import Location
from .services import serialize_location


class LocationSerializer(serializers.ModelSerializer):
    """Satu lokasi untuk respons API.

    Context:
    - ``request`` (wajib): menentukan apakah alamat lengkap & kontak boleh ditampilkan.
    - ``manage`` (opsional): tambahkan ``is_active`` dan ``detail_visibility`` untuk
      halaman "Lokasi saya" (pemilik/Admin).
    - ``distances`` (opsional): ``{pk: km}`` untuk mengisi ``distance_km``.
    """

    class Meta:
        model = Location
        fields = (
            'id',
            'kind',
            'name',
            'latitude',
            'longitude',
            'area',
            'description',
            'commodities',
            'schedule',
            'managed_by',
            'photo_url',
            'address',
            'contact_info',
            'detail_visibility',
            'is_active',
        )
        read_only_fields = fields

    def to_representation(self, instance):
        user = self.context['request'].user
        distance_km = (self.context.get('distances') or {}).get(instance.pk)
        data = serialize_location(instance, user, distance_km=distance_km)
        if self.context.get('manage'):
            data |= {'is_active': instance.is_active, 'detail_visibility': instance.detail_visibility}
        return data
