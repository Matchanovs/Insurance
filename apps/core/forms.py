from django import forms

from apps.tenants.managers import TenantManager

DATE_FORMATS = ["%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"]


def date_input(**attrs):
    """Always DD.MM.YYYY. The browser's own date field follows the browser's language, so on an English computer
    1 March would be shown as 03/01/2026."""
    return forms.DateInput(format="%d.%m.%Y", attrs={
        **attrs, "placeholder": "kk.oo.yyyy", "inputmode": "numeric", "maxlength": 10, "autocomplete": "off",
        "data-date": ""})


class StyledMixin:
    """Bootstrap classes, one date format, and choices limited to the current tenant."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.ModelChoiceField):
                self._scope(field)
            w = field.widget
            if isinstance(field, forms.DateField) and not isinstance(w, forms.HiddenInput):
                field.input_formats = DATE_FORMATS
                field.widget = w = date_input(**w.attrs)
                w.is_required = field.required
            if isinstance(w, (forms.CheckboxSelectMultiple, forms.RadioSelect)):
                continue
            if isinstance(w, forms.CheckboxInput):
                css = "form-check-input"
            elif isinstance(w, forms.Select):
                css = "form-select"
            elif isinstance(w, forms.HiddenInput):
                continue
            else:
                css = "form-control"
            w.attrs["class"] = f"{w.attrs.get('class', '')} {css}".strip()

    def full_clean(self):
        # not in __init__: subclasses still add fields there
        super().full_clean()
        for name in self._errors or ():
            if name in self.fields:
                attrs = self.fields[name].widget.attrs
                attrs["class"] = f"{attrs.get('class', '')} is-invalid".strip()

    @staticmethod
    def _scope(field):
        model = field.queryset.model
        if hasattr(model, "in_tenant"):  # User
            field.queryset = model.in_tenant()
        elif isinstance(model._default_manager, TenantManager):
            field.queryset = model.objects.all()


class TenantForm(StyledMixin, forms.Form):
    pass


class TenantModelForm(StyledMixin, forms.ModelForm):
    pass


class MoneyField(forms.DecimalField):
    """Accepts 1 234 567,89 as well as 1234567.89."""

    def __init__(self, **kwargs):
        kwargs.setdefault("max_digits", 18)
        kwargs.setdefault("decimal_places", 2)
        kwargs.setdefault("min_value", 0)
        kwargs.setdefault("widget", forms.TextInput(attrs={"inputmode": "decimal"}))
        super().__init__(**kwargs)

    def to_python(self, value):
        from .parsing import ParseError, parse_decimal

        if value in self.empty_values:
            return None
        try:
            return parse_decimal(value)
        except ParseError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def prepare_value(self, value):
        from decimal import Decimal

        from .parsing import format_money

        return format_money(value) if isinstance(value, Decimal) else value
