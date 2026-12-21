from django.conf import settings

from apps.tenants.context import tenant_context


def client_ip(request):
    if settings.TRUST_PROXY:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()  # the entry added by our own proxy
    return request.META.get("REMOTE_ADDR") or None


class RequestContextMiddleware:
    """Makes the logged-in user, their tenant and IP known to services, managers and the audit log."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user if request.user.is_authenticated else None
        with tenant_context(user.tenant if user else None, user, "web", client_ip(request)):
            return self.get_response(request)
