from django import forms

from apps.core.forms import TenantForm, TenantModelForm
from apps.tenants.models import Tenant

from .schema import SETTINGS


class CompanyForm(TenantModelForm):
    class Meta:
        model = Tenant
        fields = ["name", "legal_name_cyrillic", "address_cyrillic", "city_cyrillic"]


class SettingsForm(TenantForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for s in SETTINGS:
            common = {"label": s.label, "help_text": s.help}
            if s.kind is bool:
                f = forms.BooleanField(required=False, **common)
                f.widget.attrs["class"] = "form-check-input"
            elif s.kind is int:
                f = forms.IntegerField(min_value=s.minimum, max_value=s.maximum, **common)
                f.widget.attrs["class"] = "form-control"
            else:
                f = forms.CharField(max_length=60, **common)
                f.widget.attrs["class"] = "form-control"
            self.fields[s.key] = f
