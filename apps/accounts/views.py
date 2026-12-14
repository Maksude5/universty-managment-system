from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from apps.accounts.decorators import get_dashboard_url_for_user


def login_view(request):
    if request.user.is_authenticated:
        return redirect(get_dashboard_url_for_user(request.user))

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            next_url = request.POST.get('next') or request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}
            ):
                return redirect(next_url)
            return redirect(get_dashboard_url_for_user(user))
        messages.error(request, 'Kullanıcı adı veya şifre hatalı.')

    return render(
        request,
        'accounts/login.html',
        {'next': request.GET.get('next', '')},
    )


def logout_view(request):
    logout(request)
    return redirect('/login/')
