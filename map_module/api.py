from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response

from authentication.api import form_data, form_errors
from authentication.permissions import drf_permission

from .forms import LocationForm
from .models import Location
from .permissions import can_edit_location, can_manage_locations, is_admin
from .services import serialize_location

IsManager = drf_permission(can_manage_locations)


def _data(location, user):
    return serialize_location(location, user) | {
        'is_active': location.is_active,
        'detail_visibility': location.detail_visibility,
    }


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated, IsManager])
def api_mine(request):
    if request.method == 'POST':
        # Checkbox di form web = absen berarti mati; klien API yang tidak mengirimnya ingin lokasi aktif.
        data = {'is_active': True, **form_data(LocationForm, None, request)}
        form = LocationForm(data, user=request.user)
        if not form.is_valid():
            return form_errors(form)
        location = form.save(commit=False)
        location.owner = request.user
        location.save()
        return Response(_data(location, request.user), status=201)

    locations = Location.objects.select_related('owner').order_by('name')
    if not is_admin(request.user):
        locations = locations.filter(owner=request.user)
    return Response({'count': len(locations), 'results': [_data(loc, request.user) for loc in locations]})


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticatedOrReadOnly])
def api_location(request, pk):
    location = get_object_or_404(Location.objects.select_related('owner'), pk=pk)
    can_edit = can_edit_location(request.user, location)
    if request.method == 'GET':
        if not location.is_active and not can_edit:
            raise Http404
        return Response(_data(location, request.user))
    if not can_edit:
        raise PermissionDenied('Anda hanya dapat mengubah lokasi milik sendiri.')
    if request.method == 'DELETE':
        location.delete()
        return Response(status=204)
    form = LocationForm(form_data(LocationForm, location, request), instance=location, user=request.user)
    if not form.is_valid():
        return form_errors(form)
    return Response(_data(form.save(), request.user))
