from django import forms

from apps.core.forms import TenantForm
from apps.policies.models import Product

from .models import ProtocolTemplate


class TemplateForm(TenantForm):
    product = forms.ModelChoiceField(label="Mahsulot", queryset=Product.objects.none(), empty_label=None)
    claim_type = forms.ChoiceField(label="Da'vo turi",
                                   choices=ProtocolTemplate._meta.get_field("claim_type").choices)
    decision = forms.ChoiceField(label="Qaror", choices=ProtocolTemplate.Decision.choices)
    file = forms.FileField(label="Word shablon (.docx)", widget=forms.FileInput(attrs={"accept": ".docx"}))
    note = forms.CharField(label="Izoh", max_length=200, required=False)

    def clean_file(self):
        if self.cleaned_data["file"].size > 20 * 1024 * 1024:
            raise forms.ValidationError("Fayl 20 MB dan katta.")
        return self.cleaned_data["file"]
