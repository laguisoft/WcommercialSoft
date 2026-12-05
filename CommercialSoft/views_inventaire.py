"""Inventaire par comptage.

1. Un administrateur / gestionnaire crée l'inventaire : le stock et les prix
   de tous les produits sont figés (stock théorique).
2. Chaque poste (plusieurs machines, plusieurs comptes) saisit ce qu'il
   compte, comme une réception : la feuille est gardée sur le poste puis
   synchronisée (/commerce/api/sync/inventaire/).
3. Le rapport compare théorique et réel (somme des comptages ; un produit
   que personne n'a compté vaut 0), en quantité et en montant.
4. La clôture remplace le stock de chaque produit par le réel et verrouille
   l'inventaire.
"""
import json
import logging
from collections import defaultdict
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import transaction
from django.db.models import Count, Min, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_POST

from .models import Categorie, Inventaire, InventaireLigne, InventaireSaisie, InventaireStock, Produit
from .views import LIGNES_PAR_BLOC_PDF, _mm_aa_to_date, est_admin_ou_gestionnaire, generate_pdf_response_vrais

logger = logging.getLogger('CommercialSoft.inventaire')

GROUPES_SAISIE = ['Administrateur', 'Gestionnaire', 'Comptable', 'Utilisateur']

PRIX = {
    'achat': ('prixAchat', "Prix d'achat"),
    'gros': ('prixEnGros', 'Prix en gros'),
    'detail': ('prixDetail', 'Prix détail'),
}


def peut_saisir_inventaire(user):
    """Tous les comptes de la boutique (pas ceux du portail client)."""
    return user.is_superuser or user.groups.filter(name__in=GROUPES_SAISIE).exists()


def api_saisie_autorisee(vue):
    """Comme login_required + peut_saisir_inventaire, mais répond en JSON
    (le poste affiche la raison au lieu d'une page de connexion illisible)."""
    from functools import wraps

    @wraps(vue)
    def enveloppe(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'success': False, 'error': "Session expirée : reconnectez-vous."}, status=401)
        if not peut_saisir_inventaire(request.user):
            return JsonResponse({'success': False, 'error': "Ce compte n'a pas accès à l'inventaire."}, status=403)
        return vue(request, *args, **kwargs)
    return enveloppe


def _figer_stock(inventaire, produits):
    InventaireStock.objects.bulk_create([
        InventaireStock(
            entreprise_id=inventaire.entreprise_id, inventaire=inventaire, produit_id=p.id,
            quantite_theorique=p.quantite, prixAchat=p.prixAchat or 0,
            prixEnGros=p.prixEnGros or 0, prixDetail=p.prixDetail or 0,
        ) for p in produits
    ], batch_size=500)


def quantites_comptees(inventaire):
    """{produit_id: quantité comptée (somme de tous les postes)}."""
    return dict(
        InventaireLigne.objects.filter(saisie__inventaire=inventaire)
        .values('produit').annotate(q=Sum('quantite')).values_list('produit', 'q')
    )


def etat_inventaire(inventaire, prix='achat'):
    champ = PRIX.get(prix, PRIX['achat'])[0]
    comptes = quantites_comptees(inventaire)
    lignes = []
    totaux = {'theorique': Decimal(0), 'reel': Decimal(0), 'ecart': Decimal(0),
              'nb_comptes': 0, 'nb_non_comptes': 0, 'nb_ecarts': 0}
    stocks = (InventaireStock.objects.filter(inventaire=inventaire)
              .select_related('produit').order_by('produit__libelle'))
    for s in stocks:
        compte = s.produit_id in comptes
        if not inventaire.est_ouvert and s.quantite_reelle is not None:
            reel = s.quantite_reelle
        else:
            reel = comptes.get(s.produit_id, 0)
        p = getattr(s, champ) or Decimal(0)
        ligne = {
            'produit': s.produit, 'compte': compte, 'prix': p,
            'theorique': s.quantite_theorique, 'reel': reel, 'ecart': reel - s.quantite_theorique,
            'm_theorique': p * s.quantite_theorique, 'm_reel': p * reel,
        }
        ligne['m_ecart'] = ligne['m_reel'] - ligne['m_theorique']
        lignes.append(ligne)
        totaux['theorique'] += ligne['m_theorique']
        totaux['reel'] += ligne['m_reel']
        totaux['ecart'] += ligne['m_ecart']
        totaux['nb_comptes' if compte else 'nb_non_comptes'] += 1
        if ligne['ecart']:
            totaux['nb_ecarts'] += 1
    return lignes, totaux


