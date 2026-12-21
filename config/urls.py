from django.urls import include, path

from apps.accounts import views as accounts
from apps.core import views as core
from apps.documents.views import file
from apps.events.views import notifications
from apps.mcp_server.views import mcp

urlpatterns = [
    path("", core.dashboard, name="dashboard"),
    path("healthz", accounts.healthz, name="healthz"),
    path("login/", accounts.LoginView.as_view(), name="login"),
    path("logout/", accounts.logout, name="logout"),
    path("password/", accounts.PasswordView.as_view(), name="password"),
    path("two-factor/", accounts.two_factor, name="two_factor"),
    path("notifications/", notifications, name="notifications"),
    path("users/", include("apps.accounts.urls")),
    path("audit/", include("apps.audit.urls")),
    path("claims/", include("apps.claims.urls")),
    path("inbox/", include("apps.intake.urls")),
    path("policies/", include("apps.policies.urls")),
    path("documents/", include("apps.documents.urls")),
    path("protocols/", include("apps.protocols.urls")),
    path("committee/", include("apps.committee.urls")),
    path("finance/", include("apps.finance.urls")),
    path("telegram/", include("apps.telegram_bot.urls")),
    path("tokens/", include("apps.mcp_server.urls")),
    path("mcp", mcp, name="mcp"),
    path("files/<slug:kind>/<uuid:pk>/<str:token>/", file, name="file"),
    path("settings/", include("apps.configuration.urls")),
]
handler403 = "apps.core.views.forbidden"
handler404 = "apps.core.views.not_found"
handler500 = "apps.core.views.server_error"
