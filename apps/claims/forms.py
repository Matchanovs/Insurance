from datetime import date

from django import forms

from apps.accounts.models import Role, User
from apps.core.forms import DATE_FORMATS, MoneyField, TenantForm, TenantModelForm, date_input

from .fields import fields_for
from .models import LoanDebt, Note, Party


class FactsForm(TenantForm):
    """Every protocol field with its source and a "tasdiqlandi" tick."""

    def __init__(self, *args, claim, facts, **kwargs):
        super().__init__(*args, **kwargs)
        self.claim, self.stored = claim, facts
        self.specs = fields_for(claim.claim_type)
        for f in self.specs:
            fact = facts.get(f.key)
            initial = fact.value if fact else ""
            css = {"class": "form-control"}
            if f.kind == "date":
                field = forms.DateField(required=False, input_formats=DATE_FORMATS, widget=date_input(**css))
            elif f.kind == "money":
                from decimal import Decimal

                field = MoneyField(required=False, widget=forms.TextInput(attrs={**css, "inputmode": "decimal"}))
                initial = Decimal(initial) if initial else None
            elif f.kind == "choice":
                field = forms.ChoiceField(required=False, choices=[("", "—"), *f.choices],
                                          widget=forms.Select(attrs={"class": "form-select"}))
            elif f.kind == "time":
                field = forms.RegexField(r"^([01]\d|2[0-3]):[0-5]\d$", required=False,
                                         widget=forms.TextInput(attrs={**css, "placeholder": "15:00", "maxlength": 5}),
                                         error_messages={"invalid": "Vaqtni SS:DD shaklida yozing."})
            elif f.kind == "long":
                field = forms.CharField(required=False, max_length=1000,
                                        widget=forms.Textarea(attrs={**css, "rows": 2}))
            else:
                field = forms.CharField(required=False, max_length=300, widget=forms.TextInput(attrs=css))
            if f.kind == "date" and initial:
                initial = date.fromisoformat(initial)
            field.label, field.initial = f.label, initial
            self.fields[f.key] = field
            self.fields[f"ok_{f.key}"] = forms.BooleanField(
                required=False, initial=bool(fact and fact.confirmed_by_id), label="Tasdiqlandi",
                widget=forms.CheckboxInput(attrs={"class": "form-check-input", "data-ok": ""}))

    def clean(self):
        import re
        import unicodedata

        data = super().clean()
        for f in self.specs:
            value = data.get(f.key)
            if isinstance(value, str) and value:  # control characters would break the Word file
                data[f.key] = re.sub(r"\s+", " ", "".join(
                    ch for ch in value if unicodedata.category(ch) != "Cc" or ch in "\n\t")).strip()
            if data.get(f"ok_{f.key}") and not value and f.key not in self.errors:
                self.add_error(f.key, "Bo'sh maydonni tasdiqlab bo'lmaydi.")
        return data

    def groups(self):
        out = {}
        for f in self.specs:
            fact = self.stored.get(f.key)
            out.setdefault(f.group, []).append({"field": self[f.key], "ok": self[f"ok_{f.key}"], "fact": fact,
                                                "spec": f})
        return out.items()

    def values(self):
        return {f.key: self.cleaned_data.get(f.key) for f in self.specs}

    def confirmed(self):
        return {f.key for f in self.specs if self.cleaned_data.get(f"ok_{f.key}")}


class LoanForm(TenantModelForm):
    loan_amount = MoneyField(label="Kredit summasi")
    principal_balance = MoneyField(label="Asosiy qarz qoldig'i")
    interest = MoneyField(label="Hisoblangan foiz")
    total_stated = MoneyField(label="Bank ko'rsatgan jami")

    class Meta:
        model = LoanDebt
        fields = ["loan_contract_number", "loan_amount", "principal_balance", "interest", "total_stated",
                  "statement_date"]


class NoteForm(TenantForm):
    kind = forms.ChoiceField(label="Turi", choices=Note.Kind.choices)
    text = forms.CharField(label="Matn", max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))


class ApplicantForm(TenantModelForm):
    relation = forms.CharField(label="Qarindoshligi", max_length=100, required=False)

    class Meta:
        model = Party
        fields = ["full_name", "phones", "birth_date", "address", "passport", "pinfl"]
        widgets = {"passport": forms.TextInput, "pinfl": forms.TextInput}


class AssignForm(TenantForm):
    user = forms.ModelChoiceField(label="Mutaxassis", queryset=User.objects.none())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = User.in_tenant().filter(is_active=True, roles__contains=[Role.SPECIALIST])
