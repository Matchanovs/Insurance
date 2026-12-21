from django.urls import path

from . import views

app_name = "accounts"
urlpatterns = [
    path("", views.users, name="users"),
    path("new/", views.user_edit, name="user_new"),
    path("<uuid:pk>/", views.user_edit, name="user_edit"),
    path("<uuid:pk>/reset-2fa/", views.reset_two_factor, name="reset_2fa"),
]
