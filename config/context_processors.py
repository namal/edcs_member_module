from .session_policy import state


def session_policy(request):
    if not request.user.is_authenticated:
        return {}
    return {"session_policy": state(request)}
