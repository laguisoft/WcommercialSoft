"""
URL configuration for WcommercialSoft project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path
from django.urls import path, include
from CommercialSoft import views as commerce_views

urlpatterns = [
    path('', include('accounts.urls')),
    path('admin/', admin.site.urls),
    path('login/', include('accounts.urls')),
    path('accounts/', include('accounts.urls')),
    path('commerce/', include('CommercialSoft.urls')),
    path('tenants/', include('tenants.urls')),
    path('djomy/', include('djomy.urls')),
    #path('', include('pwa.urls')),  # expose manifest.json et serviceworker.js à la racine

    # Pour la gestion hors ligne
    path("serviceworker.js", commerce_views.service_worker, name="serviceworker"),
    path("offline/", commerce_views.offline, name="offline"),



]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Pages d'erreur lisibles (au lieu de « Server Error (500) » / « 403 Forbidden »)
handler403 = 'CommercialSoft.acces.acces_refuse'
handler404 = 'CommercialSoft.acces.page_introuvable'
handler500 = 'CommercialSoft.acces.erreur_serveur'