# --------------------------------------------------------------------------
# Liste / création / suppression / clôture (administrateur, gestionnaire)
# --------------------------------------------------------------------------
@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def inventaires_liste(request):
    if request.method == 'POST':
        libelle = (request.POST.get('libelle') or '').strip()
        date = parse_date(request.POST.get('date') or '') or timezone.localdate()
        if not libelle:
            messages.error(request, "Donnez un nom à l'inventaire.")
        elif Inventaire.objects.filter(statut=Inventaire.OUVERT).exists():
            messages.error(request, "Un inventaire est déjà ouvert : clôturez-le ou supprimez-le avant d'en créer un autre.")
        else:
            with transaction.atomic():
                inventaire = Inventaire.objects.create(libelle=libelle, date=date, cree_par=request.user)
                _figer_stock(inventaire, Produit.objects.only('id', 'quantite', 'prixAchat', 'prixEnGros', 'prixDetail'))
            messages.success(request, f"Inventaire « {libelle} » créé : le stock théorique de "
                                      f"{inventaire.stocks.count()} produit(s) est figé. Les postes peuvent commencer la saisie.")
        return redirect('inventairesListe')

    inventaires = Inventaire.objects.select_related('cree_par', 'cloture_par').annotate(
        nb_saisies=Count('saisies', distinct=True))
    return render(request, 'CommercialSoft/inventaires_liste.html', {
        'inventaires': inventaires, 'aujourdhui': timezone.localdate(),
    })


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_POST
def inventaire_supprimer(request, pk):
    inventaire = get_object_or_404(Inventaire, pk=pk)
    if not inventaire.est_ouvert:
        messages.error(request, "Un inventaire clôturé ne peut pas être supprimé : le stock a déjà été corrigé.")
    else:
        inventaire.delete()
        messages.success(request, f"Inventaire « {inventaire.libelle} » supprimé (le stock n'a pas été modifié).")
    return redirect('inventairesListe')


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_POST
def inventaire_cloturer(request, pk):
    # Que faire des produits que personne n'a comptés : choix obligatoire
    choix = request.POST.get('non_comptes')
    valeur = None
    if choix not in (Inventaire.NON_COMPTES_ZERO, Inventaire.NON_COMPTES_THEORIQUE, Inventaire.NON_COMPTES_VALEUR):
        messages.error(request, "Choisissez ce qu'il faut faire des produits non comptés avant de clôturer.")
        return redirect('inventaireRapport', pk=pk)
    if choix == Inventaire.NON_COMPTES_VALEUR:
        try:
            valeur = int(request.POST.get('valeur_non_comptes', ''))
        except ValueError:
            valeur = -1
        if valeur < 0:
            messages.error(request, "Indiquez le stock (0 ou plus) à donner aux produits non comptés.")
            return redirect('inventaireRapport', pk=pk)
    with transaction.atomic():
        inventaire = get_object_or_404(Inventaire.objects.select_for_update(), pk=pk)
        if not inventaire.est_ouvert:
            messages.warning(request, "Cet inventaire est déjà clôturé.")
            return redirect('inventaireRapport', pk=pk)
        comptes = quantites_comptees(inventaire)
        # Date de péremption saisie (facultative) : la plus proche si plusieurs postes en ont donné une
        peremptions = dict(
            InventaireLigne.objects.filter(saisie__inventaire=inventaire, peremption__isnull=False)
            .values('produit').annotate(d=Min('peremption')).values_list('produit', 'd')
        )
        stocks = list(InventaireStock.objects.filter(inventaire=inventaire))
        produits = Produit.objects.select_for_update().in_bulk([s.produit_id for s in stocks])
        modifies = []
        for s in stocks:
            if s.produit_id in comptes:
                s.quantite_reelle = comptes[s.produit_id]
            elif choix == Inventaire.NON_COMPTES_THEORIQUE:
                s.quantite_reelle = s.quantite_theorique
            elif choix == Inventaire.NON_COMPTES_VALEUR:
                s.quantite_reelle = valeur
            else:
                s.quantite_reelle = 0
            produit = produits.get(s.produit_id)
            if produit is not None:
                produit.quantite = s.quantite_reelle
                per = peremptions.get(s.produit_id)
                # Même règle que la réception : le jour exact est gardé si le mois/année n'a pas changé
                if per and produit.perissable and (
                    produit.datePeremption is None
                    or (produit.datePeremption.year, produit.datePeremption.month) != (per.year, per.month)
                ):
                    produit.datePeremption = per
                modifies.append(produit)
        InventaireStock.objects.bulk_update(stocks, ['quantite_reelle'], batch_size=500)
        Produit.objects.bulk_update(modifies, ['quantite', 'datePeremption'], batch_size=500)
        inventaire.statut = Inventaire.CLOTURE
        inventaire.cloture_par = request.user
        inventaire.date_cloture = timezone.now()
        inventaire.non_comptes = choix
        inventaire.valeur_non_comptes = valeur
        inventaire.save(update_fields=['statut', 'cloture_par', 'date_cloture', 'non_comptes', 'valeur_non_comptes'])
    nb_non_comptes = sum(1 for s in stocks if s.produit_id not in comptes)
    suite = {
        Inventaire.NON_COMPTES_ZERO: "mis à 0",
        Inventaire.NON_COMPTES_THEORIQUE: "laissé au stock théorique",
        Inventaire.NON_COMPTES_VALEUR: f"fixé à {valeur}",
    }[choix]
    messages.success(request, f"Inventaire clôturé : stock réel appliqué aux {len(stocks) - nb_non_comptes} produit(s) "
                              f"comptés ; stock des {nb_non_comptes} produit(s) non comptés {suite}.")
    return redirect('inventaireRapport', pk=pk)


