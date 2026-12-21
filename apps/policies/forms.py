from django import forms

from apps.core.forms import TenantForm, TenantModelForm

from .importer import FIELDS
from .models import DEFAULT_CLAUSES, Bank, Product

CLAUSE_LABELS = {
    "event_clause": "O'lim hodisasi bandi",
    "disability_event_clause": "Nogironlik hodisasi bandi",
    "exclusion_clause": "Istisnolar bandi",
    "payout_clause": "To'lov hisoblash bandi (qoidalar)",
    "offer_payout_clause": "To'lov hisoblash bandi (oferta)",
}


class ProductForm(TenantModelForm):
    class Meta:
        model = Product
        fields = ["name", "code", "name_cyrillic", "rules_title", "rules_approved_date", "offer_approved_date",
                  "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance._state.adding:  # the code connects the product to its checklists and templates
            self.fields["code"].disabled = True
        for key, label in CLAUSE_LABELS.items():
            self.fields[f"clause_{key}"] = forms.CharField(
                label=label, max_length=100, initial=self.instance.clauses.get(key, DEFAULT_CLAUSES[key]),
                widget=forms.TextInput(attrs={"class": "form-control"}))

    def save(self, commit=True):
        self.instance.clauses = {k: self.cleaned_data[f"clause_{k}"] for k in CLAUSE_LABELS}
        return super().save(commit)


class BankForm(TenantModelForm):
    class Meta:
        model = Bank
        fields = ["name", "notice_emails", "contacts"]
        widgets = {"notice_emails": forms.Textarea(attrs={"rows": 3}), "contacts": forms.Textarea(attrs={"rows": 3})}


class UploadForm(TenantForm):
    product = forms.ModelChoiceField(label="Mahsulot", queryset=Product.objects.none(), empty_label=None)
    file = forms.FileField(label="Fayl (.xlsx yoki .csv)", widget=forms.FileInput(attrs={"accept": ".xlsx,.csv"}))

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not f.name.lower().endswith((".xlsx", ".xlsm", ".csv")):
            raise forms.ValidationError("Faqat .xlsx yoki .csv fayl yuklang.")
        return f


class MappingForm(TenantForm):
    def __init__(self, *args, header, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "— yo'q —")] + [(h, h) for h in header]
        for name, (label, required, _, _) in FIELDS.items():
            self.fields[name] = forms.ChoiceField(label=label, choices=choices, required=required,
                                                  widget=forms.Select(attrs={"class": "form-select"}))

    def clean(self):
        data = super().clean()
        used = [v for v in data.values() if v]
        double = {v for v in used if used.count(v) > 1}
        if double:
            raise forms.ValidationError(f"Bitta ustun ikki marta tanlangan: {', '.join(sorted(double))}")
        return data
