from django.urls import path

from apps.committee.views import configure as committee
from apps.protocols.views import templates

from . import pages, views

app_name = "configuration"
urlpatterns = [
    path("", views.index, name="index"),
    path("company/", views.company, name="company"),
    path("settings/", views.settings_view, name="settings"),
    path("changes/", views.changes, name="changes"),
    path("changes/<uuid:pk>/", views.change, name="change"),
    path("changes/<uuid:pk>/decide/", views.decide, name="change_decide"),
    path("versions/<uuid:pk>/rollback/", views.rollback, name="rollback"),
    path("committee/", committee, name="committee"),
    path("templates/", templates, name="templates"),
    path("checklists/", pages.checklists_page, name="checklists"),
    path("rules/", pages.rules_page, name="rules"),
    path("messages/", pages.messages_page, name="messages"),
]
for crud in pages.CRUDS:
    urlpatterns += crud.urls()
