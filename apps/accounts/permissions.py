from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def role_required(*roles):
    """The user must be logged in and hold at least one of the roles."""

    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.has_role(*roles):
                raise PermissionDenied("Bu sahifa uchun ruxsatingiz yo'q.")
            return view(request, *args, **kwargs)

        wrapped.required_roles = roles
        return wrapped

    return decorator


def check_role(user, *roles):
    if user is None or not user.has_role(*roles):
        raise PermissionDenied("Bu amal uchun ruxsatingiz yo'q.")
