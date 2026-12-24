from django.urls import path

from . import views

app_name = "committee"
urlpatterns = [
    path("", views.queue, name="queue"),
    path("claim/<uuid:claim_pk>/send/", views.send, name="send"),
    path("claim/<uuid:claim_pk>/vote/", views.vote, name="vote"),
    path("claim/<uuid:claim_pk>/signatures/", views.signature_sheet, name="signatures"),
]
