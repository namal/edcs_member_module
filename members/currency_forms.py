"""Accept correctly grouped currency input without relaxing decimal validation."""

import re
from django import forms
from .currency import is_currency_field


class CurrencyInputMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            return
        data = self.data.copy()
        fields = {self.add_prefix(name): field for name, field in self.fields.items()}
        for key in data:
            field = fields.get(key)
            if field is not None and not isinstance(field, forms.DecimalField):
                continue
            value = data[key]
            if (
                is_currency_field(key)
                and isinstance(value, str)
                and re.fullmatch(
                    r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d{0,2})?", value.strip()
                )
            ):
                data[key] = value.strip().replace(",", "")
        self.data = data
