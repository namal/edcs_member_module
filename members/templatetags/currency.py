from django import template

from members.currency import format_currency, is_currency_field

register = template.Library()
register.filter("currency", format_currency)


@register.filter
def currency_field(value, name):
    if is_currency_field(name):
        return format_currency(value) or value
    return value
