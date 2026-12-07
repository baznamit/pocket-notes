from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from notes.views import health, home

urlpatterns = [
    path("health/", health, name="health"),
    path("accounts/login/", LoginView.as_view(), name="login"),
    path("accounts/logout/", LogoutView.as_view(), name="logout"),
    path("", home, name="home"),
]
