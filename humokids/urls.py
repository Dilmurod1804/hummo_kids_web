from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    # Mobile REST API & OpenAPI / Swagger hujjatlari
    path('api/v1/', include('api.urls')),
    path('api/schema/', SpectacularAPIView.as_view(), name='api_schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='api_schema'), name='api_docs'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='api_schema'), name='api_redoc'),
    # Mobil Ilova Web Boshqaruv Portali
    path('mobile-app/', include('api.web_urls')),
    # Mavjud web sayt (o'zgarishsiz)
    path('', include('kindergarten.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
