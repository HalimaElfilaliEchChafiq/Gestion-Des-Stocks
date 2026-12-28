"""Root URL configuration."""

from django.conf import settings
from django.urls import include, path

from inventory.api.routes import api

urlpatterns = [
    path("api/v1/", api.urls),
    path("", include("inventory.urls")),
]

handler403 = "inventory.web.errors.forbidden"
handler404 = "inventory.web.errors.not_found"
handler500 = "inventory.web.errors.server_error"

if "debug_toolbar" in settings.INSTALLED_APPS:
    urlpatterns += [path("__debug__/", include("debug_toolbar.urls"))]
