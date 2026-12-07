from django.urls import path

from .api import (
    api_login,
    api_logout,
    api_merchant,
    api_profile,
    api_profile_me,
    api_register,
    api_seller_application_review,
    api_seller_applications,
    api_seller_apply,
)
from .views import (
    login_view,
    logout_view,
    merchant_edit_view,
    profile_edit_view,
    profile_view,
    register_view,
    seller_application_list_view,
    seller_application_review_view,
    seller_apply_view,
)

app_name = 'authentication'

urlpatterns = [
    path('register/', register_view, name='register'),
    path('login/', login_view, name='login'),
    path('logout/', logout_view, name='logout'),
    path('profile/edit/', profile_edit_view, name='profile_edit'),
    path('profile/<str:username>/', profile_view, name='profile'),
    path('seller/apply/', seller_apply_view, name='seller_apply'),
    path('seller/applications/', seller_application_list_view, name='seller_applications'),
    path('seller/applications/<int:pk>/review/', seller_application_review_view,
        name='seller_application_review'),
    path('merchant/edit/', merchant_edit_view, name='merchant_edit'),
    path('api/login/', api_login, name='api_login'),
    path('api/logout/', api_logout, name='api_logout'),
    path('api/register/', api_register, name='api_register'),
    path('api/profile/', api_profile_me, name='api_profile_me'),
    path('api/profile/<str:username>/', api_profile, name='api_profile'),
    path('api/seller/apply/', api_seller_apply, name='api_seller_apply'),
    path('api/seller/applications/', api_seller_applications, name='api_seller_applications'),
    path('api/seller/applications/<int:pk>/review/', api_seller_application_review,
         name='api_seller_application_review'),
    path('api/merchant/', api_merchant, name='api_merchant'),
]
