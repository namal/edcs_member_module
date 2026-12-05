from django import template

from members.navigation import page_breadcrumbs

register = template.Library()


@register.inclusion_tag("components/breadcrumbs.html", takes_context=True)
def workspace_breadcrumbs(context):
    return {
        "breadcrumbs": page_breadcrumbs(
            context.get("request"),
            context.get("section", ""),
            context.get("title", ""),
            context.get("sidebar_groups", []),
        )
    }
