# student_satisfaction_project/urls.py
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView
from student_satisfaction_project.health import health_check, liveness_check

urlpatterns = [
    path("health/", health_check, name="health"),
    path("live/", liveness_check, name="liveness"),
    path('admin/', admin.site.urls),
    path("favicon.ico", RedirectView.as_view(url="/static/ux/favicon.svg", permanent=False)),
    path("i18n/", include("django.conf.urls.i18n")),
    path("account/", include("accounts.urls")),
    path("api/v1/", include("api.urls")),
    path('', include('predictor.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
