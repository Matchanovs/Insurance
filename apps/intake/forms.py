from django import forms

from apps.claims.models import ClaimType
from apps.core.forms import TenantForm, TenantModelForm

from .models import Mailbox


class MailboxForm(TenantModelForm):
    new_password = forms.CharField(
        label="Parol", required=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Gmail uchun: Google hisobida 2 bosqichli tekshiruvni yoqing va «App password» yarating. "
                  "Saqlangan parol ko'rsatilmaydi; bo'sh qoldirsangiz, o'zgarmaydi.")

    class Meta:
        model = Mailbox
        fields = ["name", "purpose", "imap_host", "port", "use_ssl", "username", "new_password", "folder", "is_active"]

    def clean(self):
        data = super().clean()
        new = data.get("new_password")
        if not new and not self.instance.password:
            self.add_error("new_password", "Parolni kiriting.")
        if self.instance.password and not new and {"imap_host", "username"} & set(self.changed_data):
            # otherwise a changed host would receive the stored password
            self.add_error("new_password", "Server yoki login o'zgarganda parolni qayta kiriting.")
        return data

    def save(self, commit=True):
        if self.cleaned_data.get("new_password"):
            self.instance.password = self.cleaned_data["new_password"].replace(" ", "") \
                if "gmail" in self.cleaned_data["imap_host"] else self.cleaned_data["new_password"]
        if {"imap_host", "username", "folder"} & set(self.changed_data):
            self.instance.last_uid, self.instance.uid_validity = 0, ""
        return super().save(commit)


class OpenClaimForm(TenantForm):
    claim_type = forms.ChoiceField(label="Da'vo turi", choices=ClaimType.choices)
    applicant_name = forms.CharField(label="Ariza beruvchi (qarindosh) F.I.Sh.", max_length=200, required=False)
    applicant_phone = forms.CharField(label="Telefoni", max_length=200, required=False)
    applicant_relation = forms.CharField(label="Qarindoshligi", max_length=100, required=False,
                                         help_text="Masalan: turmush o'rtog'i, o'g'li")
