from django.urls import path

from . import connected_views as views

urlpatterns = [
    path('', views.accounts, name='connected_accounts'),
    path('link-token/', views.link_token, name='connected_link_token'),
    path('exchange/', views.exchange, name='connected_exchange'),
    path('refresh/', views.refresh, name='connected_refresh'),
    path('<int:pk>/label/', views.label, name='connected_label'),
    path('<int:pk>/disconnect/', views.disconnect, name='connected_disconnect'),
]
