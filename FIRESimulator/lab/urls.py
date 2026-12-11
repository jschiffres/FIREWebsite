from django.urls import include, path

from . import views

urlpatterns = [
    path('', views.home, name='lab_home'),
    path('<uuid:pk>/', views.scenario, name='lab_scenario'),
    path('connected/', include('lab.connected_urls')),
    path('mine/', views.mine, name='lab_mine'),
    path('coast/', views.coast, name='lab_coast'),
    path('achievements/', views.achievement_page, name='lab_achievements'),
    path('compare/', views.compare, name='lab_compare'),
    path('<uuid:pk>/scenarios/', views.variant_save, name='lab_variant_add'),
    path('<uuid:pk>/scenarios/<int:vid>/', views.variant_save, name='lab_variant_edit'),
    path('<uuid:pk>/scenarios/<int:vid>/delete/', views.variant_delete, name='lab_variant_delete'),
    path('<uuid:pk>/scenarios/<int:vid>/run/', views.variant_run, name='lab_variant_run'),
    path('from-plan/<uuid:plan_id>/', views.from_plan, name='lab_from_plan'),
    path('share/<str:token>/', views.shared, name='lab_shared'),
    path('<uuid:pk>/share/', views.share_settings, name='lab_share'),
    path('<uuid:pk>/rename/', views.rename, name='lab_rename'),
    path('<uuid:pk>/remove/', views.remove, name='lab_remove'),
    path('<uuid:pk>/duplicate/', views.duplicate, name='lab_duplicate'),
    path('<uuid:pk>/export.csv', views.export_csv, name='lab_export_csv'),
    path('<uuid:pk>/export.pdf', views.export_pdf, name='lab_export_pdf'),
    path('<uuid:pk>/item/', views.save_item, name='lab_item_add'),
    path('<uuid:pk>/quick-add/', views.quick_add, name='lab_quick_add'),
    path('<uuid:pk>/item/<int:item_pk>/', views.save_item, name='lab_item_edit'),
    path('<uuid:pk>/item/<int:item_pk>/delete/', views.delete_item, name='lab_item_delete'),
    path('<uuid:pk>/settings/', views.settings_view, name='lab_settings'),
    path('<uuid:pk>/allocate/', views.allocate, name='lab_allocate'),
        path('<uuid:pk>/sample/', views.end_sample, name='lab_sample'),
]
