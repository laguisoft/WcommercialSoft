"""Apporteurs de clients (prescripteurs pour une pharmacie...).

L'apporteur est choisi discrètement à la vente (champ « Réf. » de la page de
vente) ; cette page donne la situation : qui envoie le plus de clients, en
nombre de ventes et en montant, sur une période.
"""
from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import IntegrityError
from django.db.models import Count, F, Prefetch, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Apporteur, Commande, CommandeProduit
from .views import est_admin_ou_gestionnaire


def _periode(request):
    """(debut, fin) en texte AAAA-MM-JJ ; par défaut, du 1er du mois à aujourd'hui."""
    aujourdhui = timezone.localdate()
    debut = request.GET.get('date_debut') or aujourdhui.replace(day=1).isoformat()
    fin = request.GET.get('date_fin') or aujourdhui.isoformat()
    for valeur in (debut, fin):
        try:
            datetime.strptime(valeur, '%Y-%m-%d')
        except ValueError:
            return aujourdhui.replace(day=1).isoformat(), aujourdhui.isoformat()
    return debut, fin


def _filtre_ventes(debut, fin, prefixe=''):
    from .views import _borne_fin_journee, _parse_datetime_vente
    return Q(**{f'{prefixe}date__gte': _parse_datetime_vente(debut), f'{prefixe}date__lt': _borne_fin_journee(fin)})


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def apporteurs(request):
    if request.method == 'POST':
        nom = (request.POST.get('nom') or '').strip()
        if not nom:
            messages.error(request, "Indiquez le nom de l'apporteur.")
        else:
            try:
                Apporteur.objects.create(nom=nom[:100], telephone=(request.POST.get('telephone') or '').strip()[:30],
                                         commentaire=(request.POST.get('commentaire') or '').strip()[:200])
                messages.success(request, f"Apporteur « {nom} » ajouté.")
            except IntegrityError:
                messages.error(request, f"Un apporteur s'appelle déjà « {nom} ».")
        return redirect('apporteurs')

    debut, fin = _periode(request)
    filtre = _filtre_ventes(debut, fin, 'ventes__')
    liste = list(Apporteur.objects.annotate(
        nb_ventes=Count('ventes', filter=filtre),
        montant=Sum(F('ventes__montant') - F('ventes__remise'), filter=filtre),
    ).order_by(F('montant').desc(nulls_last=True), 'nom'))
    total = sum(a.montant or 0 for a in liste)
    for a in liste:
        a.part = round((a.montant or 0) * 100 / total, 1) if total else 0
    return render(request, 'CommercialSoft/apporteurs.html', {
        'apporteurs': liste, 'debut': debut, 'fin': fin, 'total': total,
        'total_ventes': sum(a.nb_ventes for a in liste),
    })


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def apporteur_detail(request, pk):
    apporteur = get_object_or_404(Apporteur, pk=pk)
    debut, fin = _periode(request)
    ventes = (Commande.objects.filter(_filtre_ventes(debut, fin), apporteur=apporteur)
              .select_related('client', 'user').annotate(net=F('montant') - F('remise')).order_by('-date')
              .prefetch_related(Prefetch(
                  'commandeproduit_set',
                  queryset=CommandeProduit.objects.select_related('produit')
                  .annotate(sous_total=F('prix') * F('quantite')).order_by('id'),
                  to_attr='lignes')))
    total = ventes.aggregate(t=Sum(F('montant') - F('remise')))['t'] or 0
    return render(request, 'CommercialSoft/apporteur_detail.html', {
        'apporteur': apporteur, 'ventes': ventes, 'debut': debut, 'fin': fin, 'total': total,
    })


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def apporteur_modifier(request, pk):
    apporteur = get_object_or_404(Apporteur, pk=pk)
    if request.method == 'POST':
        nom = (request.POST.get('nom') or '').strip()
        if not nom:
            messages.error(request, "Indiquez le nom de l'apporteur.")
        else:
            apporteur.nom = nom[:100]
            apporteur.telephone = (request.POST.get('telephone') or '').strip()[:30]
            apporteur.commentaire = (request.POST.get('commentaire') or '').strip()[:200]
            apporteur.actif = request.POST.get('actif') == 'on'
            try:
                apporteur.save()
                messages.success(request, "Apporteur modifié.")
                return redirect('apporteurs')
            except IntegrityError:
                messages.error(request, f"Un apporteur s'appelle déjà « {nom} ».")
    return render(request, 'CommercialSoft/apporteur_modifier.html', {'apporteur': apporteur})


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_POST
def apporteur_supprimer(request, pk):
    apporteur = get_object_or_404(Apporteur, pk=pk)
    if apporteur.ventes.exists():
        apporteur.actif = False
        apporteur.save(update_fields=['actif'])
        messages.warning(request, f"« {apporteur.nom} » a des ventes : il est désactivé (il n'apparaît plus à la vente) "
                                  "au lieu d'être supprimé, pour garder sa situation.")
    else:
        apporteur.delete()
        messages.success(request, f"Apporteur « {apporteur.nom} » supprimé.")
    return redirect('apporteurs')
