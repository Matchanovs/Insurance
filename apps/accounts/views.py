import base64
import io

import segno
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST
from django_otp import login as otp_login
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.audit.middleware import client_ip
from apps.audit.services import record
from apps.tenants.context import tenant_context

from .forms import LoginForm, TokenForm, UserForm
from .models import Role, User
from .permissions import role_required
from .services import save_user

MAX_ATTEMPTS, LOCK_SECONDS = 5, 15 * 60


def healthz(request):
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    cache.set("healthz", 1, 5)
    return HttpResponse("ok", content_type="text/plain")


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def _key(self):
        return f"login:{self.request.POST.get('username', '').strip().lower()[:150]}:{client_ip(self.request)}"

    def post(self, request, *args, **kwargs):
        if cache.get(self._key(), 0) >= MAX_ATTEMPTS:
            form = self.get_form_class()(request)
            return render(request, self.template_name, {
                "form": form, "locked": "Juda ko'p noto'g'ri urinish. 15 daqiqadan keyin qayta urinib ko'ring.",
            }, status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        cache.delete(self._key())
        user = form.get_user()
        auth_login(self.request, user)
        with tenant_context(user.tenant, user, "web", client_ip(self.request)):
            record("auth.login", user)
        return redirect(self.get_success_url())

    def form_invalid(self, form):
        key = self._key()
        cache.add(key, 0, LOCK_SECONDS)
        cache.incr(key)
        user = User.objects.filter(username=self.request.POST.get("username", "").strip().lower()).first()
        if user:
            with tenant_context(user.tenant, None, "web", client_ip(self.request)):
                record("auth.login_failed", user)
        return super().form_invalid(form)


@require_POST
def logout(request):
    if request.user.is_authenticated:
        record("auth.logout", request.user)
    auth_logout(request)
    return redirect("login")


class PasswordView(auth_views.PasswordChangeView):
    template_name = "accounts/password.html"
    success_url = reverse_lazy("dashboard")

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        for f in form.fields.values():
            f.widget.attrs["class"] = "form-control"
        return form

    def form_valid(self, form):
        response = super().form_valid(form)
        # keep the two-step verification of this session
        device = TOTPDevice.objects.filter(user=self.request.user, confirmed=True).first()
        if device and self.request.user.is_verified():
            otp_login(self.request, device)
        record("auth.password_changed", self.request.user)
        messages.success(self.request, "Parol o'zgartirildi.")
        return response


@login_required
def two_factor(request):
    """First visit shows a QR code to connect an authenticator app; later visits only ask for the code."""
    if request.user.is_verified():
        return redirect("dashboard")
    device = TOTPDevice.objects.filter(user=request.user).order_by("-confirmed").first()
    if device is None:
        device = TOTPDevice.objects.create(user=request.user, name="asosiy", confirmed=False)
    form = TokenForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if device.verify_token(form.cleaned_data["code"]):
            if not device.confirmed:
                device.confirmed = True
                device.save()
                record("auth.2fa_enabled", request.user)
            otp_login(request, device)
            record("auth.2fa_verified", request.user)
            return redirect("dashboard")
        record("auth.2fa_failed", request.user)
        form.add_error("code", "Kod noto'g'ri yoki eskirgan.")
    qr = secret = None
    if not device.confirmed:
        buffer = io.BytesIO()
        segno.make(device.config_url).save(buffer, kind="svg", scale=5, border=2)
        qr = base64.b64encode(buffer.getvalue()).decode()
        secret = base64.b32encode(device.bin_key).decode()
    return render(request, "accounts/two_factor.html", {"form": form, "qr": qr, "secret": secret})


@role_required(Role.ADMIN)
def users(request):
    return render(request, "accounts/users.html", {"users": User.in_tenant()})


@role_required(Role.ADMIN)
def user_edit(request, pk=None):
    user = get_object_or_404(User.in_tenant(), pk=pk) if pk else User()
    form = UserForm(request.POST or None, instance=user, initial={"roles": user.roles})
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.roles = form.cleaned_data["roles"]
        try:
            save_user(user, form.cleaned_data["password"])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Foydalanuvchi saqlandi.")
            return redirect("accounts:users")
    return render(request, "accounts/user_edit.html", {"form": form, "object": user if pk else None})


@role_required(Role.ADMIN)
@require_POST
def reset_two_factor(request, pk):
    user = get_object_or_404(User.in_tenant(), pk=pk)
    TOTPDevice.objects.filter(user=user).delete()
    record("auth.2fa_reset", user)
    messages.success(request, "Ikki bosqichli kirish bekor qilindi. Foydalanuvchi keyingi kirishda qayta ulaydi.")
    return redirect("accounts:user_edit", pk=user.pk)