# --------------------------------------------------------------------------
# Rapport (théorique / réel / écart)
# --------------------------------------------------------------------------
@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def inventaire_rapport(request, pk):
    inventaire = get_object_or_404(Inventaire, pk=pk)
    prix = request.GET.get('prix') if request.GET.get('prix') in PRIX else 'achat'
    filtre = request.GET.get('filtre') or 'tous'
    lignes, totaux = etat_inventaire(inventaire, prix)
    if filtre == 'ecarts':
        lignes = [l for l in lignes if l['ecart']]
    elif filtre == 'non_comptes':
        lignes = [l for l in lignes if not l['compte']]
    elif filtre == 'comptes':
        lignes = [l for l in lignes if l['compte']]
    saisies = (InventaireSaisie.objects.filter(inventaire=inventaire).select_related('user')
               .annotate(nb_lignes=Count('lignes'), nb_articles=Sum('lignes__quantite')))
    return render(request, 'CommercialSoft/inventaire_rapport.html', {
        'inventaire': inventaire, 'lignes': lignes, 'totaux': totaux, 'saisies': saisies,
        'prix': prix, 'prix_choix': [(k, v[1]) for k, v in PRIX.items()], 'libelle_prix': PRIX[prix][1],
        'filtre': filtre, 'categories': Categorie.objects.order_by('nom'),
    })


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def inventaire_saisie_detail(request, pk):
    saisie = get_object_or_404(InventaireSaisie.objects.select_related('inventaire', 'user'), pk=pk)
    lignes = saisie.lignes.select_related('produit').order_by('produit__libelle')
    return render(request, 'CommercialSoft/inventaire_saisie_detail.html', {'saisie': saisie, 'lignes': lignes})


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_POST
def inventaire_saisie_supprimer(request, pk):
    saisie = get_object_or_404(InventaireSaisie.objects.select_related('inventaire'), pk=pk)
    if not saisie.inventaire.est_ouvert:
        messages.error(request, "L'inventaire est clôturé : ses saisies ne peuvent plus être modifiées.")
    else:
        saisie.delete()
        messages.success(request, "Saisie supprimée.")
    return redirect('inventaireRapport', pk=saisie.inventaire_id)


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_POST
def inventaire_ligne_supprimer(request, pk):
    ligne = get_object_or_404(InventaireLigne.objects.select_related('saisie__inventaire'), pk=pk)
    saisie = ligne.saisie
    if not saisie.inventaire.est_ouvert:
        messages.error(request, "L'inventaire est clôturé : ses saisies ne peuvent plus être modifiées.")
    else:
        ligne.delete()
        messages.success(request, "Ligne supprimée.")
    return redirect('inventaireSaisieDetail', pk=saisie.pk)


# --------------------------------------------------------------------------
# Saisie (tous les comptes de la boutique, hors ligne possible)
# --------------------------------------------------------------------------
@login_required
@user_passes_test(peut_saisir_inventaire)
def inventaire_saisie(request):
    return render(request, 'CommercialSoft/inventaire_saisie.html', {'aujourdhui': timezone.localdate()})


@api_saisie_autorisee
@require_GET
def api_inventaire(request):
    produits = list(Produit.objects.order_by('libelle').values('id', 'libelle', 'codebare', 'perissable'))
    inventaires = [
        {'id': i.id, 'libelle': i.libelle, 'date': i.date.isoformat()}
        for i in Inventaire.objects.filter(statut=Inventaire.OUVERT)
    ]
    return JsonResponse({'produits': produits, 'inventaires': inventaires})


