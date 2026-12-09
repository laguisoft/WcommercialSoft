"""Pages d'erreur lisibles au lieu de « Server Error (500) », « 403 Forbidden »
ou d'un renvoi inexpliqué vers la page de connexion.

- AccesRefuseMiddleware : un utilisateur connecté que les décorateurs de droits
  (login_required, user_passes_test, permission_required) renvoient vers la
  connexion reçoit à la place un message « Accès refusé ». Pareil pour une
  méthode non permise (405). Les appels d'API reçoivent ce message en JSON.
- acces_refuse / page_introuvable / erreur_serveur : handler403, handler404,
  handler500 (pages sans dépendance : elles doivent s'afficher même si le
  reste de l'application est en erreur).
"""
import logging
from urllib.parse import urlparse

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import resolve_url
from django.template import loader

logger = logging.getLogger('CommercialSoft.acces')

MESSAGE_REFUS = ("Vous n'avez pas le droit d'accéder à cette page ou de faire cette opération. "
                 "Si vous en avez besoin, demandez à l'administrateur de votre entreprise.")


def _veut_du_json(request):
    return ('/api/' in request.path
            or 'application/json' in request.headers.get('Accept', '')
            or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or request.content_type == 'application/json')


def _page(request, gabarit, status, **contexte):
    contexte.setdefault('utilisateur', getattr(getattr(request, 'user', None), 'username', '') if request else '')
    try:
        html = loader.get_template(gabarit).render(contexte)
    except Exception:  # dernier recours : ne jamais lever pendant l'affichage d'une erreur
        html = f"<h1>Erreur {status}</h1><p>{contexte.get('message', '')}</p>"
    return HttpResponse(html, status=status)


def acces_refuse(request, exception=None, message=MESSAGE_REFUS):
    logger.info("Accès refusé : %s %s (%s)", request.method, request.path,
                getattr(request.user, 'username', '?'))
    if _veut_du_json(request):
        return JsonResponse({'success': False, 'error': message, 'message': message}, status=403)
    return _page(request, 'CommercialSoft/erreurs/erreur.html', 403,
                 titre="Accès refusé", icone="🔒", message=message)


def page_introuvable(request, exception=None):
    message = "Cette page n'existe pas, ou l'élément demandé a été supprimé."
    if _veut_du_json(request):
        return JsonResponse({'success': False, 'error': message}, status=404)
    return _page(request, 'CommercialSoft/erreurs/erreur.html', 404,
                 titre="Page introuvable", icone="🔎", message=message)


def erreur_serveur(request):
    message = ("Une erreur s'est produite sur le serveur. L'opération n'a peut-être pas été enregistrée : "
               "vérifiez avant de recommencer. Si le problème continue, prévenez le support.")
    if request is not None and _veut_du_json(request):
        return JsonResponse({'success': False, 'error': message}, status=500)
    return _page(request, 'CommercialSoft/erreurs/erreur.html', 500,
                 titre="Erreur du serveur", icone="⚠️", message=message)


class AccesRefuseMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return response  # pas connecté (ou session expirée) : la connexion est la bonne réponse
        if response.status_code in (301, 302) and \
                urlparse(response.get('Location', '')).path == resolve_url(settings.LOGIN_URL):
            return acces_refuse(request)
        if response.status_code == 405:
            return acces_refuse(request, message="Cette opération n'est pas permise de cette façon "
                                                 "(lien ouvert directement au lieu d'utiliser le bouton prévu).")
        return response
