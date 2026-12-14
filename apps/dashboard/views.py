from django.shortcuts import redirect

from apps.accounts.decorators import get_dashboard_url_for_user


def home_redirect_view(request):
    return redirect(get_dashboard_url_for_user(request.user))
