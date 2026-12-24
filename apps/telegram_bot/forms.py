from django import forms

from apps.core.forms import TenantForm, TenantModelForm

from .models import TelegramBot
from .services import digest
from .texts import TEMPLATES
from .webhook import token_in_use


class BotForm(TenantModelForm):
    new_token = forms.CharField(label="BotFather bergan token", required=False,
                                widget=forms.PasswordInput(attrs={"autocomplete": "off"}),
                                help_text="Saqlangan token ko'rsatilmaydi; bo'sh qoldirsangiz, o'zgarmaydi.")

    class Meta:
        model = TelegramBot
        fields = ["new_token", "is_active"]

    def clean_new_token(self):
        import re

        token = self.cleaned_data["new_token"].strip()
        if not token and not self.instance.bot_token:
            raise forms.ValidationError("Tokenni kiriting.")
        if token and not re.fullmatch(r"\d{5,15}:[\w-]{30,60}", token):
            raise forms.ValidationError("Token shakli noto'g'ri. BotFather bergan matnni to'liq nusxalang.")
        if token and token_in_use(digest(token), self.instance.pk):
            raise forms.ValidationError("Bu bot allaqachon ulangan.")
        return token

    def save(self, commit=True):
        if self.cleaned_data["new_token"]:
            self.instance.bot_token = self.cleaned_data["new_token"]
            self.instance.token_hash = digest(self.instance.bot_token)
            self.instance.username = ""
        return super().save(commit)


class MessagesForm(TenantForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for code, (title, _, allowed) in TEMPLATES.items():
            self.fields[code] = forms.CharField(
                label=title, max_length=3000,
                help_text="O'rinbosarlar: " + ", ".join(f"{{{a}}}" for a in sorted(allowed)),
                widget=forms.Textarea(attrs={"rows": 4, "class": "form-control"}))
