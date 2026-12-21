from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm

from apps.core.forms import StyledMixin, TenantModelForm

from .models import Role, User


class LoginForm(StyledMixin, AuthenticationForm):
    error_messages = {
        "invalid_login": "Login yoki parol noto'g'ri.",
        "inactive": "Bu foydalanuvchi o'chirilgan.",
    }

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()


class UserForm(TenantModelForm):
    roles = forms.MultipleChoiceField(label="Rollar", choices=Role.choices, widget=forms.CheckboxSelectMultiple)
    password = forms.CharField(
        label="Parol", required=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Kamida 10 belgi. Tahrirlashda bo'sh qoldirsangiz, parol o'zgarmaydi.",
    )

    class Meta:
        model = User
        fields = ["full_name", "username", "roles", "short_name_cyrillic", "position_cyrillic", "is_active"]

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()

    def clean_password(self):
        password = self.cleaned_data.get("password")
        if not password and self.instance._state.adding:
            raise forms.ValidationError("Yangi foydalanuvchi uchun parol kiriting.")
        if password:
            password_validation.validate_password(password, self.instance)
        return password


class TokenForm(StyledMixin, forms.Form):
    code = forms.CharField(
        label="6 xonali kod", max_length=6, min_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "autofocus": True}),
    )
