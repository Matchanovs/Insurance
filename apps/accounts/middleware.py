from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse

from .models import Role


class AccessMiddleware:
    """Closes sessions of disabled companies and sends administrators to two-step login when it is required."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated:
            if not user.tenant.is_active:
                from django.contrib.auth import logout

                logout(request)
                return redirect("login")
            if settings.REQUIRE_ADMIN_2FA and user.has_role(Role.ADMIN) and not user.is_verified():
                open_urls = {reverse(n) for n in ("two_factor", "logout", "healthz")}
                if request.path not in open_urls and not request.path.startswith(settings.STATIC_URL):
                    return redirect("two_factor")
        return self.get_response(request)