def _refus(message, status=409):
    # definitif : le poste retire la feuille de sa file (la renvoyer ne changerait rien)
    return JsonResponse({'success': False, 'definitif': True, 'error': message}, status=status)


@api_saisie_autorisee
@require_POST
def api_sync_inventaire(request):
    try:
        return _sync_inventaire(request)
    except Exception as e:  # le poste garde la feuille et affiche la raison
        logger.exception("Synchronisation d'inventaire refusée (%s)", request.user.username)
        return JsonResponse({'success': False, 'error': f"Erreur du serveur : {e}"}, status=500)


def _sync_inventaire(request):
    try:
        payload = json.loads(request.body.decode('utf-8'))
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return _refus("Données illisibles.", 400)
    id_local = (str(payload.get('id_local') or '')[:64]) or None
    lignes = payload.get('lignes') or []
    if not lignes:
        return _refus("Feuille vide.", 400)
    if id_local and InventaireSaisie.objects.filter(client_uid=id_local).exists():
        return JsonResponse({'success': True, 'message': 'Feuille déjà synchronisée'})

    quantites = defaultdict(int)
    peremptions = {}
    for li in lignes:
        try:
            pid, qte = int(li.get('produit_id')), int(li.get('quantite'))
        except (TypeError, ValueError, AttributeError):
            continue
        if qte >= 0:
            quantites[pid] += qte
            per = _mm_aa_to_date((li.get('peremption') or '').strip())
            if per and (pid not in peremptions or per < peremptions[pid]):
                peremptions[pid] = per

    with transaction.atomic():
        # Verrou : une feuille ne peut pas arriver pendant la clôture
        inventaire = Inventaire.objects.select_for_update().filter(pk=payload.get('inventaire')).first()
        if inventaire is None:
            return _refus("Inventaire introuvable (il a peut-être été supprimé).")
        if not inventaire.est_ouvert:
            return _refus(f"L'inventaire « {inventaire.libelle} » est clôturé : cette feuille n'a pas été prise en compte.")
        if id_local and InventaireSaisie.objects.filter(client_uid=id_local).exists():
            return JsonResponse({'success': True, 'message': 'Feuille déjà synchronisée'})
        produits = Produit.objects.in_bulk(list(quantites))
        if not produits:
            return _refus("Aucun des produits de la feuille n'existe plus.", 400)

        saisie = InventaireSaisie.objects.create(
            inventaire=inventaire, user=request.user, client_uid=id_local,
            date=parse_date(payload.get('date') or '') or timezone.localdate(),
        )
        # Produit créé après l'inventaire : son stock théorique est celui du moment
        deja = set(InventaireStock.objects.filter(inventaire=inventaire, produit_id__in=produits)
                   .values_list('produit_id', flat=True))
        _figer_stock(inventaire, [p for pid, p in produits.items() if pid not in deja])
        InventaireLigne.objects.bulk_create([
            InventaireLigne(entreprise_id=inventaire.entreprise_id, saisie=saisie, produit_id=pid, quantite=q,
                            peremption=peremptions.get(pid) if produits[pid].perissable else None)
            for pid, q in quantites.items() if pid in produits
        ])
    ignores = len(quantites) - len(produits)
    return JsonResponse({'success': True, 'saisie_id': saisie.id, 'ignores': ignores})


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def inventaire_feuille_pdf(request, pk):
    """Feuille de comptage à imprimer : stock théorique figé, colonnes vides
    pour la quantité réelle et la péremption."""
    inventaire = get_object_or_404(Inventaire, pk=pk)
    stocks = InventaireStock.objects.filter(inventaire=inventaire).select_related('produit', 'produit__categorie')
    categorie = None
    if (request.GET.get('categorie') or '').isdigit():
        categorie = Categorie.objects.filter(pk=int(request.GET['categorie'])).first()
        if categorie:
            stocks = stocks.filter(produit__categorie=categorie)
    lignes = [
        {'libelle': s.produit.libelle, 'codebare': s.produit.codebare or '', 'theorique': s.quantite_theorique,
         'categorie': s.produit.categorie.nom if s.produit.categorie else '', 'perissable': s.produit.perissable}
        for s in stocks.order_by('produit__categorie__nom', 'produit__libelle')
    ]
    for i, l in enumerate(lignes, start=1):
        l['numero'] = i
    return generate_pdf_response_vrais('CommercialSoft/pdfFeuilleComptage.html', {
        'inventaire': inventaire, 'categorie': categorie, 'boutique': request.entreprise, 'nb': len(lignes),
        'blocs': [lignes[i:i + LIGNES_PAR_BLOC_PDF] for i in range(0, len(lignes), LIGNES_PAR_BLOC_PDF)],
    })
