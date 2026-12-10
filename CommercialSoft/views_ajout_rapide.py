"""Ajout rapide d'un élément depuis le bouton « + » d'une liste déroulante.

GET  /commerce/ajout-rapide/<modele>/  -> formulaire (HTML) à afficher dans la fenêtre
POST /commerce/ajout-rapide/<modele>/  -> crée l'élément : {success, id, libelle}
                                          ou {success: false, html} avec les erreurs
"""
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.template.loader import render_to_string
from django.views.decorators.http import require_http_methods

from .forms import (
    CategorieDecaissementForm, CategorieDepenseForm, CategorieForm, FournisseurForm, ProduitForm,
    SelectAjout, clientForm, societeForm,
)
from .views import est_admin_ou_gestionnaire

# modèle : (formulaire, permission, titre, réservé administrateur / gestionnaire)
REGISTRE = {
    'fournisseur': (FournisseurForm, 'CommercialSoft.add_fournisseur', "Nouveau fournisseur", True),
    'categorie': (CategorieForm, 'CommercialSoft.add_categorie', "Nouvelle catégorie de produit", False),
    'produit': (ProduitForm, 'CommercialSoft.add_produit', "Nouveau produit", False),
    'categorie_depense': (CategorieDepenseForm, 'CommercialSoft.add_categorie_depense', "Nouvelle catégorie de dépense", False),
    'categorie_decaissement': (CategorieDecaissementForm, 'CommercialSoft.add_categorie_decaissement',
                               "Nouvelle catégorie de décaissement", False),
    'client': (clientForm, 'CommercialSoft.add_client', "Nouveau client", True),
    'societe': (societeForm, 'CommercialSoft.add_societe', "Nouvelle société", True),
}


def _preparer(form):
    """Dans la fenêtre : pas de « + » imbriqué, et pas d'identifiants fixes qui
    entreraient en conflit avec ceux de la page (les champs prennent le préfixe)."""
    for champ in form.fields.values():
        champ.widget.attrs.pop('id', None)
        if isinstance(champ.widget, SelectAjout):
            champ.widget.sans_bouton = True
    return form


def _html(request, form):
    return render_to_string('CommercialSoft/partials/ajout_rapide_formulaire.html',
                            {'form': form, 'csrf': get_token(request)})


@login_required
@require_http_methods(["GET", "POST"])
def ajout_rapide(request, modele):
    if modele not in REGISTRE:
        return JsonResponse({'success': False, 'error': "Ajout impossible pour cette liste."}, status=404)
    Formulaire, permission, titre, reserve = REGISTRE[modele]
    if not request.user.has_perm(permission) or (reserve and not (
            request.user.is_superuser or est_admin_ou_gestionnaire(request.user))):
        return JsonResponse({'success': False, 'error': "Vous n'avez pas le droit d'ajouter cet élément."}, status=403)

    if request.method == 'GET':
        return JsonResponse({'success': True, 'titre': titre,
                             'html': _html(request, _preparer(Formulaire(prefix='ajout')))})

    form = _preparer(Formulaire(request.POST, prefix='ajout'))
    if form.is_valid():
        form.instance.entreprise = request.entreprise
        try:
            with transaction.atomic():
                objet = form.save()
        except IntegrityError:
            form.add_error(None, "Cet élément existe déjà (même nom).")
        else:
            return JsonResponse({'success': True, 'id': objet.pk, 'libelle': str(objet)})
    return JsonResponse({'success': False, 'html': _html(request, form)})
