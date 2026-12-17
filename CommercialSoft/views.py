import logging
import traceback
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required, permission_required, user_passes_test
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.models import Group
from .forms import *
from .models import Fournisseur, Livraison, Produit, Categorie, LivraisonProduit, Commande, CommandeProduit, Categorie_Depense, Depense, VersementClient, PretClient, AnnulationDetteClient, Client, ClientSpecial, Societe, VersementFournisseur, DetteFournisseur, VersementGerant, Decaissement, Categorie_Decaissement, Retour, CommandeClient, CommandeClientProduit
from .decorators import client_required, superadmin_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.utils import timezone
from django.utils.timezone import now, localdate
from django.db import IntegrityError
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.db import transaction
from django.contrib.humanize.templatetags.humanize import intcomma
from django.db.models import Sum, F, ExpressionWrapper, IntegerField, DecimalField, BigIntegerField, OuterRef, Subquery, Count, Q
from django.db.models.functions import Coalesce
from django.contrib.auth import get_user_model
import json
User = get_user_model()

# Create your views here.

# Filet de sécurité anti-dénis-de-service pour les endpoints de recherche AJAX :
# ces vues renvoient un tableau HTML construit côté client (pas de pagination
# interactive), donc on plafonne le nombre de lignes sérialisées pour éviter
# qu'une entreprise avec un historique très volumineux (ou une recherche sans
# filtre de date) ne fasse exploser le temps de réponse / la taille de la page.
logger_ventes = logging.getLogger('CommercialSoft.ventes')
MAX_RESULTATS_RECHERCHE = 2000


def utilisateur_de_entreprise(request, user_id):
    """Résout un utilisateur par id, restreint aux comptes accessibles pour
    l'entreprise courante (principale + entreprises additionnelles).

    CustomUser n'est pas un TenantScopedModel (le login est partagé par tout
    le Saas) : un `User.objects.get(id=...)` non filtré exposerait/laisserait
    filtrer par un utilisateur de n'importe quelle autre entreprise cliente.
    Retourne None si l'id est absent, invalide, ou n'appartient pas à
    l'entreprise courante — à l'appelant de traiter ce cas comme "introuvable".

    Exclut aussi les comptes portail client (client_profile non nul) : ce ne
    sont pas des agents de l'entreprise, juste des comptes crees pour qu'un
    client passe commande a distance, ils n'ont rien a faire dans les
    resolutions "utilisateur/agent" des ventes, depenses, etc.
    """
    if not user_id:
        return None
    entreprise = getattr(request, 'entreprise', None)
    if entreprise is None:
        return None
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return None
    return User.objects.filter(
        Q(entreprise=entreprise) | Q(entreprises_additionnelles=entreprise),
        pk=user_id,
        client_profile__isnull=True,
    ).first()


def utilisateurs_de_entreprise(request):
    """Liste des utilisateurs accessibles pour l'entreprise courante (pour
    peupler les listes déroulantes "Utilisateur" des pages de recherche).
    Vide si aucune entreprise n'est résolue pour cette requête.

    Exclut les comptes portail client (client_profile non nul) : voir
    utilisateur_de_entreprise ci-dessus."""
    entreprise = getattr(request, 'entreprise', None)
    if entreprise is None:
        return User.objects.none()
    return User.objects.filter(
        Q(entreprise=entreprise) | Q(entreprises_additionnelles=entreprise),
        client_profile__isnull=True,
    ).distinct()

#------------------------ Gestion des droits d'acces avec les decorateur -----------------
def est_administrateur(user):
    return user.groups.filter(name='Administrateur').exists()

def est_gestionnaire(user):
    return user.groups.filter(name='Gestionnaire').exists()

def est_utilisateur(user):
    return user.groups.filter(name='Utilisateur').exists()

def est_comptable(user):
    return user.groups.filter(name='Comptable').exists()

# Groupe attribue automatiquement aux comptes du portail client
GROUPE_CLIENT_BOUTIQUE = "Client Boutique"

def est_admin_ou_gestionnaire(user):
    return (
        user.groups.filter(name="Administrateur").exists()
        or user.groups.filter(name="Gestionnaire").exists()
    )



#separateur de milieu
def separateur(valeur):
    return f"{valeur:,}".replace(",", " ")


#------------------------ Pagination -----------------
CHOIX_PAR_PAGE = (30, 50, 100)
PAR_PAGE_DEFAUT = 30


def _choix_par_page_valide(choix):
    return choix == 'tous' or (str(choix).isdigit() and int(choix) in CHOIX_PAR_PAGE)


def paginer(request, queryset):
    """Pagine une liste selon le choix de l'utilisateur : 30, 50, 100 lignes
    ou « tous ». Le choix (paramètre par_page) est retenu dans la session pour
    les autres pages. La page renvoyée porte aussi par_page et querystring
    (paramètres de l'URL sans page ni par_page) pour partials/pagination.html."""
    choix = request.GET.get('par_page')
    if choix and _choix_par_page_valide(choix):
        request.session['par_page'] = choix
    else:
        choix = request.session.get('par_page')
        if not (choix and _choix_par_page_valide(choix)):
            choix = str(PAR_PAGE_DEFAUT)

    if choix == 'tous':
        taille = max(queryset.count() if hasattr(queryset, 'count') else len(queryset), 1)
    else:
        taille = int(choix)

    page = Paginator(queryset, taille).get_page(request.GET.get('page'))
    page.par_page = str(choix)
    page.choix_par_page = [str(c) for c in CHOIX_PAR_PAGE]
    page.pages_affichees = list(page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1))
    params = request.GET.copy()
    params.pop('page', None)
    params.pop('par_page', None)
    page.querystring = params.urlencode()
    page.params = [(cle, valeur) for cle, valeurs in params.lists() for valeur in valeurs]
    return page


#------------------------ Gestion des droits d'acces avec les decorateur -----------------
def permission_denied_view(request, exception):
    return render(request, "CommercialSoft/403.html", status=403)




# Create your views here.

def login_view(request):
    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            username = form.cleaned_data['username']
            password = form.cleaned_data['password']
            user = authenticate(request, username=username, password=password)
            if user is not None:
                login(request, user)

                
                request.session['user_connect'] = request.user
                messages.success(request, 'Connexion réussie.')
                return redirect('commerce_dashboard')  # Remplacez 'home' par le nom de votre page d'accueil
            else:
                messages.error(request, 'utilisateur ou mot de passe incorrect')
        else:
            messages.error(request, 'Veuillez remplir le formulaire correctement.')
    else:
        form = LoginForm()
    return render(request, 'CommercialSoft/login.html', {'form': form})





def nombre_clients_avec_solde():
    """Nombre de clients qui doivent encore de l'argent : solde
    (prêts − paiements − annulations) strictement positif. Même calcul que
    la situation des clients, en une seule requête."""
    def total(modele):
        return Coalesce(Subquery(
            modele.objects.filter(client=OuterRef('pk'))
            .order_by().values('client').annotate(total=Sum('montant')).values('total'),
            output_field=BigIntegerField(),
        ), 0)
    return Client.objects.annotate(
        solde_calc=total(PretClient) - total(VersementClient) - total(AnnulationDetteClient),
    ).filter(solde_calc__gt=0).count()


@login_required
def dashboard(request):
    info_boutique = request.entreprise
    aujourdhui, limite = bornes_peremption(info_boutique)
    produits_stats = Produit.objects.aggregate(
        total=Count('id'),
        perimes=Count('id', filter=Q(perissable=True, datePeremption__lt=aujourdhui)),
        proches=Count('id', filter=Q(perissable=True, datePeremption__gte=aujourdhui, datePeremption__lte=limite)),
        rupture=Count('id', filter=Q(quantite__lte=F('seuil'))),
    )
    total_produits = produits_stats['total']
    produits_perimes = produits_stats['perimes']
    produits_proches = produits_stats['proches']
    produits_rupture = produits_stats['rupture']
    total_dettes = nombre_clients_avec_solde()

    context = {
        'nom_agent': request.user.username,
        'numero_user': request.user.id,
        'boutique': info_boutique,
        'total_produits': total_produits,
        'produits_perimes': produits_perimes,
        'produits_proches': produits_proches,
        'produits_rupture': produits_rupture,
        'total_dettes': total_dettes,
    }

    return render(request, 'CommercialSoft/dashboard.html', context)









# examen Views
@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.add_fournisseur')
@permission_required('CommercialSoft.view_fournisseur')
def fournisseur_list_create(request):
    if request.method == "POST":
        form = FournisseurForm(request.POST)
        if form.is_valid():
            four = form.save(commit=False)
            four.date = timezone.now().date()
            four.entreprise = request.entreprise
            four.save()  # Sauvegarder après modification
            messages.success(request, "Fournisseur créée avec succès !")
            return redirect('commerce_fournisseur')
        else:
            messages.error(request, "Erreur lors de la création du fournisseur.")
    else:
        form = FournisseurForm()
    
    fournisseur = Fournisseur.objects.all().order_by('nom')
    paginated = paginer(request, fournisseur)
    
    return render(request, 'CommercialSoft/fournisseur.html', {'form': form,'listes': paginated})



@login_required
@permission_required('CommercialSoft.change_fournisseur')
def fournisseur_edit(request, pk):
    fournisseur = get_object_or_404(Fournisseur, pk=pk)
    if request.method == "POST":
        form = FournisseurForm(request.POST, instance=fournisseur)
        if form.is_valid():
            form.save()
            messages.success(request, "Fournisseur mise à jour avec succès!")
            return redirect('commerce_fournisseur')
        else:
            messages.error(request, "Erreur lors de la mise à jour du fournisseur.")
    else:
        form = FournisseurForm(instance=fournisseur)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


 # Example for Patient Views
@user_passes_test(est_admin_ou_gestionnaire)
@login_required
@permission_required('CommercialSoft.delete_fournisseur')
def fournisseur_delete(request, pk):
    fournisseur = get_object_or_404(Fournisseur, pk=pk)
    try:
        fournisseur.delete()
        messages.success(request, "Fournisseur supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce fournisseur est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_fournisseur')





 # Example for Patient Views
@login_required
@user_passes_test(est_administrateur)
@permission_required('CommercialSoft.view_fournisseur')
@permission_required('CommercialSoft.view_dettefournisseur')
@permission_required('CommercialSoft.view_versementfournisseur')
def situation_fournisseur(request):
    fournisseur=FournisseurForm()
    liste=Fournisseur.objects.all()
    return render(request, 'CommercialSoft/situationFournisseur.html',{'form':fournisseur,'listes':liste})






@login_required
@permission_required('CommercialSoft.view_fournisseur')
@permission_required('CommercialSoft.view_dettefournisseur')
@permission_required('CommercialSoft.view_versementfournisseur')
def recherche_fournisseur(request):
    if request.method == "POST":
        numero = request.POST.get('idFournisseur', '0').strip()  # Récupérer le numéro envoyé
        numero=int(numero)
        fournisseurs = Fournisseur.objects.filter(id=numero) if numero else Fournisseur.objects.all().order_by('nom')

        # Un seul aller-retour en base pour tous les fournisseurs (sous-requêtes
        # corrélées au lieu d'un .aggregate() par ligne dans la boucle Python).
        pret_sq = (DetteFournisseur.objects.filter(fournisseur=OuterRef('pk'))
                   .order_by().values('fournisseur').annotate(total=Sum('montant')).values('total'))
        versement_sq = (VersementFournisseur.objects.filter(fournisseur=OuterRef('pk'))
                        .order_by().values('fournisseur').annotate(total=Sum('montant')).values('total'))

        fournisseurs = fournisseurs.annotate(
            total_pret_calc=Coalesce(Subquery(pret_sq, output_field=BigIntegerField()), 0),
            total_versement_calc=Coalesce(Subquery(versement_sq, output_field=BigIntegerField()), 0),
        )

        if not numero:
            fournisseurs = fournisseurs[:MAX_RESULTATS_RECHERCHE]

        # Construire une réponse JSON
        fournisseurs_data = [
            {
                "id": fournisseur.id,
                "nom": fournisseur.nom,
                "telephone": fournisseur.telephone,
                "adresse": fournisseur.adresse,
                "total_pret": fournisseur.total_pret_calc,
                "total_versement": fournisseur.total_versement_calc,
                "balance": fournisseur.total_pret_calc - fournisseur.total_versement_calc,
            }
            for fournisseur in fournisseurs
        ]

        return JsonResponse({"fournisseurs": fournisseurs_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)







# Views
@login_required
@permission_required('CommercialSoft.add_categorie')
def categorie_list_create(request):
    if request.method == "POST":
        form = CategorieForm(request.POST)
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "Categorie créée avec succès !")
            return redirect('commerce_categorie')
        else:
            messages.error(request, "Erreur lors de la création de la categorie.")
    else:
        form = CategorieForm()
    
    categorie = Categorie.objects.all().order_by('nom')
    paginated = paginer(request, categorie)
    
    return render(request, 'CommercialSoft/categorie.html', {'form': form,'listes': paginated})



@login_required
@permission_required('CommercialSoft.change_categorie')
def categorie_edit(request, pk):
    categorie = get_object_or_404(Categorie, pk=pk)
    if request.method == "POST":
        form = CategorieForm(request.POST, instance=categorie)
        if form.is_valid():
            form.save()
            messages.success(request, "Categorie mise à jour avec succès!")
            return redirect('commerce_categorie')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la categorie.")
    else:
        form = CategorieForm(instance=categorie)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


 # Example for Patient Views
@login_required
@permission_required('CommercialSoft.delete_categorie')
def categorie_delete(request, pk):
    categorie = get_object_or_404(Categorie, pk=pk)
    try:
        categorie.delete()
        messages.success(request, "Categorie supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette categorie est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_categorie')


# examen Views
@login_required
@permission_required('CommercialSoft.add_produit')
@permission_required('CommercialSoft.view_produit')
def produit_list_create(request):
    if request.method == "POST":
        form = ProduitForm(request.POST)
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "Produit créée avec succès !")
            return redirect('commerce_produit')
        else:
            messages.error(request, "Erreur lors de la création de la produit.")
    else:
        form = ProduitForm()
    
    produit = Produit.objects.all().order_by('id')
    paginated = paginer(request, produit)
    
    return render(request, 'CommercialSoft/produit.html', {'form': form,'listes': paginated})




 # Example for Patient Views
@login_required
@permission_required('CommercialSoft.view_produit')
def produit_list(request):
    categorie=Categorie.objects.all()
    produit=Produit.objects.all()
    return render(request, 'CommercialSoft/listeProduits.html', {'categories':categorie,'produits':produit})




@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def inventaire(request):
    categorie=Categorie.objects.all()
    produit=Produit.objects.all()
    return render(request, 'CommercialSoft/inventaire.html',{'listesCat':categorie,'listes':produit})





@login_required
def valider_quantite(request):
    if request.method == "POST":
        produits_json = request.POST.get("produits", "[]")
        produits_data = json.loads(produits_json)

        for item in produits_data:
            try:
                produit = Produit.objects.get(id=item['id'])
                produit.quantite = item['quantite_reelle']
                produit.save()
            except Produit.DoesNotExist:
                continue

        return JsonResponse({"success": True})

    return JsonResponse({"success": False})




DELAI_ALERTE_PEREMPTION_DEFAUT = 3  # mois


def _ajouter_mois(jour, mois):
    """jour + N mois, en ramenant au dernier jour du mois si besoin (31/01 + 1 mois = 28 ou 29/02)."""
    import calendar
    total = jour.month - 1 + mois
    annee, mois_cible = jour.year + total // 12, total % 12 + 1
    return jour.replace(year=annee, month=mois_cible,
                        day=min(jour.day, calendar.monthrange(annee, mois_cible)[1]))


def bornes_peremption(entreprise):
    """(aujourd'hui, limite) : un produit est périmé si sa date de péremption
    est avant aujourd'hui, et en voie de péremption si elle est entre
    aujourd'hui et la limite (délai d'alerte réglé par l'administrateur)."""
    delai = getattr(entreprise, 'delai_alerte_peremption_mois', None) or DELAI_ALERTE_PEREMPTION_DEFAUT
    aujourdhui = localdate()
    return aujourdhui, _ajouter_mois(aujourdhui, delai)


def produits_selon_peremption(entreprise, etat):
    """Produits « perime » (déjà périmés) ou « proche » (en voie de péremption).
    Les produits non périssables n'y figurent jamais."""
    aujourdhui, limite = bornes_peremption(entreprise)
    produits = Produit.objects.filter(perissable=True)
    if etat == 'proche':
        return produits.filter(datePeremption__gte=aujourdhui, datePeremption__lte=limite)
    return produits.filter(datePeremption__lt=aujourdhui)


@login_required
def produit_perime(request):
    etat = 'proche' if request.GET.get('etat') == 'proche' else 'perime'
    entreprise = request.entreprise
    aujourdhui, limite = bornes_peremption(entreprise)
    produits = produits_selon_peremption(entreprise, etat).order_by('datePeremption')
    paginated = paginer(request, produits)
    for produit in paginated:
        produit.jours_restants = (produit.datePeremption - aujourdhui).days
        produit.jours_depasses = -produit.jours_restants
    return render(request, 'CommercialSoft/produitPerime.html', {
        'listes': paginated,
        'etat': etat,
        'nb_perimes': produits_selon_peremption(entreprise, 'perime').count(),
        'nb_proches': produits_selon_peremption(entreprise, 'proche').count(),
        'delai': getattr(entreprise, 'delai_alerte_peremption_mois', None) or DELAI_ALERTE_PEREMPTION_DEFAUT,
        'limite': limite,
        'peut_parametrer': est_administrateur(request.user) and entreprise is not None,
        'peut_modifier_produit': request.user.has_perm('CommercialSoft.change_produit'),
    })


@login_required
@permission_required('CommercialSoft.change_produit')
@require_POST
def produit_non_perissable(request, pk):
    """Marque un produit comme « ne périme pas » depuis la liste des périmés."""
    produit = get_object_or_404(Produit, pk=pk)
    produit.perissable = False
    produit.save(update_fields=['perissable'])
    messages.success(request, f"« {produit.libelle} » est marqué comme ne périmant pas.")
    etat = 'proche' if request.POST.get('etat') == 'proche' else 'perime'
    return redirect(f"{reverse('commerce_produitPerime')}?etat={etat}")


@login_required
@user_passes_test(est_administrateur)
@require_POST
def parametre_peremption(request):
    """L'administrateur règle le délai (en mois) qui définit « en voie de péremption »."""
    try:
        delai = int(request.POST.get('delai') or 0)
    except ValueError:
        delai = 0
    if not 1 <= delai <= 60:
        messages.error(request, "Le délai doit être compris entre 1 et 60 mois.")
    elif request.entreprise is None:
        messages.error(request, "Aucune entreprise associée à ce compte.")
    else:
        request.entreprise.delai_alerte_peremption_mois = delai
        request.entreprise.save(update_fields=['delai_alerte_peremption_mois'])
        messages.success(request, f"Délai d'alerte péremption réglé à {delai} mois.")
    return redirect(f"{reverse('commerce_produitPerime')}?etat=proche")




@login_required
def produit_rupture(request):
    produits_rupture=Produit.objects.filter(quantite__lte=F('seuil')).order_by('libelle')
    paginated = paginer(request, produits_rupture)
    return render(request, 'CommercialSoft/produitEnRupture.html',{'listes':paginated})



@login_required
def produit_livrer(request):
    return render(request, 'CommercialSoft/produitLivrer.html')



@login_required
@permission_required('CommercialSoft.view_commande')
def produit_vendu(request):
    users = utilisateurs_de_entreprise(request)
    return render(request, 'CommercialSoft/produitVendu.html', {'users': users})



@login_required
@permission_required('CommercialSoft.view_commande')
def vente_par_client(request):
    client = Client.objects.all()  # Récupérer tous les utilisateurs
    return render(request, 'CommercialSoft/venteParClient.html', {'clients': client})


@login_required
@permission_required('CommercialSoft.view_commande')
def vente_par_payement(request):
    users = utilisateurs_de_entreprise(request)
    return render(request, 'CommercialSoft/venteParPayement.html', {'users': users})


@login_required
@permission_required('CommercialSoft.view_commande')
def vente_par_categorie(request):
    categories = Categorie.objects.all()
    return render(request, 'CommercialSoft/venteParCategorie.html', {'categories': categories})




@login_required
@permission_required('CommercialSoft.view_commande')
def vente_par_type(request):
    return render(request, 'CommercialSoft/venteParTypeVente.html')



@login_required
@permission_required('CommercialSoft.view_commande')
def detail_vente(request):
    users = utilisateurs_de_entreprise(request)
    return render(request, 'CommercialSoft/detailVente.html', {'users': users})



@login_required
@permission_required('CommercialSoft.view_commande')
def mouvements_produit(request, pk):
    """Détail des entrées (réceptions) et sorties (ventes) d'un produit,
    ouvert depuis le menu de la page Situation vente."""
    produit = get_object_or_404(Produit, pk=pk)
    try:
        date_debut = parse_date(request.GET.get('date_debut') or '')
        date_fin = parse_date(request.GET.get('date_fin') or '')
    except ValueError:
        date_debut = date_fin = None

    entrees = (LivraisonProduit.objects.filter(produit=produit)
               .select_related('livraison__fournisseur'))
    sorties = (CommandeProduit.objects.filter(produit=produit)
               .select_related('commande__client', 'commande__clientSpecial', 'commande__user'))
    if date_debut:
        entrees = entrees.filter(livraison__date__gte=date_debut)
        sorties = sorties.filter(date__gte=date_debut)
    if date_fin:
        entrees = entrees.filter(livraison__date__lte=date_fin)
        sorties = sorties.filter(date__lte=date_fin)
    entrees = list(entrees.order_by('-livraison__date', '-id'))
    sorties = list(sorties.order_by('-date', '-id'))
    for ligne in entrees + sorties:
        ligne.montant = ligne.quantite * ligne.prix

    return render(request, 'CommercialSoft/mouvementsProduit.html', {
        'produit': produit,
        'entrees': entrees,
        'sorties': sorties,
        'total_qte_entree': sum(l.quantite for l in entrees),
        'total_qte_sortie': sum(l.quantite for l in sorties),
        'total_montant_entree': separateur(sum(l.montant for l in entrees)),
        'total_montant_sortie': separateur(sum(l.montant for l in sorties)),
        'date_debut': date_debut.isoformat() if date_debut else '',
        'date_fin': date_fin.isoformat() if date_fin else '',
        'peut_voir_reception': est_admin_ou_gestionnaire(request.user)
            and request.user.has_perms(['CommercialSoft.view_livraison', 'CommercialSoft.view_livraisonproduit']),
    })


@login_required
@permission_required('CommercialSoft.view_commande')
def situation_vente(request):
    produit = Produit.objects.all()  # Récupérer tous les utilisateurs
    return render(request, 'CommercialSoft/situationVente.html', {'listes': produit})






@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.add_livraison')
@permission_required('CommercialSoft.add_livraisonproduit')
def reception_create(request):
    if request.method == 'POST':
        livraison_form = LivraisonForm(request.POST)

        # ✅ 1) COPIE du POST modifiable
        post_data = request.POST.copy()

        # ✅ 2) Récupérer le nombre total de formulaires dans le formset
        total_forms = int(post_data.get('livraisonproduit_set-TOTAL_FORMS', 0))

        # ✅ 3) Boucle sur chaque formulaire du formset
        for i in range(total_forms):
            key = f"livraisonproduit_set-{i}-peremption"
            val = post_data.get(key, "").strip()

            if val:
                try:
                    # ✅ Séparer MM/AA
                    mm, yy = val.split("/")

                    # ✅ Transformer AA en YYYY (ex: 25 -> 2025)
                    yy = "20" + yy  # Si tu veux une logique intelligente 19xx/20xx, je peux te l'ajouter

                    # ✅ Reformater en YYYY-MM-01 (format accepté par DateField)
                    post_data[key] = f"{yy}-{mm}-01"
                except:
                    # si mauvais format, on laisse Django déclencher l'erreur
                    pass

        # ✅ 4) On recrée le formset AVEC les valeurs corrigées
        formset = LivraisonProduitFormSet(post_data)

        # ✅ 5) Validation
        if livraison_form.is_valid() and formset.is_valid():
            with transaction.atomic():  # évite les données partielles
                try:
                    # ✅ Enregistrer la livraison
                    livraison_form.instance.entreprise = request.entreprise
                    livraison = livraison_form.save()

                    # ✅ Traiter chaque ligne du formset
                    for form in formset:
                        if not (form.cleaned_data.get('produit') and form.cleaned_data.get('quantite')):
                            continue  # ignorer les lignes vides

                        livraison_produit = form.save(commit=False)
                        livraison_produit.livraison = livraison
                        livraison_produit.entreprise = request.entreprise

                        # ✅ Mise à jour du stock produit
                        produit_id=livraison_produit.produit.id
                        # produit livraison_produit.produit
                        produit = Produit.objects.get(id=produit_id)
                        produit.quantiteTotal += livraison_produit.quantite
                        produit.prixAchat = livraison_produit.prix
                        produit.quantite += livraison_produit.quantite
                        produit.prixDetail = livraison_produit.prixDetail
                        if livraison_produit.prixEnGros:
                            produit.prixEnGros = livraison_produit.prixEnGros
                        produit.save()

                        # ✅ Enregistrer la ligne de livraison
                        livraison_produit.save()

                    from .decaissements_auto import pour_livraison
                    pour_livraison(livraison, request.user)
                    messages.success(request, "Enregistrement réussi")
                    return redirect('commerce_reception')

                except Exception as e:
                    messages.error(request, f"Erreur lors de l’enregistrement : {e}")

        else:
            # Afficher les erreurs
            messages.error(request, "Formulaire invalide")
            for error in formset.errors:
                if error:
                    messages.error(request, f"Erreur dans un formulaire : {error}")

    # ✅ 6) GET → afficher page avec formulaires vides
    livraison_form = LivraisonForm()
    formset = LivraisonProduitFormSet()
    produits = Produit.objects.all()

    return render(request, 'CommercialSoft/reception2.html', {
        'livraison_form': livraison_form,
        'formset': formset,
        'listes': produits,
    })










#------------------------- nouvelle reception ------------------------------
# views.py
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import csrf_exempt
from django.utils.dateparse import parse_date
from django.contrib.auth.decorators import login_required
from django.db import transaction
from datetime import date
import json

from .models import Produit, Fournisseur, Livraison, LivraisonProduit, DetteFournisseur

@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_GET
def api_reception(request):
    """
    Données de base pour le offline :
    - produits (partagés avec la vente via localforage 'produits')
    - fournisseurs (localforage 'fournisseurs')
    """
    prods = list(Produit.objects.values(
        "id", "libelle", "prixAchat", "prixDetail", "prixEnGros", "quantite", "categorie",
        "datePeremption", "perissable", "quantiteMaxVente",
    ))
    categories= list(Categorie.objects.values("id", "nom"))

    fours = list(Fournisseur.objects.values("id", "nom"))
    return JsonResponse({"produits": prods, "fournisseurs": fours,"categories":categories})


def _mm_aa_to_date(mm_aa: str):
    """ '10/25' -> date(2025,10,1). Retourne None si vide/KO. """
    try:
        mm, aa = (mm_aa or "").split("/")
        yy = int("20" + aa.strip())
        mm = max(1, min(int(mm.strip()), 12))
        return date(yy, mm, 1)
    except Exception:
        return None


@login_required
@require_POST
@permission_required('CommercialSoft.add_livraison')
@permission_required('CommercialSoft.add_livraisonproduit')
def api_sync_livraisons(request):
    """
    Reçoit UNE livraison locale (offline) et la persiste.
    - crée Livraison + LivraisonProduit
    - met à jour le stock Produit (entrée)
    - enregistre DetteFournisseur si typePayement == 'Pret'
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception as e:
        return JsonResponse({"success": False, "error": f"JSON invalide: {e}"}, status=400)

    fournisseur_id = payload.get("fournisseur")
    lignes = payload.get("lignes", [])
    montant = int(payload.get("montant") or 0)
    numeroFacture = payload.get("numeroFacture") or None
    typePayement = payload.get("typePayement") or "Espece"
    date_str = payload.get("date") or ""
    id_local = payload.get("id_local")

    if not fournisseur_id or not lignes:
        return JsonResponse({"success": False, "error": "Fournisseur et lignes requis"}, status=400)

    # Cf. sync_ventes/id_local : un retry du client (timeout cote offline-core.js
    # alors que le premier envoi avait en realite reussi) recreerait sinon la
    # livraison et doublerait l'entree de stock a chaque rejeu.
    if id_local and Livraison.objects.filter(client_uid=id_local).exists():
        return JsonResponse({"success": True, "message": "Facture déjà synchronisée"})

    try:
        fournisseur = Fournisseur.objects.get(id=fournisseur_id)
    except Fournisseur.DoesNotExist:
        return JsonResponse({"success": False, "error": "Fournisseur introuvable"}, status=404)

    liv_date = parse_date(date_str) or date.today()

    try:
        with transaction.atomic():
            liv = Livraison.objects.create(
                fournisseur=fournisseur,
                date=liv_date,
                montant=montant,
                numeroFacture=numeroFacture,
                typePayement=typePayement,
                client_uid=id_local,
            )

            # Tout en lots (et non une requête par ligne) : rapide même pour des milliers de lignes.
            # Les produits sont verrouillés le temps de mettre le stock à jour.
            def _entier(valeur):
                try:
                    return int(float(valeur or 0))
                except (TypeError, ValueError):
                    return 0
            ids = {_entier(li.get("produit_id")) for li in lignes if isinstance(li, dict)}
            produits = Produit.objects.select_for_update().in_bulk([i for i in ids if i])
            categories = Categorie.objects.in_bulk([
                _entier(li.get("categorie")) for li in lignes if isinstance(li, dict) and _entier(li.get("categorie"))
            ])

            nouvelles_lignes, modifies = [], {}
            for li in lignes:
                if not isinstance(li, dict):
                    continue
                pid = _entier(li.get("produit_id"))
                qte = _entier(li.get("quantite"))
                prix = _entier(li.get("prix"))
                prixEnGros = _entier(li.get("prixEnGros"))
                prixDetail = _entier(li.get("prixDetail"))
                per_mm_aa = (li.get("peremption") or "").strip()
                if not pid or qte <= 0 or prix < 0:
                    continue

                pr = produits.get(pid)
                if not pr:
                    continue

                # lire catégorie
                cat = categories.get(_entier(li.get("categorie")))
                if cat:
                    pr.categorie = cat

                per_date = _mm_aa_to_date(per_mm_aa)

                nouvelles_lignes.append(LivraisonProduit(
                    entreprise_id=liv.entreprise_id,
                    livraison=liv,
                    produit=pr,
                    quantite=qte,
                    prix=prix,
                    prixEnGros=prixEnGros,
                    prixDetail=prixDetail,
                    peremption=per_date
                ))

                # entrée de stock + mise à jour prix et péremption
                pr.quantite += qte
                pr.quantiteTotal += qte
                pr.prixAchat = prix
                # Le champ réception est en MM/AA : si le mois/année n'a pas
                # changé, on garde la date exacte du produit (sinon le jour
                # serait ramené au 1er du mois à chaque réception).
                if per_date and pr.perissable and (
                    pr.datePeremption is None
                    or (pr.datePeremption.year, pr.datePeremption.month) != (per_date.year, per_date.month)
                ):
                    pr.datePeremption = per_date
                if prixDetail > 0:
                    pr.prixDetail = prixDetail
                if prixEnGros > 0:
                    pr.prixEnGros = prixEnGros
                modifies[pr.pk] = pr

            LivraisonProduit.objects.bulk_create(nouvelles_lignes, batch_size=500)
            Produit.objects.bulk_update(
                list(modifies.values()),
                ['quantite', 'quantiteTotal', 'prixAchat', 'prixDetail', 'prixEnGros', 'datePeremption', 'categorie'],
                batch_size=500,
            )
            lignes_traitees = len(nouvelles_lignes)

            if lignes_traitees == 0:
                # Aucune ligne valide (produit_id/quantite/prix manquant ou introuvable) :
                # annule la Livraison plutot que de repondre "success" alors qu'aucun
                # stock n'a ete mis a jour (cf. le controle qte<=0/prix<=0 ci-dessus qui
                # ignorait silencieusement ces lignes).
                raise ValueError("Aucune ligne valide : verifiez produit, quantite et prix d'achat (> 0).")

            if typePayement == "Pret":
                DetteFournisseur.objects.create(
                    fournisseur=fournisseur,
                    montant=montant,
                    date=liv_date,
                    facture=liv
                )
            else:
                # Payée en espèces : part caisse du jour → dépense, reste (argent du patron) → décaissement
                from .decaissements_auto import pour_livraison
                pour_livraison(liv, request.user, payload.get("montantCaisse"))

        return JsonResponse({"success": True, "livraison_id": liv.id})
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=500)








"""
@login_required
def reception_create(request):
    if request.method == 'POST':
        livraison_form = LivraisonForm(request.POST)
        detteFournisseur_form = DetteFournisseur(request.POST)
        produits_json = request.POST.get('jsonDataInput', '[]')  # JSON envoyé depuis JS
        try:
            produits_data = json.loads(produits_json)
        except json.JSONDecodeError:
            produits_data = []

        if livraison_form.is_valid() and (not produits_data == []):
            with transaction.atomic():
                try:
                    # Création de la commande
                    livraison= livraison_form.save()

                    montantTotal = 0

                    for item in produits_data:
                        produit_id = item.get('id')
                        quantite = int(item.get('quantite', 0))
                        prix = int(item.get('prix', 0))
                        prixDetail=int(item.get('prixDetail',0))
                        peremption=date(item.get('peremption'))

                        if not produit_id or quantite <= 0:
                            continue

                        produit = Produit.objects.get(id=produit_id)

                        produit.quantite += quantite
                        produit.save()

                        LivraisonProduit.objects.create(
                            livraison=livraison,
                            produit=produit,
                            quantite=quantite,
                            prix=prix,
                            prixDetail=prixDetail,
                            peremption=peremption
                        )

                        montantTotal += prix * quantite

                    livraison.montant = montantTotal
                    livraison.save()

                    # Gestion Pret
                    if livraison.typePayement == "Pret":
                        detteFournisseur_form.fields['fournisseur'].required = True
                        if detteFournisseur_form.is_valid():
                            pret = detteFournisseur_form.save(commit=False)
                            pret.livraison = livraison
                            pret.montant = livraison.montant
                            pret.date = livraison.date
                            pret.save()
                            livraison.fournisseur = pret.fournisseur
                            livraison.save()
                        else:
                            messages.error(request, "Erreur dans le formulaire de Pret.")
                    else:
                        detteFournisseur_form.fields['fournisseur'].required = False

                    messages.success(request, "Enregistrement réussi !")

                    # Préparer les formulaires vides pour réaffichage
                    livraison_form = LivraisonForm()
                    detteFournisseur_form = DetteFournisseurForm()
                    produits = Produit.objects.all()
                    return render(request, 'CommercialSoft/reception2.html', {
                        'commande_form': livraison_form,
                        'pret_form': pret_form,
                        'listes': produits,
                        'recu_url': '/commerce_recu',
                        'venteId': livraison.id
                    })
                except Exception as e:
                    messages.error(request, f"Erreur d'enregistrement: {e}")
        else:
            messages.error(request, "Formulaire incomplet ou aucun produit sélectionné.")

    # GET ou formulaire invalide
    livraison_form = LivraisonForm()
    detteFournisseur_form = DetteFournisseurForm()
    produits = Produit.objects.all()
    boutique= request.entreprise
    return render(request, 'CommercialSoft/reception2.html', {
        'commande_form': livraison_form,
        'pret_form': detteFournisseur_form,
        'listes': produits,
        'user':request.user,
        'boutique': boutique,
    })
"""






def _libelle_paiement_lie(livraison):
    """« le décaissement lié (… GNF) et la dépense caisse du jour liée (… GNF) »."""
    from . import decaissements_auto as dauto
    caisse, patron = dauto.montants_lies(livraison)
    parties = []
    if dauto.lies_livraison(livraison).exists():
        parties.append(f"le décaissement lié ({separateur(patron)} GNF)")
    if caisse:
        parties.append(f"la dépense caisse du jour liée ({separateur(caisse)} GNF)")
    return " et ".join(parties) or "le paiement lié"


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.delete_livraison')
def reception_delete(request, pk):
    from . import decaissements_auto as dauto
    livraison = get_object_or_404(Livraison, pk=pk)
    if dauto.a_paiement_lie(livraison) and request.method != 'POST':
        # Réception payée en espèces : on demande quoi faire de son paiement (décaissement / dépense)
        return render(request, 'CommercialSoft/confirmation_decaissement.html', {
            'titre': "Supprimer la réception",
            'message': f"Supprimer la réception n° {livraison.pk} de {livraison.fournisseur.nom} "
                       f"({separateur(livraison.montant)} GNF) ?",
            'nom_choix': 'supprimer_decaissement',
            'libelle_choix': "Supprimer aussi " + _libelle_paiement_lie(livraison),
            'bouton': "Supprimer la réception", 'retour': reverse('produitLivrer'),
        })
    try:
        with transaction.atomic():
            if dauto.choix_coche(request, 'supprimer_decaissement'):
                dauto.supprimer_paiements_livraison(livraison)
            livraison.delete()
        messages.success(request, "livraison supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette livraison est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('produitLivrer')




@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_livraison')
def reception_edit(request, pk):
    from . import decaissements_auto as dauto
    livraisonP = get_object_or_404(LivraisonProduit, pk=pk)
    a_un_decaissement = dauto.a_paiement_lie(livraisonP.livraison)
    if request.method == "POST":
        form = LivraisonProduitForm(request.POST, instance=livraisonP)
        if form.is_valid():
            livraisonP.save()
            if a_un_decaissement and dauto.choix_coche(request, 'maj_decaissement'):
                dauto.mettre_a_jour_livraison(livraisonP.livraison, dauto.total_lignes(livraisonP.livraison))
            messages.success(request, "Livraison mise à jour avec succès!")
            return redirect('produitLivrer')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la livraison.")
    else:
        form = LivraisonProduitForm(instance=livraisonP)
    
    return render(request, 'CommercialSoft/modification.html', {
        'form': form,
        'option_decaissement': "Mettre à jour aussi le paiement lié : décaissement / dépense caisse du jour "
                               "(nouveau total des lignes de la réception)" if a_un_decaissement else None,
    })




@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.view_livraison')
@permission_required('CommercialSoft.view_livraisonproduit')
def detail_reception(request, pk):
    from . import decaissements_auto as dauto
    livraison = get_object_or_404(Livraison, pk=pk)
    a_un_decaissement = dauto.a_paiement_lie(livraison)

    if request.method == "POST":
        form = LivraisonProduitForm(request.POST)
        if form.is_valid():  # Vérifier la validité AVANT d'utiliser form
            produit = form.save(commit=False)
            produit.livraison = livraison
            produit.entreprise = request.entreprise
            produit.save()
            if a_un_decaissement and dauto.choix_coche(request, 'maj_decaissement'):
                dauto.mettre_a_jour_livraison(livraison, dauto.total_lignes(livraison))
            return redirect('commerce_detailReception', pk=pk)  # Rediriger après un POST réussi

    else:
        form = LivraisonProduitForm()  # Instancier un nouveau formulaire

    produits = LivraisonProduit.objects.filter(livraison=livraison)
    return render(request, 'CommercialSoft/detailProduitLivrer.html', {'listes': produits, 'form': form,'livraison': livraison,
                                                                         'a_un_decaissement': a_un_decaissement})





@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.delete_livraisonproduit')
def produit_livrer_delete(request, pk):
    from . import decaissements_auto as dauto
    livraisonP = get_object_or_404(LivraisonProduit, pk=pk)
    livraison = livraisonP.livraison
    if dauto.a_paiement_lie(livraison):
        nouveau = dauto.total_lignes(livraison, sauf=livraisonP.pk)
        if request.method != 'POST':
            return render(request, 'CommercialSoft/confirmation_decaissement.html', {
                'titre': "Retirer un produit de la réception",
                'message': f"Retirer « {livraisonP.produit.libelle} » de la réception n° {livraison.pk} ?",
                'nom_choix': 'maj_decaissement',
                'libelle_choix': f"Mettre à jour le paiement lié (décaissement / dépense caisse du jour) "
                                 f"avec le nouveau total des lignes ({separateur(nouveau)} GNF)",
                'bouton': "Retirer le produit", 'retour': reverse('commerce_detailReception', args=[livraison.pk]),
            })
        if dauto.choix_coche(request, 'maj_decaissement'):
            dauto.mettre_a_jour_livraison(livraison, nouveau)
    try:
        livraisonP.delete()
        messages.success(request, "Produit supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette produit est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_detailReception', livraisonP.livraison.id)



@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def reception_par_produit(request):
    produit = Produit.objects.all()  # Récupérer tous les utilisateurs
    fournisseur=Fournisseur.objects.all()
    return render(request, 'CommercialSoft/receptionParProduit.html', {'listes': produit,'listesFour':fournisseur})




@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def recherche_reception_produit(request):
    if request.method == "POST":
        idFournisseur = request.POST.get('idFournisseur')
        idProduit = request.POST.get('idProduit')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        # Préparation de la requête avec select_related pour optimiser
        livraisons_produits = LivraisonProduit.objects.select_related('livraison', 'produit', 'livraison__fournisseur')

        # Application des filtres si fournis
        if dateDebut:
            livraisons_produits = livraisons_produits.filter(livraison__date__gte=dateDebut)
        if dateFin:
            livraisons_produits = livraisons_produits.filter(livraison__date__lte=dateFin)
        if idFournisseur:
            livraisons_produits = livraisons_produits.filter(livraison__fournisseur__id=idFournisseur)
        if idProduit:
            livraisons_produits = livraisons_produits.filter(produit__id=idProduit)

        # Totaux sur toutes les lignes trouvées (pas seulement celles affichées)
        totaux = livraisons_produits.aggregate(
            total_quantite=Sum('quantite'),
            total_montant=Sum(ExpressionWrapper(F('quantite') * F('prix'), output_field=BigIntegerField())),
            nombre_lignes=Count('id'),
        )

        # Construction de la réponse
        resultats = []
        for lp in livraisons_produits.order_by('-livraison__date')[:MAX_RESULTATS_RECHERCHE]:
            resultats.append({
                "id": lp.produit.id,
                "fournisseur": lp.livraison.fournisseur.nom,
                "produit": lp.produit.libelle,
                "quantite": lp.quantite,
                "prix": lp.prix,
                "date_livraison": lp.livraison.date.strftime("%Y-%m-%d"),
            })

        return JsonResponse({
            "livraisons": resultats,
            "total_montant": totaux['total_montant'] or 0,
            "total_quantite": totaux['total_quantite'] or 0,
            "nombre": totaux['nombre_lignes'],
        })

    return JsonResponse({"error": "Requête invalide"}, status=400)




@login_required
def get_produit_details(request):
    produit_id = request.GET.get('produit_id')
    try:
        produit = Produit.objects.get(id=produit_id)
        data = {
            "success": True,
            "prix_achat": produit.prixAchat,  # Remplacez par le champ réel
            "prix_detail": produit.prixDetail,  # Remplacez par le champ réel
            "prix_en_gros": produit.prixEnGros,  # Remplacez par le champ réel
            "stock": produit.quantite,  # Remplacez par le champ réel
        }
    except Produit.DoesNotExist:
        data = {
            "success": False,
            "error": f"Produit avec l'ID {produit_id} introuvable."
        }
    except Exception as e:
        data = {
            "success": False,
            "error": str(e)
        }
    
    return JsonResponse(data)




from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from .models import Categorie, Produit

@login_required
def recherche_produit(request):
    if request.method == "POST":
        categorieId = request.POST.get('idCategorie')
        produitId = request.POST.get("produitId")

        produits = Produit.objects.all()  # Récupérer tous les produits par défaut

        # Filtrer par catégorie si elle est fournie
        if categorieId and categorieId != "0":
            try:
                cat = Categorie.objects.get(id=categorieId)
                produits = produits.filter(categorie=cat)
            except Categorie.DoesNotExist:
                return JsonResponse({"error": "Catégorie introuvable"}, status=404)

        # Filtrer par produit si fourni
        if produitId and produitId != "0":
            try:
                produits = produits.filter(id=produitId)
            except Produit.DoesNotExist:
                return JsonResponse({"error": "Produit introuvable"}, status=404)

        # Construire la réponse JSON
        produits_data = [
            {
                "id":produit.id,
                "code": produit.codebare,
                "libelle": produit.libelle,
                "quantite": produit.quantite,
                "prixAchat": produit.prixAchat,
                "prixDetail": produit.prixDetail,
                "prixEnGros": produit.prixEnGros,
                "peremption": produit.datePeremption.strftime("%Y-%m-%d") if produit.datePeremption else None,
                "seuil": produit.seuil,
                "quantiteMaxVente": produit.quantiteMaxVente,
            }
            for produit in produits.order_by('libelle')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"produits": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)







@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def recherche_produit_livrer(request):
    if request.method == "POST":
        numFacture = request.POST.get('numFacture')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        livraisons = Livraison.objects.filter(date__gte=dateDebut, date__lte=dateFin)  # Récupérer tous les produits par défaut

        # Filtrer par numFacture si elle est fournie
        if numFacture:
            try:
                livraisons = Livraison.objects.filter(numeroFacture=numFacture, date__gte=dateDebut, date__lte=dateFin)
            except Categorie.DoesNotExist:
                return JsonResponse({"error": "Numero facture introuvable"}, status=404)

        montant_sq = (LivraisonProduit.objects.filter(livraison=OuterRef('pk'))
                      .order_by().values('livraison')
                      .annotate(total=Sum(F('quantite') * F('prix')))
                      .values('total'))

        livraisons = livraisons.select_related('fournisseur').annotate(
            montant_calc=Coalesce(Subquery(montant_sq, output_field=BigIntegerField()), 0)
        )

        # Construire la réponse JSON
        produits_data = [
            {
                "id":livraison.id,
                "fournisseur": livraison.fournisseur.nom,
                "date": livraison.date,
                "montant": livraison.montant_calc,
                "numFacture": livraison.numeroFacture,
            }
            for livraison in livraisons.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"livraison": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)





"""
@login_required
def vente_create(request):
    if request.method == 'POST':
        commande_form = CommandeForm(request.POST)
        formset = CommandeProduitFormSet(request.POST)
        pret_form=pretClientForm(request.POST)

        if commande_form.is_valid() and formset.is_valid():
            with transaction.atomic():  # Ensure database integrity
                try:
                    # Save Commande
                    commande = commande_form.save(commit=False)
                    commande.user=request.user
                    commande.montantAchat=0
                    commande.save()
                    # Process each form in the formset
                    montantAchat=0
                    for form in formset:
                        if not (form.cleaned_data.get('produit') and form.cleaned_data.get('quantite')) or form.cleaned_data.get('DELETE'):
                            continue
                        
                        commande_produit = form.save(commit=False)
                        commande_produit.commande = commande

                        produit = commande_produit.produit
                        if form.cleaned_data.get('quantite') <= 0 or form.cleaned_data.get('quantite') > produit.quantite:
                            messages.error(request, "La quantité doit être suffisante et supérieure à zéro.")
                            continue

                        produit.quantite -= commande_produit.quantite

                        produit.save()

                        commande_produit.save()
                        #calcul du montantAchat
                        montantAchat+=produit.prixAchat*commande_produit.quantite

                    commande.montantAchat=montantAchat
                    commande.save()

                    if commande.typePayement == "Pret":
                        pret_form.fields['client'].required = True  # Rendre obligatoire pour "Pret"
                    else:
                        pret_form.fields['client'].required = False 

                    if commande.typePayement=="Pret":
                        pret=pret_form.save(commit=False)
                        pret.payer="Non"
                        pret.user=request.user
                        pret.commande=commande
                        pret.montant=commande.montant
                        pret.date=commande.date
                        pret.save()

                        
                        commande.client=pret.client
                        commande.save()
                    
                    messages.success(request,"Enregistrement reussi")

                    commande_form = CommandeForm()
                    formset = CommandeProduitFormSet()
                    pret_form=pretClientForm()
                    produits = Produit.objects.all()
                    return render(request, 'CommercialSoft/baseVente.html', {'commande_form': commande_form,'formset': formset,'pret_form':pret_form,'listes': produits,'recu_url': '/commerce_recu','venteId':commande.id})
                except Exception as e:
                    # Handle exceptions (log error, notify user, etc.)
                    messages.error(request,f"Erreur d'enregistrement: {e}")
        else:
            messages.error(request, f"Erreurs dans le formulaire de commande : {commande_form.errors}")
            for error in formset.errors:
                if error:  # Vérifie si l'erreur existe
                    messages.error(request, f"Erreur dans un formulaire : {error}")
    
    commande_form = CommandeForm()
    formset = CommandeProduitFormSet()
    pret_form=pretClientForm()

    produits = Produit.objects.all()
    return render(request, 'CommercialSoft/baseVente.html', {
        'commande_form': commande_form,
        'formset': formset,
        'pret_form':pret_form,
        'listes': produits,
    })
"""






@login_required
def vente_creates(request):
    if request.method == 'POST':
        commande_form = CommandeForm(request.POST)
        pret_form = pretClientForm(request.POST)
        produits_json = request.POST.get('jsonDataInput', '[]')  # JSON envoyé depuis JS
        try:
            produits_data = json.loads(produits_json)
        except json.JSONDecodeError:
            produits_data = []

        depassements = depassements_quantite_max(
            (item.get('id'), item.get('quantite')) for item in produits_data if isinstance(item, dict)
        )
        if depassements:
            messages.error(request, message_quantite_max(depassements))
        elif commande_form.is_valid() and (not produits_data == []):
            with transaction.atomic():
                try:
                    # Création de la commande
                    commande = commande_form.save(commit=False)
                    if commande.date and timezone.is_naive(commande.date):
                        commande.date = timezone.make_aware(commande.date)
                    commande.user = request.user
                    commande.montantAchat = 0
                    commande.entreprise = request.entreprise
                    commande.save()

                    montantAchat = 0
                    montantTotal = 0

                    produit_ids = [item.get('id') for item in produits_data if item.get('id')]
                    produits_par_id = {
                        produit.id: produit
                        for produit in Produit.objects.select_for_update().filter(id__in=produit_ids)
                    }

                    for item in produits_data:
                        produit_id = item.get('id')
                        quantite = int(item.get('quantite', 0))
                        prix = int(item.get('prix', 0))

                        if not produit_id or quantite <= 0:
                            continue

                        produit = produits_par_id.get(int(produit_id))
                        if produit is None:
                            continue

                        if quantite > produit.quantite:
                            messages.error(request, f"La quantité de {produit.libelle} est insuffisante.")
                            continue

                        produit.quantite -= quantite
                        produit.save()

                        CommandeProduit.objects.create(
                            commande=commande,
                            produit=produit,
                            quantite=quantite,
                            prix=prix
                        )

                        montantAchat += produit.prixAchat * quantite
                        montantTotal += prix * quantite

                    commande.montantAchat = montantAchat
                    commande.montant = montantTotal
                    commande.save()

                    # Gestion Pret
                    if commande.typePayement == "Pret":
                        pret_form.fields['client'].required = True
                        if pret_form.is_valid():
                            pret = pret_form.save(commit=False)
                            pret.commande = commande
                            pret.user = request.user
                            pret.montant = commande.montant
                            pret.date = commande.date
                            pret.payer = "Non"
                            pret.entreprise = request.entreprise
                            pret.save()
                            commande.client = pret.client
                            commande.save()
                        else:
                            messages.error(request, "Erreur dans le formulaire de Pret.")
                    else:
                        pret_form.fields['client'].required = False

                    messages.success(request, "Enregistrement réussi !")

                    # Préparer les formulaires vides pour réaffichage
                    commande_form = CommandeForm()
                    pret_form = pretClientForm()
                    produits = Produit.objects.all()
                    return render(request, 'CommercialSoft/vente.html', {
                        'commande_form': commande_form,
                        'pret_form': pret_form,
                        'listes': produits,
                        'recu_url': '/commerce_recu',
                        'venteId': commande.id
                    })
                except Exception as e:
                    messages.error(request, f"Erreur d'enregistrement: {e}")
        else:
            messages.error(request, "Formulaire incomplet ou aucun produit sélectionné.")

    # GET ou formulaire invalide
    commande_form = CommandeForm()
    pret_form = pretClientForm()
    produits = Produit.objects.all()
    boutique= request.entreprise
    return render(request, 'CommercialSoft/vente2.html', {
        'commande_form': commande_form,
        'pret_form': pret_form,
        'listes': produits,
        'user':request.user,
        'boutique': boutique,
    })











@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_vente(request):
    if request.method == "POST":
        idUser = request.POST.get('idUser')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        # Construire le filtre dynamique
        filtre = {}

        # Ajouter les filtres pour les dates si elles sont fournies
        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            fin = _borne_fin_journee(dateFin)
            if fin:
                filtre["date__lt"] = fin

        # Vérifier si idUser est valide (non 0 et correspondant à un utilisateur existant)
        if idUser and idUser != "0":
            user = utilisateur_de_entreprise(request, idUser)
            if user is None:
                return JsonResponse({"error": "Utilisateur introuvable"}, status=404)
            filtre["user"] = user

        # Appliquer le filtre à la requête
        ventes = Commande.objects.filter(**filtre).select_related('user', 'client')

        montantRetour = (
                            Retour.objects
                            .filter(**filtre)
                            .annotate(montant=ExpressionWrapper(F('prix') * F('quantite'), output_field=DecimalField(max_digits=38, decimal_places=2)))
                            .aggregate(total=Sum('montant'))['total'] or 0
                        )

        # Construire la réponse JSON
        produits_data = [
            {
                "id": vente.id,
                "montant": vente.montant,
                "remise": vente.remise,
                "net": vente.montant - vente.remise,
                "date": vente.date,
                "user": vente.user.username if vente.user else "",
                "type": vente.typeVente,
                "payement": vente.typePayement,
                "client": vente.client.nom if vente.client else "",
                "montantAchat":vente.montantAchat,
            }
            for vente in ventes.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"vente": produits_data,"montantRetour": montantRetour})

    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_vente_client(request):
    if request.method == "POST":
        idClient = request.POST.get('idClient')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        # Construire le filtre dynamique
        filtre = {}

        # Ajouter les filtres pour les dates si elles sont fournies
        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            fin = _borne_fin_journee(dateFin)
            if fin:
                filtre["date__lt"] = fin

        # Vérifier si idUser est valide (non 0 et correspondant à un utilisateur existant)
        if idClient and idClient != "0":
            try:
                client = Client.objects.get(id=idClient)
                filtre["client"] = client
            except Client.DoesNotExist:
                return JsonResponse({"error": "Client introuvable"}, status=404)

        # Appliquer le filtre à la requête
        ventes = Commande.objects.filter(**filtre).select_related('client')

        # Construire la réponse JSON
        produits_data = [
            {
                "id": vente.id,
                "montant": vente.montant,
                "remise": vente.remise,
                "net": vente.montant - vente.remise,
                "date": vente.date,
                "type": vente.typeVente,
                "payement": vente.typePayement,
                "client": vente.client.nom if vente.client else "",
                "montantAchat":vente.montantAchat,
            }
            for vente in ventes.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"vente": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)





@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_vente_payement(request):
    if request.method == "POST":
        payement = request.POST.get('payement')
        idUser = request.POST.get('idUser')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        # Construire le filtre dynamique
        filtre = {}

        # Ajouter les filtres pour les dates si elles sont fournies
        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            fin = _borne_fin_journee(dateFin)
            if fin:
                filtre["date__lt"] = fin

        # Vérifier si idUser est valide (non 0 et correspondant à un utilisateur existant)
        if payement and payement != "0":
            try:
                filtre["typePayement"] = payement
            except :
                return JsonResponse({"error": "Payement introuvable"}, status=404)

        # Vérifier si idUser est valide (non 0 et correspondant à un utilisateur existant)
        if idUser and idUser != "0":
            user = utilisateur_de_entreprise(request, idUser)
            if user is None:
                return JsonResponse({"error": "Utilisateur introuvable"}, status=404)
            filtre["user"] = user

        # Appliquer le filtre à la requête
        ventes = Commande.objects.filter(**filtre).select_related('user', 'client')

        # Construire la réponse JSON
        produits_data = [
            {
                "id": vente.id,
                "montant": vente.montant,
                "remise": vente.remise,
                "net": vente.montant - vente.remise,
                "date": vente.date,
                "user": vente.user.username if vente.user else "",
                "type": vente.typeVente,
                "payement": vente.typePayement,
                "client": vente.client.nom if vente.client else "",
                "montantAchat":vente.montantAchat,
            }
            for vente in ventes.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"vente": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_vente_categorie(request):
    if request.method == "POST":
        idCategorie = request.POST.get('categorie')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        # Construire le filtre dynamique sur les ventes (pour les dates)
        filtre = {}
        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            fin = _borne_fin_journee(dateFin)
            if fin:
                filtre["date__lt"] = fin

        commande_ids = Commande.objects.filter(**filtre).values_list('id', flat=True)

        commandesP = (
            CommandeProduit.objects
            .filter(commande_id__in=commande_ids)
            .select_related('produit', 'produit__categorie', 'commande')
        )

        if idCategorie and idCategorie != "0":
            try:
                categorie = Categorie.objects.get(id=idCategorie)
            except Categorie.DoesNotExist:
                return JsonResponse({"error": "Categorie introuvable"}, status=404)
            commandesP = commandesP.filter(produit__categorie=categorie)

        # Construire la réponse JSON
        produits_data = [
            {
                "id": commandeP.id,
                "produit": commandeP.produit.libelle if commandeP.produit else "inconnu",
                "categorie": commandeP.produit.categorie.nom if commandeP.produit and commandeP.produit.categorie else "",
                "quantite": commandeP.quantite,
                "prix": commandeP.prix,
                "montant": commandeP.prix * commandeP.quantite,
                "date": commandeP.date,
            }
            for commandeP in commandesP.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"vente": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)




@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_vente_type(request):
    if request.method == "POST":
        type = request.POST.get('type')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        # Construire le filtre dynamique
        filtre = {}

        # Ajouter les filtres pour les dates si elles sont fournies
        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            fin = _borne_fin_journee(dateFin)
            if fin:
                filtre["date__lt"] = fin

        # Vérifier si idUser est valide (non 0 et correspondant à un utilisateur existant)
        if type and type != "0":
            try:
                filtre["typeVente"] = type
            except :
                return JsonResponse({"error": "Type introuvable"}, status=404)

        # Appliquer le filtre à la requête
        ventes = Commande.objects.filter(**filtre).select_related('client')

        # Construire la réponse JSON
        produits_data = [
            {
                "id": vente.id,
                "montant": vente.montant,
                "remise": vente.remise,
                "net": vente.montant - vente.remise,
                "date": vente.date,
                "type": vente.typeVente,
                "payement": vente.typePayement,
                "client": vente.client.nom if vente.client else "",
                "montantAchat":vente.montantAchat,
            }
            for vente in ventes.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"vente": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)





@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_situation_vente(request):
    if request.method == "POST":
        idProduit = request.POST.get('idProduit')
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        filtre = {}
        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            filtre["date__lte"] = dateFin

        # Récupérer les ventes
        produits_infos = []

        if idProduit != "":
            try:
                produit = Produit.objects.get(id=idProduit)

                # Calculer quantités pour ce produit
                entree = LivraisonProduit.objects.filter(produit=produit)
                sortie = CommandeProduit.objects.filter(produit=produit)

                if dateDebut:
                    entree = entree.filter(livraison__date__gte=dateDebut)
                    sortie = sortie.filter(date__gte=dateDebut)
                if dateFin:
                    entree = entree.filter(livraison__date__lte=dateFin)
                    sortie = sortie.filter(date__lte=dateFin)

                quantite_entree = entree.aggregate(total=Sum("quantite"))["total"] or 0
                quantite_sortie = sortie.aggregate(total=Sum("quantite"))["total"] or 0
                stock = produit.quantite

                produits_infos.append({
                    "id": produit.id,
                    "libelle": produit.libelle,
                    "quantite_entree": quantite_entree,
                    "quantite_sortie": quantite_sortie,
                    "stock": stock
                })

            except Produit.DoesNotExist:
                return JsonResponse({"error": "Produit introuvable"}, status=404)

        else:
            # Parcourir tous les produits : calcul des quantités regroupé par
            # produit en 2 requêtes au lieu d'aggréger pour chaque produit.
            entree_filtre = {}
            sortie_filtre = {}
            if dateDebut:
                entree_filtre["livraison__date__gte"] = dateDebut
                sortie_filtre["date__gte"] = dateDebut
            if dateFin:
                entree_filtre["livraison__date__lte"] = dateFin
                sortie_filtre["date__lte"] = dateFin

            entrees_par_produit = dict(
                LivraisonProduit.objects.filter(**entree_filtre)
                .values("produit")
                .annotate(total=Sum("quantite"))
                .values_list("produit", "total")
            )
            sorties_par_produit = dict(
                CommandeProduit.objects.filter(**sortie_filtre)
                .values("produit")
                .annotate(total=Sum("quantite"))
                .values_list("produit", "total")
            )

            produits = Produit.objects.all().order_by('libelle')[:MAX_RESULTATS_RECHERCHE]
            for produit in produits:
                produits_infos.append({
                    "id": produit.id,
                    "libelle": produit.libelle,
                    "quantite_entree": entrees_par_produit.get(produit.id, 0),
                    "quantite_sortie": sorties_par_produit.get(produit.id, 0),
                    "stock": produit.quantite
                })

        return JsonResponse({
            "vente": produits_infos
        })

    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
def produit_par_vente(request):
    if request.method == "GET":
        vente_id = request.GET.get('vente_id')

        commande=Commande.objects.get(id=vente_id)
        commandesP = CommandeProduit.objects.filter(commande=commande)

        # Construire la réponse JSON
        produits_data = [
            {
                "id": commandeP.id,
                "produit": commandeP.produit.libelle if commandeP.produit else "inconu",
                "quantite": commandeP.quantite,
                "prix": commandeP.prix,
            }
            for commandeP in commandesP
        ]

        return JsonResponse({"listes": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_detail_vente(request):
    if request.method == "GET":
        idUser = request.GET.get('userId')
        dateDebut = request.GET.get("dateDebut")
        dateFin = request.GET.get("dateFin")

        filtre = {}

        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            fin = _borne_fin_journee(dateFin)
            if fin:
                filtre["date__lt"] = fin

        if idUser and idUser != "0":
            user = utilisateur_de_entreprise(request, idUser)
            if user is None:
                return JsonResponse({"error": "Utilisateur introuvable"}, status=404)
            filtre["user"] = user

        commande_ids = list(
            Commande.objects.filter(**filtre).order_by('-date').values_list('id', flat=True)[:MAX_RESULTATS_RECHERCHE]
        )

        commandesP = (
            CommandeProduit.objects
            .filter(commande_id__in=commande_ids)
            .select_related('produit')
            .order_by('-commande__date', 'commande_id', 'id')
        )

        produits_data = [
            {
                "id": commandeP.id,
                "produit": commandeP.produit.libelle if commandeP.produit else "inconnu",
                "quantite": commandeP.quantite,
                "prix": commandeP.prix,
                "date": commandeP.date,
                "montant": commandeP.prix * commandeP.quantite,
            }
            for commandeP in commandesP
        ]

        return JsonResponse({"listes": produits_data}, safe=False)

    return JsonResponse({"error": "Requête invalide"}, status=400)






@user_passes_test(est_admin_ou_gestionnaire)
@login_required
@permission_required('CommercialSoft.delete_commande')
def vente_delete(request, pk):
    commande = get_object_or_404(Commande, pk=pk)

    try:
        with transaction.atomic():
            # Met à jour les quantités des produits
            for commandeP in commande.commandeproduit_set.all():
                produit = commandeP.produit
                produit.quantite += commandeP.quantite  # Réajoute la quantité au stock
                produit.save()

            # Supprime la commande
            commande.delete()
            messages.success(request, "Vente supprimée avec succès !")

    except IntegrityError:
        messages.error(request, "Erreur : Cette vente est liée à d'autres entités et ne peut pas être supprimée.")
    
    return redirect('commerce_produitVendu')




@user_passes_test(est_admin_ou_gestionnaire)
@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.delete_commandeproduit')
def commandeP_delete(request):
    myid = request.POST.get("id")
    commandeP = CommandeProduit.objects.get(id=myid)
    with transaction.atomic():
        try:
            commandeP.delete()
            commande=commandeP.commande
            montant=commande.montant
            newMontant=montant-commandeP.prix
            commande.montant=newMontant
            produit=commandeP.produit
            produit.quantite += commandeP.quantite
            produit.save()
            commande.save()
            return JsonResponse({"success": True, "message": "Produit supprimé avec succès !"})
        except IntegrityError:
            return JsonResponse({"success": False, "message": "Erreur: Impossible de supprimer ce produit."}, status=400)





def depassements_quantite_max(lignes):
    """Produits d'une vente dont la quantité dépasse la quantité maximale
    autorisée par vente. `lignes` : itérable de (produit_id, quantite) ; les
    quantités d'un même produit sont additionnées. Retourne une liste de
    (produit, quantite_demandee) — vide si tout est autorisé."""
    totaux = {}
    for produit_id, quantite in lignes:
        try:
            produit_id, quantite = int(produit_id), int(quantite)
        except (TypeError, ValueError):
            continue
        totaux[produit_id] = totaux.get(produit_id, 0) + quantite
    if not totaux:
        return []
    produits = Produit.objects.filter(id__in=totaux, quantiteMaxVente__isnull=False)
    return [
        (produit, totaux[produit.id])
        for produit in produits.order_by('libelle')
        if totaux[produit.id] > produit.quantiteMaxVente
    ]


def message_quantite_max(depassements):
    details = ", ".join(
        f"{produit.libelle} (max {produit.quantiteMaxVente}, demandé {quantite})"
        for produit, quantite in depassements
    )
    return f"Vente refusée : la quantité maximale autorisée par vente est dépassée pour : {details}."


@login_required
@permission_required('CommercialSoft.change_produit')
def produit_quantite_max(request, pk):
    """Règle la quantité maximale d'un produit autorisée dans une vente."""
    from django.utils.http import url_has_allowed_host_and_scheme
    produit = get_object_or_404(Produit, pk=pk)
    retour = request.POST.get('next') or request.GET.get('next') or ''
    if not url_has_allowed_host_and_scheme(retour, allowed_hosts={request.get_host()}):
        retour = ''
    retour = retour or reverse('produitDisponible')

    if request.method == "POST":
        valeur = (request.POST.get('quantiteMaxVente') or '').strip()
        if valeur == '':
            produit.quantiteMaxVente = None
        elif valeur.isdigit() and int(valeur) > 0:
            produit.quantiteMaxVente = int(valeur)
        else:
            messages.error(request, "La quantité maximale doit être un nombre entier supérieur à 0 (ou vide pour aucune limite).")
            return redirect(f"{reverse('produitQuantiteMax', args=[produit.pk])}?next={retour}")
        produit.save(update_fields=['quantiteMaxVente'])
        if produit.quantiteMaxVente:
            messages.success(request, f"« {produit.libelle} » : {produit.quantiteMaxVente} au maximum par vente.")
        else:
            messages.success(request, f"« {produit.libelle} » : plus de quantité maximale par vente.")
        return redirect(retour)

    return render(request, 'CommercialSoft/produitQuantiteMax.html', {'produit': produit, 'next': retour})


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_produit')
def produit_edit(request, pk):
    produit = get_object_or_404(Produit, pk=pk)
    if request.method == "POST":
        form = ProduitForm(request.POST, instance=produit)
        if form.is_valid():
            form.save()
            messages.success(request, "Produit mise à jour avec succès!")
            return redirect('commerce_produit')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la produit.")
    else:
        form = ProduitForm(instance=produit)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})





@login_required
@permission_required('CommercialSoft.change_produit')
def modifierPrixProduit(request):
    return render(request, 'CommercialSoft/modificationPrix.html')


@login_required
@permission_required('CommercialSoft.change_produit')
def modifierProduitAjax(request):

    if request.method == "POST":

        produit_id = request.POST.get('produit_id')
        quantite = request.POST.get('quantite')
        prixAchat = request.POST.get('prixAchat')
        prixEnGros = request.POST.get('prixEnGros')
        prixDetail = request.POST.get('prixDetail')

        produit = Produit.objects.get(id=produit_id)

        produit.quantite = quantite
        produit.prix_achat = prixAchat
        produit.prix_en_gros = prixEnGros
        produit.prix_detail = prixDetail

        produit.save()

        return JsonResponse({
            'status': 'success'
        })

    return JsonResponse({
        'status': 'error'
    })






@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_commande')
def modifier_commande(request, pk):
    commande = get_object_or_404(Commande, pk=pk)

    if request.method == "POST":
        try:
            lignes = json.loads(request.POST.get('jsonDataInput', '[]'))
        except json.JSONDecodeError:
            lignes = []

        # `date` (date nue) sert aux lignes CommandeProduit (DateField) ;
        # `commande_date` (datetime timezone-aware) sert a Commande.date
        # (DateTimeField) — assigner directement une date nue a ce champ
        # produit un "naive datetime" a la sauvegarde (Django la complete a
        # minuit dans un fuseau non defini au lieu du fuseau du serveur).
        if request.POST.get('date'):
            date = _parse_date_vente(request.POST.get('date'))
            commande_date = _parse_datetime_vente(request.POST.get('date'))
        else:
            date = commande.date.date()
            commande_date = commande.date
        typeVente = request.POST.get('typeVente', commande.typeVente)
        typePayement = request.POST.get('typePayement', commande.typePayement)
        try:
            remise = int(request.POST.get('remise') or 0)
        except ValueError:
            remise = 0
        client_id = request.POST.get('client') or None

        if not lignes:
            return JsonResponse({"success": False, "message": "Veuillez ajouter au moins un produit."}, status=400)

        if typePayement == "Pret" and not client_id:
            return JsonResponse({"success": False, "message": "Veuillez sélectionner un client pour un prêt."}, status=400)

        depassements = depassements_quantite_max(
            (item.get('produit_id'), item.get('quantite')) for item in lignes if isinstance(item, dict)
        )
        if depassements:
            return JsonResponse({"success": False, "message": message_quantite_max(depassements)}, status=400)

        boutique = request.entreprise
        verifier_stock = not (boutique and boutique.quantiteNegative)

        try:
            with transaction.atomic():
                # Réajoute au stock les quantités des anciennes lignes avant de les remplacer
                for ancienneLigne in commande.commandeproduit_set.select_related('produit').all():
                    if ancienneLigne.produit:
                        ancienneLigne.produit.quantite += ancienneLigne.quantite
                        ancienneLigne.produit.save()
                commande.commandeproduit_set.all().delete()

                montantTotal = 0
                montantAchat = 0
                for item in lignes:
                    produit_id = item.get('produit_id')
                    quantite = int(item.get('quantite', 0))
                    prix = int(item.get('prix', 0))
                    if not produit_id or quantite <= 0:
                        continue

                    produit = Produit.objects.get(id=produit_id)
                    if verifier_stock and quantite > produit.quantite:
                        raise ValueError(f"La quantité de {produit.libelle} dépasse le stock disponible ({produit.quantite}).")

                    produit.quantite -= quantite
                    produit.save()

                    CommandeProduit.objects.create(
                        commande=commande,
                        produit=produit,
                        quantite=quantite,
                        prix=prix,
                        date=date,
                    )
                    montantTotal += prix * quantite
                    montantAchat += produit.prixAchat * quantite

                commande.date = commande_date
                commande.typeVente = typeVente
                commande.typePayement = typePayement
                commande.remise = remise
                commande.montant = montantTotal
                commande.montantAchat = montantAchat

                if typePayement == "Pret":
                    client = Client.objects.get(id=client_id)
                    commande.client = client

                    dateEcheance = _parse_date_vente(request.POST.get('dateEcheance')) if request.POST.get('dateEcheance') else None
                    commentaire = request.POST.get('commentaire') or ""
                    pret = PretClient.objects.filter(commande=commande).first()
                    if pret:
                        pret.client = client
                        pret.montant = montantTotal - remise
                        if dateEcheance:
                            pret.dateEcheance = dateEcheance
                        pret.commentaire = commentaire
                        pret.save()
                    else:
                        PretClient.objects.create(
                            client=client,
                            montant=montantTotal - remise,
                            date=date,
                            dateEcheance=dateEcheance or date,
                            commande=commande,
                            commentaire=commentaire,
                            user=request.user,
                        )

                commande.save()
        except Produit.DoesNotExist:
            return JsonResponse({"success": False, "message": "Produit introuvable."}, status=400)
        except Client.DoesNotExist:
            return JsonResponse({"success": False, "message": "Client introuvable."}, status=400)
        except ValueError as e:
            return JsonResponse({"success": False, "message": str(e)}, status=400)
        except Exception as e:
            return JsonResponse({"success": False, "message": f"Erreur d'enregistrement: {e}"}, status=400)

        return JsonResponse({"success": True, "message": "Commande modifiée avec succès !"})

    lignesInitiales = [
        {
            "produit_id": ligne.produit_id,
            "nom": ligne.produit.libelle if ligne.produit else "",
            "quantite": ligne.quantite,
            "prix": ligne.prix,
            "total": ligne.quantite * ligne.prix,
        }
        for ligne in commande.commandeproduit_set.select_related('produit').all()
    ]
    pret = PretClient.objects.filter(commande=commande).first()

    context = {
        'commande': commande,
        'lignes_json': json.dumps(lignesInitiales),
        'pret': pret,
    }
    return render(request, 'CommercialSoft/modificationCommande.html', context)





 # Example for Patient Views
@user_passes_test(est_administrateur,est_gestionnaire)
@login_required
@permission_required('CommercialSoft.delete_produit')
def produit_delete(request, pk):
    produit = get_object_or_404(Produit, pk=pk)
    try:
        produit.delete()
        messages.success(request, "Produit supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette produit est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_produit')








# examen Views
@login_required
@permission_required('CommercialSoft.add_depense')
def depense_list_create(request):
    if request.method == "POST":
        form = DepenseForm(request.POST)
        if form.is_valid():
            depense= form.save(commit=False)  # Sauvegarder après modification
            depense.user=request.user
            depense.entreprise = request.entreprise
            depense.save()
            messages.success(request, "Dépense créée avec succès !")
            return redirect('commerce_depense')
        else:
            messages.error(request, "Erreur lors de la création de la dépense.")
    else:
        form = DepenseForm()
    
    depense = Depense.objects.select_related('categorie').order_by('-date')
    paginated_depense = paginer(request, depense)
    
    return render(request, 'CommercialSoft/depense.html', {'form': form,'listes': paginated_depense})




@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_depense')
def depense_edit(request, pk):
    depense = get_object_or_404(Depense, pk=pk)
    if request.method == "POST":
        form = DepenseForm(request.POST, instance=depense)
        if form.is_valid():
            form.save()
            messages.success(request, "Depense mise à jour avec succès!")
            return redirect('commerce_depense')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la depense.")
    else:
        form = DepenseForm(instance=depense)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})





 # Example for Patient Views
@login_required
@permission_required('CommercialSoft.view_depense')
def depense_list(request):
    categorie=DepenseForm()
    return render(request, 'CommercialSoft/listeDepense.html',{'form':categorie})





@login_required
@permission_required('CommercialSoft.view_depense')
def recherche_depense(request):
    if request.method == "POST":
        numero = request.POST.get('idCategorie', '0').strip()  # Récupérer le numéro envoyé
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")
        if numero :  # Si un numéro est saisi
            categorie = Categorie_Depense.objects.get(id=numero)
            depenses=Depense.objects.filter(categorie=categorie,date__gte=dateDebut, date__lte=dateFin).select_related('categorie')
        else:  # Sinon, afficher les patients du jour
            depenses=Depense.objects.filter(date__gte=dateDebut, date__lte=dateFin).select_related('categorie')

        # Construire une réponse JSON
        patients_data = [
            {
                "id": depense.id,
                "intitule": depense.intitule,
                "quantite":depense.quantite,
                "prix": depense.prix,
                "montant":depense.quantite*depense.prix,
                "date": depense.date,
                "categorie":depense.categorie.nom,
            }
            for depense in depenses.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})
    
    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@permission_required('CommercialSoft.delete_depense')
def depense_delete(request, pk):
    depense = get_object_or_404(Depense, pk=pk)
    try:
        depense.delete()
        messages.success(request, "Depense supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette depense est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_depense')






@login_required
@permission_required('CommercialSoft.add_categorie_depense')
def categorie_depense_list_create(request):
    if request.method == "POST":
        form = CategorieDepenseForm(request.POST)
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "Categorie créée avec succès !")
            return redirect('commerce_categorieDepense')
        else:
            messages.error(request, "Erreur lors de la création de la categorie.")
    else:
        form = CategorieDepenseForm()
    
    categorie = Categorie_Depense.objects.all().order_by('nom')
    paginated_depense = paginer(request, categorie)
    
    return render(request, 'CommercialSoft/categorieDepense.html', {'form': form,'listes': paginated_depense})





@login_required
@permission_required('CommercialSoft.change_categorie_depense')
def categorie_depense_edit(request, pk):
    categorie = get_object_or_404(Categorie_Depense, pk=pk)
    if request.method == "POST":
        form = CategorieDepenseForm(request.POST, instance=categorie)
        if form.is_valid():
            form.save()
            messages.success(request, "Categorie mise à jour avec succès!")
            return redirect('commerce_categorieDepense')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la categorie.")
    else:
        form = CategorieDepenseForm(instance=categorie)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


@login_required
@permission_required('CommercialSoft.delete_categorie_depense')
def categorie_depense_delete(request, pk):
    categorie = get_object_or_404(Categorie_Depense, pk=pk)
    try:
        categorie.delete()
        messages.success(request, "Categorie supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette categorie est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_categorieDepense')





#====================================================================

# examen Views
@login_required
@permission_required('CommercialSoft.add_decaissement')
def decaissement_list_create(request):
    if request.method == "POST":
        form = DecaissementForm(request.POST)
        if form.is_valid():
            decais= form.save(commit=False)  # Sauvegarder après modification
            decais.user=request.user
            decais.entreprise = request.entreprise
            decais.save()
            messages.success(request, "Décaissement créée avec succès !")
            return redirect('commerce_decaissement')
        else:
            messages.error(request, "Erreur lors de la création de la dépense.")
    else:
        form = DecaissementForm()
    
    decaiss = Decaissement.objects.select_related('categorie').order_by('-date')
    paginated_decaiss = paginer(request, decaiss)
    
    return render(request, 'CommercialSoft/decaissement.html', {'form': form,'listes': paginated_decaiss})




@login_required
@user_passes_test(lambda u: u.is_superuser or est_administrateur(u))
@permission_required('CommercialSoft.change_decaissement')
def decaissement_edit(request, pk):
    decaiss = get_object_or_404(Decaissement, pk=pk)
    from .decaissements_auto import peut_modifier_auto
    if decaiss.automatique and not peut_modifier_auto(request.user, request.entreprise):
        messages.error(request, "Ce décaissement a été créé automatiquement : vous n'avez pas le droit de le modifier (réglage du super-administrateur).")
        return redirect('commerce_decaissement')
    if request.method == "POST":
        form = DecaissementForm(request.POST, instance=decaiss)
        if form.is_valid():
            form.save()
            messages.success(request, "Decaissement mise à jour avec succès!")
            return redirect('commerce_decaissement')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la depense.")
    else:
        form = DecaissementForm(instance=decaiss)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})





 # Example for Patient Views
@login_required
@permission_required('CommercialSoft.view_decaissement')
def decaissement_list(request):
    categorie=DecaissementForm()
    return render(request, 'CommercialSoft/listeDecaissement.html',{'form':categorie})





@login_required
@permission_required('CommercialSoft.view_decaissement')
def recherche_decaissement(request):
    if request.method == "POST":
        numero = request.POST.get('idCategorie', '0').strip()  # Récupérer le numéro envoyé
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")
        if numero :  # Si un numéro est saisi
            categorie = Categorie_Decaissement.objects.get(id=numero)
            decaiss=Decaissement.objects.filter(categorie=categorie,date__gte=dateDebut, date__lte=dateFin).select_related('categorie')
        else:  # Sinon, afficher les patients du jour
            decaiss=Decaissement.objects.filter(date__gte=dateDebut, date__lte=dateFin).select_related('categorie')

        # Construire une réponse JSON
        patients_data = [
            {
                "id": dec.id,
                "motif": dec.motif,
                "montant": dec.montant,
                "date": dec.date,
                "categorie":dec.categorie.nom,
            }
            for dec in decaiss.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})
    
    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@permission_required('CommercialSoft.delete_decaissement')
def decaissement_delete(request, pk):
    decaiss = get_object_or_404(Decaissement, pk=pk)
    from .decaissements_auto import peut_modifier_auto
    if decaiss.automatique and not peut_modifier_auto(request.user, request.entreprise):
        messages.error(request, "Ce décaissement a été créé automatiquement : vous n'avez pas le droit de le supprimer (réglage du super-administrateur).")
        return redirect('commerce_decaissement')
    try:
        decaiss.delete()
        messages.success(request, "Decaissement supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette Decaissement est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_decaissement')






@login_required
def categorie_decaissement_list_create(request):
    if request.method == "POST":
        form = CategorieDecaissementForm(request.POST)
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "Categorie créée avec succès !")
            return redirect('commerce_categorieDecaissement')
        else:
            messages.error(request, "Erreur lors de la création de la categorie.")
    else:
        form = CategorieDecaissementForm()
    
    categorie = Categorie_Decaissement.objects.all().order_by('nom')
    paginated_depense = paginer(request, categorie)
    
    return render(request, 'CommercialSoft/categorieDecaissement.html', {'form': form,'listes': paginated_depense})





@login_required
@permission_required('CommercialSoft.change_categorie_decaissement')
def categorie_decaissement_edit(request, pk):
    categorie = get_object_or_404(Categorie_Decaissement, pk=pk)
    if request.method == "POST":
        form = CategorieDecaissementForm(request.POST, instance=categorie)
        if form.is_valid():
            form.save()
            messages.success(request, "Categorie mise à jour avec succès!")
            return redirect('commerce_categorieDecaissement')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la categorie.")
    else:
        form = CategorieDecaissementForm(instance=categorie)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


@login_required
def categorie_decaissement_delete(request, pk):
    categorie = get_object_or_404(Categorie_Decaissement, pk=pk)
    try:
        categorie.delete()
        messages.success(request, "Categorie supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cette categorie est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_categorieDecaissement')


#==============================================================================





def totaux_dette_client(client):
    """Totaux de la dette d'un client : prêts, paiements, annulations et
    solde restant (prêts − paiements − annulations)."""
    total_pret = PretClient.objects.filter(client=client).aggregate(total=Sum('montant'))['total'] or 0
    total_versement = VersementClient.objects.filter(client=client).aggregate(total=Sum('montant'))['total'] or 0
    total_annulation = AnnulationDetteClient.objects.filter(client=client).aggregate(total=Sum('montant'))['total'] or 0
    return {
        'total_pret': total_pret,
        'total_versement': total_versement,
        'total_annulation': total_annulation,
        'solde': total_pret - total_versement - total_annulation,
    }


def totaux_dettes_clients():
    """Total des dettes clients de l'entreprise courante, calculé comme la
    situation des clients : somme des soldes (prêts − paiements −
    annulations) des clients existants. Source unique pour la caisse et la
    situation client.

    Les prêts sans client (client supprimé : ses paiements et annulations
    ont été effacés avec lui, mais ses prêts gardés) ne sont pas comptés :
    ils gonflaient la caisse sans apparaître nulle part ailleurs. Leur
    montant est renvoyé à part pour être signalé."""
    def somme(qs):
        return qs.aggregate(total=Sum('montant'))['total'] or 0
    prets = somme(PretClient.objects.filter(client__isnull=False))
    versements = somme(VersementClient.objects.all())
    annulations = somme(AnnulationDetteClient.objects.all())
    orphelins = PretClient.objects.filter(client__isnull=True)
    return {
        'total': prets - versements - annulations,
        'orphelins_montant': somme(orphelins),
        'orphelins_nombre': orphelins.count(),
    }


@login_required
@permission_required('CommercialSoft.view_versementclient')
def imprimer_recu_versement(request, versement_id):
    versement = get_object_or_404(VersementClient, id=versement_id)

    reste = totaux_dette_client(versement.client)['solde']
    if reste < 0:
        reste = 0

    def gnf(n):
        return intcomma(int(n or 0)).replace(",", ".")

    context = {
        'boutique': request.entreprise,
        'versement': versement,
        'client': versement.client.nom,
        'telephone': versement.client.telephone,
        'montant': gnf(versement.montant),
        'date': versement.date,
        'reste': gnf(reste),
        'user': versement.user,
    }
    # PDF (et non page HTML) : la visionneuse propose alors Imprimer et WhatsApp
    return reponse_pdf_en_memoire('CommercialSoft/pdfRecuVersementClient.html', context,
                                  f"recu_versement_{versement.id}.pdf")







# examen Views
@login_required
@permission_required('CommercialSoft.add_versementclient')
def versementClient_list_create(request):
    if request.method == "POST":
        form = VersementClientForm(request.POST)
        if form.is_valid():
            versement= form.save(commit=False)  # Sauvegarder après modification
            versement.user=request.user
            versement.entreprise = request.entreprise
            versement.save()
            messages.success(request, "Versement créée avec succès !")
            return redirect(f"{reverse('commerce_versementClient')}?recu={versement.id}")
        else:
            messages.error(request, "Erreur lors de la création du versement.")
    else:
        form = VersementClientForm()
    
    versementClient = VersementClient.objects.select_related('client').order_by('-date')
    paginated_depense = paginer(request, versementClient)
    
    return render(request, 'CommercialSoft/versementClient.html', {'form': form,'listes': paginated_depense})




from django.utils import timezone
from django.db.models import Sum

@login_required
@permission_required('CommercialSoft.view_client')
def imprimer_situation_client(request, client_id):
    client = Client.objects.get(id=client_id)

    reste = totaux_dette_client(client)['solde']
    if reste < 0:
        reste = 0

    date_impression = timezone.now()

    context = {
        'client': client,
        'reste': reste,
        'date_impression': date_impression,
    }
    return render(request, 'CommercialSoft/pdfSituationRecuClient.html', context)





@login_required
@permission_required('CommercialSoft.change_versementclient')
def versementClient_edit(request, pk):
    versementClient = get_object_or_404(VersementClient, pk=pk)
    if request.method == "POST":
        form = VersementClientForm(request.POST, instance=versementClient)
        if form.is_valid():
            form.save()
            messages.success(request, "Versement mise à jour avec succès!")
            return redirect('commerce_versementClient')
        else:
            messages.error(request, "Erreur lors de la mise à jour du versement.")
    else:
        form = VersementClientForm(instance=versementClient)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


 # Example for Patient Views
@login_required
@permission_required('CommercialSoft.view_versementclient')
def versementClient_list(request):
    liste=Client.objects.all().order_by('nom')
    return render(request, 'CommercialSoft/listeVersementClient.html',{'listes': liste})





def _filtrer_versements_client(data):
    """Versements filtrés par client (vide ou « 0 » = tous) et par dates optionnelles."""
    versements = VersementClient.objects.all()
    clientId = (data.get('idClient') or '').strip()
    dateDebut = data.get('dateDebut')
    dateFin = data.get('dateFin')
    if clientId and clientId != '0':
        versements = versements.filter(client_id=clientId)
    if dateDebut:
        versements = versements.filter(date__gte=dateDebut)
    if dateFin:
        versements = versements.filter(date__lte=dateFin)
    return versements


@login_required
@permission_required('CommercialSoft.view_versementclient')
def recherche_versementClient(request):
    if request.method == "POST":
        versementClients = _filtrer_versements_client(request.POST)

        # Construire une réponse JSON
        patients_data = [
            {
                "id": versement.id,
                "client": versement.client.nom,
                "montant": versement.montant,
                "date":versement.date,
                "typePayement": versement.typePayement,
            }
            for versement in versementClients.select_related('client').order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})
    
    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.delete_versementclient')
def versementClient_delete(request, pk):
    versement = get_object_or_404(VersementClient, pk=pk)
    try:
        versement.delete()
        messages.success(request, "versement supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce versement est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_versementClient')









# examen Views
@user_passes_test(est_admin_ou_gestionnaire)
@login_required
@permission_required('CommercialSoft.add_versementgerant')
def versementGerant_list_create(request):
    if request.method == "POST":
        form = VersementGerantForm(request.POST, utilisateurs=utilisateurs_de_entreprise(request))
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "Versement créée avec succès !")
            return redirect('commerce_versementGerant')
        else:
            messages.error(request, "Erreur lors de la création du versement.")
    else:
        form = VersementGerantForm(utilisateurs=utilisateurs_de_entreprise(request))
    
    versementGerant = VersementGerant.objects.all().order_by('-date')
    paginated_depense = paginer(request, versementGerant)
    
    return render(request, 'CommercialSoft/versementGerant.html', {'form': form,'listes': paginated_depense})



@login_required
@user_passes_test(est_administrateur)
@permission_required('CommercialSoft.change_versementgerant')
def versementGerant_edit(request, pk):
    versementGerant = get_object_or_404(VersementGerant, pk=pk)
    if request.method == "POST":
        form = VersementGerantForm(request.POST, instance=versementGerant, utilisateurs=utilisateurs_de_entreprise(request))
        if form.is_valid():
            form.save()
            messages.success(request, "Versement mise à jour avec succès!")
            return redirect('commerce_versementGerant')
        else:
            messages.error(request, "Erreur lors de la mise à jour du versement.")
    else:
        form = VersementGerantForm(instance=versementGerant, utilisateurs=utilisateurs_de_entreprise(request))
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


 # Example for Patient Views
@login_required
def versementGerant_list(request):
    agent=VersementGerantForm(utilisateurs=utilisateurs_de_entreprise(request))
    return render(request, 'CommercialSoft/listeVersementGerant.html',{'form':agent})





@login_required
@permission_required('CommercialSoft.view_versementgerant')
def recherche_versementGerant(request):
    if request.method == "POST":
        numero = request.POST.get('idGerant', '0').strip()  # Récupérer le numéro envoyé
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")
        if numero and numero != "0":  # Si un numéro est saisi
            user = utilisateur_de_entreprise(request, numero)
            if user is None:
                return JsonResponse({"error": "Utilisateur introuvable"}, status=404)
            versementGerants=VersementGerant.objects.filter(user=user,date__gte=dateDebut, date__lte=dateFin)
        else:  # Sinon, afficher les patients du jour
            versementGerants=VersementGerant.objects.filter(date__gte=dateDebut, date__lte=dateFin)
            
        # Construire une réponse JSON
        patients_data = [
            {
                "id": versement.id,
                "montant": versement.montant,
                "date":versement.date,
                "user": versement.user.first_name +" "+versement.user.last_name,
                "commentaire": versement.commentaire or "",
            }
            for versement in versementGerants.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        # Contrôle du caissier sur la période (et l'agent s'il est choisi) :
        # « à verser » = même calcul que le Bilan (ventes encaissées +
        # paiements clients − dépenses − retours) ; « versé » = versements
        # gérant ; « manque » = différence.
        filtre_bilan = {}
        if dateDebut:
            filtre_bilan["date__gte"] = dateDebut
        if dateFin:
            fin = _borne_fin_journee(dateFin)
            if fin:
                filtre_bilan["date__lt"] = fin
        if numero and numero != "0":
            filtre_bilan["user"] = user
        a_verser = _calculer_totaux_bilan(filtre_bilan)["caisse"]
        verse = versementGerants.aggregate(total=Sum('montant'))['total'] or 0

        return JsonResponse({
            "patients": patients_data,
            "a_verser": a_verser,
            "verse": verse,
            "manque": a_verser - verse,
        })
    
    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@permission_required('CommercialSoft.delete_versementgerant')
def versementGerant_delete(request, pk):
    versement = get_object_or_404(VersementGerant, pk=pk)
    try:
        versement.delete()
        messages.success(request, "versement supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce versement est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_versementGerant')






# examen Views
@login_required
@permission_required('CommercialSoft.add_pretclient')
def pretClient_list_create(request):
    if request.method == "POST":
        form = detteClientForm(request.POST)
        if form.is_valid():
            dette = form.save(commit=False)
            dette.user=request.user
            dette.entreprise = request.entreprise
            dette.save()  # Sauvegarder après modification
            messages.success(request, "pret créée avec succès !")
            return redirect('commerce_pretClient')
        else:
            messages.error(request, "Erreur lors de la création de la pret.")
    else:
        form = detteClientForm()
    
    pret = PretClient.objects.select_related('client').order_by('-date')
    paginated_depense = paginer(request, pret)
    
    return render(request, 'CommercialSoft/pretClient.html', {'form': form,'listes': paginated_depense})



@login_required
@permission_required('CommercialSoft.change_pretclient')
def pretClient_edit(request, pk):
    pret = get_object_or_404(PretClient, pk=pk)
    if request.method == "POST":
        form = detteClientForm(request.POST, instance=pret)
        if form.is_valid():
            form.save()
            messages.success(request, "Pret mise à jour avec succès!")
            return redirect('commerce_pretClient')
        else:
            messages.error(request, "Erreur lors de la mise à jour du pret.")
    else:
        form = detteClientForm(instance=pret)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


 # Example for Patient Views
@login_required
@permission_required('CommercialSoft.view_pretclient')
def pretClient_list(request):
    client=detteClientForm()
    return render(request, 'CommercialSoft/listePretClient.html',{'form':client})


@login_required
def detail_pret_client(request, pk):
    client = get_object_or_404(Client, pk=pk)
    dette=PretClient.objects.filter(client=client)
    payement=VersementClient.objects.filter(client=client)
    annulation=AnnulationDetteClient.objects.filter(client=client).select_related('user')

    # Filtre optionnel par intervalle de dates
    try:
        date_debut = parse_date(request.GET.get('date_debut') or '')
        date_fin = parse_date(request.GET.get('date_fin') or '')
    except ValueError:
        date_debut = date_fin = None
    if date_debut:
        dette = dette.filter(date__gte=date_debut)
        payement = payement.filter(date__gte=date_debut)
        annulation = annulation.filter(date__gte=date_debut)
    if date_fin:
        dette = dette.filter(date__lte=date_fin)
        payement = payement.filter(date__lte=date_fin)
        annulation = annulation.filter(date__lte=date_fin)

    total_dette=dette.aggregate(total=Sum('montant'))['total'] or 0
    total_payement=payement.aggregate(total=Sum('montant'))['total'] or 0
    total_annulation=annulation.aggregate(total=Sum('montant'))['total'] or 0

    solde_actuel = totaux_dette_client(client)['solde']

    return render(request, 'CommercialSoft/detailPretClient.html', {
        'dettes': dette.order_by('-date'),
        'payements': payement.order_by('-date'),
        'annulations': annulation.order_by('-date', '-id'),
        'total_dette': separateur(total_dette),
        'total_payement': separateur(total_payement),
        'total_annulation': separateur(total_annulation),
        'solde': separateur(total_dette - total_payement - total_annulation),
        # Solde réel (toutes dates) : plafond d'une annulation
        'solde_actuel': solde_actuel,
        'solde_actuel_affiche': separateur(solde_actuel),
        'peut_annuler': est_administrateur(request.user),
        'aujourdhui': localdate().isoformat(),
        'client': client,
        'date_debut': date_debut.isoformat() if date_debut else '',
        'date_fin': date_fin.isoformat() if date_fin else '',
    })


@login_required
@user_passes_test(est_administrateur)
@require_POST
def annuler_dette_client(request, pk):
    """Annule une partie de la dette totale d'un client (administrateur seul).
    Le montant ne peut pas dépasser ce que le client doit encore."""
    retour = redirect('commerce_detailClient', pk=pk)
    motif = (request.POST.get('motif') or '').strip()
    try:
        montant = int(request.POST.get('montant') or 0)
    except ValueError:
        montant = 0
    try:
        date_annulation = parse_date(request.POST.get('date') or '') or localdate()
    except ValueError:
        date_annulation = localdate()

    if montant <= 0:
        messages.error(request, "Le montant à annuler doit être supérieur à 0.")
        return retour
    if not motif:
        messages.error(request, "Le motif de l'annulation est obligatoire.")
        return retour

    with transaction.atomic():
        # Verrou sur le client : deux annulations simultanées ne peuvent pas
        # dépasser ensemble la dette restante.
        client = get_object_or_404(Client.objects.select_for_update(), pk=pk)
        solde = totaux_dette_client(client)['solde']
        if montant > solde:
            messages.error(request, f"Impossible d'annuler {separateur(montant)} : le client ne doit que {separateur(max(solde, 0))}.")
            return retour
        AnnulationDetteClient.objects.create(
            entreprise=request.entreprise,
            client=client,
            montant=montant,
            date=date_annulation,
            motif=motif[:200],
            user=request.user,
        )
    messages.success(request, f"Dette annulée de {separateur(montant)}.")
    return retour


@login_required
@user_passes_test(est_administrateur)
@require_POST
def supprimer_annulation_dette_client(request, pk):
    annulation = get_object_or_404(AnnulationDetteClient, pk=pk)
    client_id = annulation.client_id
    annulation.delete()
    messages.success(request, "Annulation supprimée : la dette du client est rétablie.")
    return redirect('commerce_detailClient', pk=client_id)






@login_required
@login_required
@permission_required('CommercialSoft.view_versementfournisseur')
@permission_required('CommercialSoft.view_dettefournisseur')
def detail_pret_fournisseur(request, pk):
    fournisseur = get_object_or_404(Fournisseur, pk=pk)
    dette=DetteFournisseur.objects.filter(fournisseur=fournisseur).select_related('facture')
    payement=VersementFournisseur.objects.filter(fournisseur=fournisseur)

    # Filtre optionnel par intervalle de dates (aucune date = tout afficher)
    try:
        date_debut = parse_date(request.GET.get('date_debut') or '')
        date_fin = parse_date(request.GET.get('date_fin') or '')
    except ValueError:
        date_debut = date_fin = None
    if date_debut:
        dette = dette.filter(date__gte=date_debut)
        payement = payement.filter(date__gte=date_debut)
    if date_fin:
        dette = dette.filter(date__lte=date_fin)
        payement = payement.filter(date__lte=date_fin)

    total_dette=dette.aggregate(total=Sum('montant'))['total'] or 0
    total_payement=payement.aggregate(total=Sum('montant'))['total'] or 0

    return render(request, 'CommercialSoft/detailFournisseur.html', {
        'dettes': dette.order_by('-date', '-id'),
        'payements': payement.order_by('-date', '-id'),
        'total_dette': separateur(total_dette),
        'total_payement': separateur(total_payement),
        'solde': separateur(total_dette - total_payement),
        'four': fournisseur,
        'date_debut': date_debut.isoformat() if date_debut else '',
        'date_fin': date_fin.isoformat() if date_fin else '',
    })





@login_required
def recherche_pretClient(request):
    if request.method == "POST":
        numero = request.POST.get('idClient', '0').strip()  # Récupérer le numéro envoyé
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        filtre = {}

        if dateDebut:
            filtre["date__gte"] = dateDebut
        if dateFin:
            filtre["date__lte"] = dateFin
        if numero:
            client = Client.objects.get(id=numero)
            filtre["client"]=client
        pretClients = PretClient.objects.filter(**filtre).select_related('client', 'user')

        # Construire une réponse JSON
        patients_data = [
            {
                "id": pret.id,
                "client": pret.client.nom if pret.client else "",
                "montant":pret.montant,
                "date": pret.date,
                "dateEcheance":pret.dateEcheance,
                "commentaire":pret.commentaire or "",
                "user": pret.user.first_name+ " "+pret.user.last_name,
            }
            for pret in pretClients.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})
    
    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@permission_required('CommercialSoft.delete_pretclient')
def pretClient_delete(request, pk):
    pret = get_object_or_404(PretClient, pk=pk)
    try:
        pret.delete()
        messages.success(request, "pret supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Cet pret est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_pretClient')







# examen Views
def argent_disponible_patron(entreprise=None):
    """Argent disponible chez le patron (« Espèce/Banque » de la Caisse) :
    solde de départ + ce que les caissiers lui ont versé − décaissements.
    Les réceptions en espèces et les paiements fournisseurs y figurent par
    leur décaissement automatique (supprimable / modifiable) ; l'historique
    importé de l'ancienne application n'a pas de décaissement et ne compte pas."""
    from tenants.managers import get_current_entreprise
    entreprise = entreprise or get_current_entreprise()
    solde_depart = getattr(entreprise, 'solde_depart_tresorerie', 0) or 0

    def somme(qs):
        return qs.aggregate(total=Sum('montant'))['total'] or 0
    versement_gerant = somme(VersementGerant.objects.all())
    decaissements = Decaissement.objects.all()
    decaissement = somme(decaissements)
    return {
        'solde_depart': solde_depart,
        'versement_gerant': versement_gerant,
        'decaissement': decaissement,
        'dont_receptions': somme(decaissements.filter(livraison__isnull=False)),
        'dont_paiements': somme(decaissements.filter(versement_fournisseur__isnull=False)),
        'total': solde_depart + versement_gerant - decaissement,
    }


@superadmin_required
@require_POST
def parametre_tresorerie(request):
    """Le super-administrateur règle le solde de départ de l'argent du patron et
    qui peut supprimer / modifier les décaissements automatiques."""
    entreprise = request.entreprise
    try:
        solde = int(str(request.POST.get('solde_depart') or '0').replace(' ', '').replace('\u202f', ''))
    except ValueError:
        messages.error(request, "Montant invalide.")
        return redirect('caisse')
    modif = request.POST.get('modif_decaissement_auto')
    if modif not in ('superadmin', 'administrateur'):
        modif = 'superadmin'
    if entreprise is None:
        messages.error(request, "Aucune entreprise associée à ce compte.")
    else:
        entreprise.solde_depart_tresorerie = solde
        entreprise.modif_decaissement_auto = modif
        entreprise.save(update_fields=['solde_depart_tresorerie', 'modif_decaissement_auto'])
        messages.success(request, "Réglages de l'argent du patron enregistrés.")
    return redirect('caisse')


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def api_argent_patron(request):
    """Avertissement d'une réception payée en espèces : dit seulement s'il y a
    assez d'espèces pour ce montant, sans donner l'argent du patron."""
    try:
        montant = max(0, int(request.GET.get('montant') or 0))
    except ValueError:
        montant = 0
    return JsonResponse({'success': True, 'suffisant': argent_disponible_patron()['total'] >= montant})


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.add_versementfournisseur')
def versementFournisseur_list_create(request):
    avertissement = None
    if request.method == "POST":
        form = VersementFournisseurForm(request.POST)
        disponible = argent_disponible_patron()['total']
        if (form.is_valid() and form.cleaned_data['montant'] > disponible
                and not request.POST.get('confirmer_malgre_solde')):
            # Pas assez d'argent chez le patron : on prévient avant
            # d'enregistrer ; l'utilisateur peut confirmer quand même.
            avertissement = {
                'disponible': separateur(disponible),
                'apres': separateur(disponible - form.cleaned_data['montant']),
            }
        elif form.is_valid():
            form.instance.entreprise = request.entreprise
            with transaction.atomic():
                versement = form.save()
                from .decaissements_auto import pour_versement
                pour_versement(versement, request.user)
            messages.success(request, "Versement créée avec succès !")
            return redirect('commerce_versementFournisseur')
        else:
            messages.error(request, "Erreur lors de la création du versement.")
    else:
        form = VersementFournisseurForm()
    
    versementFournisseur = VersementFournisseur.objects.all().order_by('-date')
    paginated_depense = paginer(request, versementFournisseur)
    
    return render(request, 'CommercialSoft/versementFournisseur.html', {'form': form,'listes': paginated_depense, 'avertissement': avertissement})



@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_versementfournisseur')
def versementFournisseur_edit(request, pk):
    from . import decaissements_auto as dauto
    versementFournisseur = get_object_or_404(VersementFournisseur, pk=pk)
    a_un_decaissement = dauto.lies_versement(versementFournisseur).exists()
    if request.method == "POST":
        form = VersementFournisseurForm(request.POST, instance=versementFournisseur)
        if form.is_valid():
            versement = form.save()
            if a_un_decaissement and dauto.choix_coche(request, 'maj_decaissement'):
                dauto.mettre_a_jour_versement(versement)
            messages.success(request, "Versement mise à jour avec succès!")
            return redirect('commerce_versementFournisseur')
        else:
            messages.error(request, "Erreur lors de la mise à jour du versement.")
    else:
        form = VersementFournisseurForm(instance=versementFournisseur)
    
    return render(request, 'CommercialSoft/modification.html', {
        'form': form,
        'option_decaissement': "Mettre à jour aussi le décaissement lié (même montant et même date que ce paiement)"
                               if a_un_decaissement else None,
    })





@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.view_versementfournisseur')
def versementFournisseur_list(request):
    fournisseur=VersementFournisseur()
    return render(request, 'CommercialSoft/listeDepense.html',{'form':fournisseur})





@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.view_versementfournisseur')
def recherche_versementFournisseur(request):
    if request.method == "POST":
        numero = request.POST.get('idFournisseur', '0').strip()  # Récupérer le numéro envoyé
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")
        if numero :  # Si un numéro est saisi
            fournisseur = Fournisseur.objects.get(id=numero)
            versementFournisseurs=VersementFournisseur.objects.filter(fournisseur=fournisseur,date__gte=dateDebut, date__lte=dateFin)
        else:  # Sinon, afficher les patients du jour
            versementFournisseurs=VersementFournisseur.objects.filter(date__gte=dateDebut, date__lte=dateFin)
            
        # Construire une réponse JSON
        patients_data = [
            {
                "id": versement.id,
                "montant": versement.montant,
                "date":versement.date,
            }
            for versement in versementFournisseurs.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})
    
    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.delete_versementfournisseur')
def versementFournisseur_delete(request, pk):
    from . import decaissements_auto as dauto
    versement = get_object_or_404(VersementFournisseur, pk=pk)
    lies = dauto.lies_versement(versement)
    if lies.exists() and request.method != 'POST':
        return render(request, 'CommercialSoft/confirmation_decaissement.html', {
            'titre': "Supprimer le paiement fournisseur",
            'message': f"Supprimer le paiement de {separateur(versement.montant)} GNF à {versement.fournisseur.nom} ?",
            'nom_choix': 'supprimer_decaissement',
            'libelle_choix': "Supprimer aussi le décaissement lié",
            'bouton': "Supprimer le paiement", 'retour': reverse('commerce_versementFournisseur'),
        })
    if dauto.choix_coche(request, 'supprimer_decaissement'):
        lies.delete()
    try:
        versement.delete()
        messages.success(request, "versement supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce versement est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_versementFournisseur')







# examen Views
@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.add_dettefournisseur')
def detteFournisseur_list_create(request):
    if request.method == "POST":
        form = DetteFournisseurForm(request.POST)
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "Dette créée avec succès !")
            return redirect('commerce_detteFournisseur')
        else:
            messages.error(request, "Erreur lors de la création de la dette.")
    else:
        form = DetteFournisseurForm()
    
    detteFournisseur = DetteFournisseur.objects.select_related('fournisseur').order_by('-date')
    paginated_depense = paginer(request, detteFournisseur)
    
    return render(request, 'CommercialSoft/detteFournisseur.html', {'form': form,'listes': paginated_depense})



@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_dettefournisseur')
def detteFournisseur_edit(request, pk):
    detteFournisseur = get_object_or_404(DetteFournisseur, pk=pk)
    if request.method == "POST":
        form = DetteFournisseurForm(request.POST, instance=detteFournisseur)
        if form.is_valid():
            form.save()
            messages.success(request, "Dette mise à jour avec succès!")
            return redirect('commerce_detteFournisseur')
        else:
            messages.error(request, "Erreur lors de la mise à jour du versement.")
    else:
        form = DetteFournisseurForm(instance=detteFournisseur)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})







@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.view_dettefournisseur')
def recherche_detteFournisseur(request):
    if request.method == "POST":
        numero = request.POST.get('idFournisseur', '0').strip()  # Récupérer le numéro envoyé
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")
        if numero :  # Si un numéro est saisi
            fournisseur = Fournisseur.objects.get(id=numero)
            detteFournisseurs=DetteFournisseur.objects.filter(fournisseur=fournisseur,date__gte=dateDebut, date__lte=dateFin)
        else:  # Sinon, afficher les patients du jour
            detteFournisseurs=DetteFournisseur.objects.filter(date__gte=dateDebut, date__lte=dateFin)
            
        # Construire une réponse JSON
        patients_data = [
            {
                "id": dette.id,
                "montant": dette.montant,
                "date":dette.date,
            }
            for dette in detteFournisseurs.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})
    
    return JsonResponse({"error": "Requête invalide"}, status=400)






@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.delete_dettefournisseur')
def detteFournisseur_delete(request, pk):
    dette = get_object_or_404(DetteFournisseur, pk=pk)
    try:
        dette.delete()
        messages.success(request, "dette supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce dette est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_detteFournisseur')





# examen Views
@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.add_client')
def client_list_create(request):
    if request.method == "POST":
        form = clientForm(request.POST)
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "Client créée avec succès !")
            return redirect('commerce_client')
        else:
            messages.error(request, "Erreur lors de la création du client.")
    else:
        form = clientForm()
    
    client = Client.objects.all().order_by('nom')
    paginated_depense = paginer(request, client)
    
    return render(request, 'CommercialSoft/client.html', {'form': form,'listes': paginated_depense})



@login_required
@permission_required('CommercialSoft.change_client')
def client_edit(request, pk):
    client = get_object_or_404(Client, pk=pk)
    if request.method == "POST":
        form = clientForm(request.POST, instance=client)
        if form.is_valid():
            form.save()
            messages.success(request, "Client mise à jour avec succès!")
            return redirect('commerce_client')
        else:
            messages.error(request, "Erreur lors de la mise à jour du client.")
    else:
        form = clientForm(instance=client)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})


 # Example for Patient Views
@login_required
@permission_required('CommercialSoft.view_client')
def client_list(request):
    client=clientForm()
    liste=Client.objects.all()
    return render(request, 'CommercialSoft/listeClient.html',{'form':client,'listes':liste})





@login_required
@permission_required('CommercialSoft.view_client')
def recherche_client(request):
    if request.method == "POST":
        numero = request.POST.get('idClient', '0').strip()  # Récupérer le numéro envoyé
        numero=int(numero)
        
        clients = Client.objects.filter(id=numero) if numero else Client.objects.all().order_by('nom')

        # Un seul aller-retour en base pour tous les clients (sous-requêtes
        # corrélées au lieu d'un .aggregate() par ligne dans la boucle Python).
        pret_sq = (PretClient.objects.filter(client=OuterRef('pk'))
                   .order_by().values('client').annotate(total=Sum('montant')).values('total'))
        versement_sq = (VersementClient.objects.filter(client=OuterRef('pk'))
                        .order_by().values('client').annotate(total=Sum('montant')).values('total'))
        annulation_sq = (AnnulationDetteClient.objects.filter(client=OuterRef('pk'))
                         .order_by().values('client').annotate(total=Sum('montant')).values('total'))

        clients = clients.annotate(
            total_pret_calc=Coalesce(Subquery(pret_sq, output_field=BigIntegerField()), 0),
            total_versement_calc=Coalesce(Subquery(versement_sq, output_field=BigIntegerField()), 0),
            total_annulation_calc=Coalesce(Subquery(annulation_sq, output_field=BigIntegerField()), 0),
        )

        # Total calculé sur TOUS les clients concernés (pas seulement les
        # lignes affichées, limitées à MAX_RESULTATS_RECHERCHE) ; même calcul
        # que la caisse.
        if numero:
            client_unique = clients.first()
            total_balance = (client_unique.total_pret_calc - client_unique.total_versement_calc
                             - client_unique.total_annulation_calc) if client_unique else 0
        else:
            total_balance = totaux_dettes_clients()['total']
            clients = clients[:MAX_RESULTATS_RECHERCHE]

        # Construire une réponse JSON
        clients_data = [
            {
                "id": client.id,
                "nom": client.nom,
                "telephone": client.telephone,
                "email": client.email,
                "adresse": client.adresse,
                "matricule": client.matricule,
                "pourcentage": client.pourcentage,
                "detteMaximale": client.detteMaximale,
                "total_pret": client.total_pret_calc,
                "total_versement": client.total_versement_calc,
                "total_annulation": client.total_annulation_calc,
                "balance": client.total_pret_calc - client.total_versement_calc - client.total_annulation_calc,
                "has_account": bool(client.user_id),
            }
            for client in clients
        ]

        return JsonResponse({"clients": clients_data, "total_balance": total_balance})

    return JsonResponse({"error": "Requête invalide"}, status=400)





@user_passes_test(est_admin_ou_gestionnaire)
@login_required
@permission_required('CommercialSoft.delete_client')
def client_delete(request, pk):
    client = get_object_or_404(Client, pk=pk)
    solde = totaux_dette_client(client)['solde']
    if solde != 0:
        messages.error(
            request,
            f"Impossible de supprimer « {client.nom} » : son solde est de {separateur(solde)} GNF. "
            "Il doit être à 0 (dette entièrement payée ou annulée).",
        )
        return redirect('commerce_client')
    try:
        with transaction.atomic():
            # Solde nul : on efface tout son historique de dette (prêts,
            # paiements, annulations). Les prêts ne doivent pas rester sans
            # client, sinon ils réapparaîtraient comme dette non rattachée.
            client.prets.all().delete()
            client.versements.all().delete()
            client.annulations.all().delete()
            client.delete()
        messages.success(request, "client supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce client est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_client')


@login_required
@permission_required('CommercialSoft.add_client')
def api_creer_client(request):
    if request.method != "POST":
        return JsonResponse({"erreur": "Méthode non autorisée"}, status=405)
    try:
        data = json.loads(request.body)
        nom = data.get("nom", "").strip()
        telephone = data.get("telephone", "").strip()
        if not nom:
            return JsonResponse({"erreur": "Le nom est obligatoire"}, status=400)
        if Client.objects.filter(nom__iexact=nom).exists():
            return JsonResponse({"erreur": f"Un client nommé « {nom} » existe déjà"}, status=400)
        societe = Societe.objects.first()
        client = Client.objects.create(
            nom=nom,
            telephone=telephone or None,
            societe=societe,
            pourcentage=0,
            detteMaximale=0,
        )
        return JsonResponse({"id": client.id, "nom": client.nom})
    except Exception as e:
        return JsonResponse({"erreur": str(e)}, status=500)







# examen Views
@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.add_societe')
def societe_list_create(request):
    if request.method == "POST":
        form = societeForm(request.POST)
        if form.is_valid():
            form.instance.entreprise = request.entreprise
            form.save()  # Sauvegarder après modification
            messages.success(request, "societe créée avec succès !")
            return redirect('commerce_societe')
        else:
            messages.error(request, "Erreur lors de la création de la societe.")
    else:
        form = societeForm()
    
    societe = Societe.objects.all().order_by('nom')
    paginated_depense = paginer(request, societe)
    
    return render(request, 'CommercialSoft/societe.html', {'form': form,'listes': paginated_depense})



@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_societe')
def societe_edit(request, pk):
    societe = get_object_or_404(Societe, pk=pk)
    if request.method == "POST":
        form = societeForm(request.POST, instance=societe)
        if form.is_valid():
            form.save()
            messages.success(request, "Societe mise à jour avec succès!")
            return redirect('commerce_societe')
        else:
            messages.error(request, "Erreur lors de la mise à jour de la societe.")
    else:
        form = societeForm(instance=societe)
    
    return render(request, 'CommercialSoft/modification.html', {'form': form})





@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.delete_societe')
def societe_delete(request, pk):
    societe = get_object_or_404(Societe, pk=pk)
    try:
        societe.delete()
        messages.success(request, "societe supprimée avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce societe est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('commerce_societe')




@login_required
def bilan(request):
    users = utilisateurs_de_entreprise(request)
    return render(request, 'CommercialSoft/bilan.html',{'users':users})




def _construire_filtre_bilan(request):
    """Construit le filtre dynamique (date/user) commun à recherche_bilan et
    pdf_etat_bilan. Retourne (filtre, erreur) ; erreur est une JsonResponse à
    renvoyer telle quelle si l'utilisateur demandé n'existe pas."""
    idUser = request.POST.get('idUser')
    dateDebut = request.POST.get("dateDebut")
    dateFin = request.POST.get("dateFin")

    filtre = {}
    if dateDebut:
        filtre["date__gte"] = dateDebut
    if dateFin:
        fin = _borne_fin_journee(dateFin)
        if fin:
            filtre["date__lt"] = fin

    if idUser and idUser != "0":
        user = utilisateur_de_entreprise(request, idUser)
        if user is None:
            return filtre, JsonResponse({"error": "Utilisateur introuvable"}, status=404)
        filtre["user"] = user

    return filtre, None


def _calculer_totaux_bilan(filtre):
    """Calcule les totaux du bilan (vente nette, prêts, dépenses, retours,
    caisse) pour un filtre donné. Un seul aggregate() pour montant+remise
    au lieu de deux allers-retours séparés sur le même queryset."""
    pretReclamer = VersementClient.objects.filter(**filtre)
    depense = Depense.objects.filter(**filtre)
    retour = Retour.objects.filter(**filtre)
    ventes = Commande.objects.filter(**filtre)
    pret = PretClient.objects.filter(**filtre)

    totaux_vente = ventes.aggregate(montant=Sum('montant'), remise=Sum('remise'))
    total_montant = totaux_vente['montant'] or 0
    total_remise = totaux_vente['remise'] or 0
    total_net_vente = total_montant - total_remise

    total_pretReclamer = pretReclamer.aggregate(total=Sum('montant'))['total'] or 0
    total_pret = pret.aggregate(total=Sum('montant'))['total'] or 0
    total_depense = depense.aggregate(total=Sum(F('quantite') * F('prix')))['total'] or 0
    total_retour = retour.aggregate(total=Sum(F('quantite') * F('prix')))['total'] or 0

    # Argent encaissé par le caissier. Une vente à crédit enregistre l'avance
    # éventuelle comme paiement client (VersementClient) et seulement le reste
    # comme prêt : on retire donc toute la vente à crédit des ventes
    # encaissées, l'avance étant déjà comptée dans les paiements clients
    # (avant : « ventes − prêts + paiements » comptait l'avance deux fois).
    # Les prêts saisis hors vente restent déduits comme avant.
    totaux_credit = ventes.filter(typePayement='Pret').aggregate(montant=Sum('montant'), remise=Sum('remise'))
    total_vente_credit = (totaux_credit['montant'] or 0) - (totaux_credit['remise'] or 0)
    total_pret_hors_vente = pret.filter(commande__isnull=True).aggregate(total=Sum('montant'))['total'] or 0

    caisse = (total_net_vente - total_vente_credit) + total_pretReclamer - total_pret_hors_vente - total_depense - total_retour

    return {
        "totalVente": total_net_vente,
        "totalPretReclame": total_pretReclamer,
        "totalPret": total_pret,
        "totalDepense": total_depense,
        "totalRetour": total_retour,
        "caisse": caisse,
    }


@login_required
def recherche_bilan(request):
    if request.method == "POST":
        filtre, erreur = _construire_filtre_bilan(request)
        if erreur:
            return erreur

        return JsonResponse(_calculer_totaux_bilan(filtre))

    return JsonResponse({"error": "Requête invalide"}, status=400)







 # Example for Patient Views
@login_required
@user_passes_test(est_administrateur)
def situation_boutique(request):
    categories = Categorie.objects.order_by('nom')
    return render(request, 'CommercialSoft/situationBoutique.html', {'categories': categories})




@user_passes_test(est_administrateur)
@login_required
def recherche_situation_boutique(request):
    if request.method == "POST":
        typePrix = request.POST.get('typePrix')

        # Mapping des types de prix aux attributs correspondants
        prix_mapping = {
            "achat": "prixAchat",
            "enGros": "prixEnGros",  # Correction ici
            "detail": "prixDetail"
        }

        # Vérification de la validité du typePrix
        if typePrix not in prix_mapping:
            return JsonResponse({"error": "Type de prix invalide"}, status=400)

        idCategorie = request.POST.get('idCategorie')

        # Récupération des produits
        produits = Produit.objects.all().order_by('libelle')
        if idCategorie:
            produits = produits.filter(categorie_id=idCategorie)
        produits = produits[:MAX_RESULTATS_RECHERCHE]

        # Construction des données de réponse
        clients_data = [
            {
                "id": produit.id,
                "libelle": produit.libelle,
                "quantite": produit.quantite,
                "prix": getattr(produit, prix_mapping[typePrix]),  # Accès dynamique à l'attribut
                "montant": produit.quantite * getattr(produit, prix_mapping[typePrix]),
                "montantAchat":produit.quantite*produit.prixAchat,
            }
            for produit in produits
        ]

        return JsonResponse({"clients": clients_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)





 # Example for Patient Views
@login_required
@user_passes_test(est_administrateur)
def benefice_sur_vente(request):
    return render(request, 'CommercialSoft/beneficeSurVente.html')



 # Example for Patient Views
@user_passes_test(est_administrateur)
@login_required
def vente_par_pourcentage(request):
    return render(request, 'CommercialSoft/venteParPourcentage.html')


@login_required
@permission_required('CommercialSoft.view_commande')
def client_special_recherche(request):
    return render(request, 'CommercialSoft/clientSpecial.html')


def _recap_et_achats_produits_speciaux(lignes_qs):
    """Construit la liste des achats (triee du plus recent au plus ancien) et le
    recapitulatif par produit a partir d'un queryset de CommandeProduit."""
    achats = []
    recap = {}
    for ligne in lignes_qs:
        nom_produit = ligne.produit.libelle if ligne.produit else "inconnu"
        achats.append({
            "commande_id": ligne.commande.id,
            "date": timezone.localtime(ligne.commande.date).strftime("%d-%m-%Y %H-%M"),
            "produit": nom_produit,
            "quantite": ligne.quantite,
            "prix": ligne.prix,
            "montant": ligne.prix * ligne.quantite,
        })
        recap.setdefault(nom_produit, {"nombreAchats": 0, "quantiteTotale": 0})
        recap[nom_produit]["nombreAchats"] += 1
        recap[nom_produit]["quantiteTotale"] += ligne.quantite

    recap_liste = [
        {"produit": produit, "nombreAchats": donnees["nombreAchats"], "quantiteTotale": donnees["quantiteTotale"]}
        for produit, donnees in recap.items()
    ]
    return achats, recap_liste


@login_required
@permission_required('CommercialSoft.view_commande')
def recherche_client_special(request):
    if request.method != "POST":
        return JsonResponse({"error": "Requête invalide"}, status=400)

    terme = request.POST.get('recherche', '').strip()

    if not terme:
        # Recherche vide : vue globale (tous les clients), sans infos personnelles
        lignes = (
            CommandeProduit.objects.filter(produit__special=True)
            .select_related('produit', 'commande')
            .order_by('-commande__date')
        )
        achats, recap_liste = _recap_et_achats_produits_speciaux(lignes)
        return JsonResponse({
            "global": True,
            "nombreAchats": len(achats),
            "recap": recap_liste,
            "achats": achats,
        })

    clients = ClientSpecial.objects.filter(
        Q(nom__icontains=terme) | Q(prenom__icontains=terme) | Q(telephone__icontains=terme)
    ).order_by('nom')

    resultats = [
        {
            "id": client.id,
            "nom": client.nom,
            "prenom": client.prenom or "",
            "telephone": client.telephone,
            "nombreAchats": CommandeProduit.objects.filter(commande__clientSpecial=client, produit__special=True).count(),
        }
        for client in clients
    ]

    return JsonResponse({"global": False, "clients": resultats})


@login_required
@permission_required('CommercialSoft.view_commande')
def detail_client_special(request):
    client_id = request.GET.get('id')
    client = ClientSpecial.objects.filter(id=client_id).first()
    if not client:
        return JsonResponse({"error": "Client introuvable"}, status=404)

    lignes = (
        CommandeProduit.objects.filter(commande__clientSpecial=client, produit__special=True)
        .select_related('produit', 'commande')
        .order_by('-commande__date')
    )
    achats, recap_liste = _recap_et_achats_produits_speciaux(lignes)

    return JsonResponse({
        "client": {
            "nom": client.nom,
            "prenom": client.prenom or "",
            "telephone": client.telephone,
        },
        "nombreAchats": len(achats),
        "recap": recap_liste,
        "achats": achats,
    })





@login_required
@user_passes_test(est_administrateur)
def recherche_benefice_sur_vente(request):
    if request.method == "POST":
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        # Commande.date est un DateTimeField : dateFin est repoussé au
        # lendemain pour inclure toute la journée de fin, sinon les ventes
        # faites après minuit du jour de fin sont exclues
        filtre_dates = {}
        if dateDebut:
            filtre_dates["date__gte"] = dateDebut
        fin = _borne_fin_journee(dateFin)
        if fin:
            filtre_dates["date__lt"] = fin
        commandes = Commande.objects.filter(**filtre_dates)

        # Construire une réponse JSON
        patients_data = [
            {
                "id": commande.id,
                "montantAchat": commande.montantAchat,
                "montantVente":commande.montant,
                "remise": commande.remise,
                "net":commande.montant-commande.remise,
                "benefice": commande.montant-commande.montantAchat-commande.remise,
            }
            for commande in commandes.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)








@login_required
@user_passes_test(est_administrateur)
def recherche_pourcentage_sur_vente(request):
    if request.method == "POST":
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")
        type = request.POST.get("type")

        # Commande.date est un DateTimeField : dateFin est repoussé au
        # lendemain pour inclure toute la journée de fin, sinon les ventes
        # faites après minuit du jour de fin sont exclues
        filtre_dates = {"typeVente": type}
        if dateDebut:
            filtre_dates["date__gte"] = dateDebut
        fin = _borne_fin_journee(dateFin)
        if fin:
            filtre_dates["date__lt"] = fin
        commandes = Commande.objects.filter(**filtre_dates)

        # Construire une réponse JSON
        patients_data = [
            {
                "id": commande.id,
                "montantAchat": commande.montantAchat,
                "montantVente":commande.montant,
                "remise": commande.remise,
                "net":commande.montant-commande.remise,
                "benefice": commande.montant-commande.montantAchat-commande.remise,
            }
            for commande in commandes.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"patients": patients_data})
    
    return JsonResponse({"error": "Requête invalide"}, status=400)








#************************************** Etat **************************************************

from io import BytesIO
from django.template.loader import get_template
from django.conf import settings
from xhtml2pdf import pisa
from django.http import HttpResponse, JsonResponse
import os

def pdf_link_callback(uri, rel):
    """Resout les URLs /static/ et /media/ (ex: logo d'entreprise) en chemins
    absolus sur le disque, seule facon pour xhtml2pdf d'embarquer ces images
    dans le PDF genere."""
    if uri.startswith(settings.MEDIA_URL):
        path = os.path.join(settings.MEDIA_ROOT, uri.replace(settings.MEDIA_URL, "", 1))
    elif uri.startswith(settings.STATIC_URL):
        path = os.path.join(settings.STATIC_ROOT, uri.replace(settings.STATIC_URL, "", 1))
        if not os.path.isfile(path):
            for static_dir in settings.STATICFILES_DIRS:
                candidat = os.path.join(static_dir, uri.replace(settings.STATIC_URL, "", 1))
                if os.path.isfile(candidat):
                    path = candidat
                    break
    else:
        return uri
    return path

def convert_html_to_pdf(source_html, output_filename):
    # Ouvre le fichier de destination pour écrire le PDF
    with open(output_filename, "w+b") as result_file:
        # Crée le PDF à partir du contenu HTML
        pisa_status = pisa.CreatePDF(source_html, dest=result_file, link_callback=pdf_link_callback)

    return pisa_status.err

def reponse_pdf_en_memoire(template_name, context, filename):
    """PDF fabriqué en mémoire (et non dans un fichier au nom fixe, que deux
    impressions simultanées se disputaient : un caissier pouvait recevoir le
    ticket d'un autre)."""
    tampon = BytesIO()
    pisa.CreatePDF(get_template(template_name).render(context), dest=tampon, link_callback=pdf_link_callback)
    response = HttpResponse(tampon.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


def situation_credit_vente(commande):
    """Vente à crédit : (True, avance payée à la vente, reste à payer) ; sinon (False, 0, 0).
    Le reste est le prêt créé par la vente ; l'avance, le net moins ce reste."""
    if getattr(commande, 'typePayement', None) != 'Pret':
        return False, 0, 0
    net = max(0, (commande.montant or 0) - (commande.remise or 0))
    reste = PretClient.objects.filter(commande=commande).aggregate(t=Sum('montant'))['t'] or 0
    return True, max(0, net - reste), reste


def generate_pdf_from_template(template_name, context, output_filename):
    # Charge le fichier HTML à partir du répertoire templates
    template = get_template(template_name)
    html_content = template.render(context)

    # Appel de la fonction pour générer le PDF
    return convert_html_to_pdf(html_content, output_filename)

# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_commande')
def recu(request, pk):
    if pk is None:
        return render(request, 'commerce/baseVente.html', {"message": "Pas d'ID fourni"})
    # Données contextuelles pour le template HTML (vous pouvez ajuster cela)
    commande=get_object_or_404(Commande,id=pk)
    produits=CommandeProduit.objects.filter(commande=commande)
    total=0
    for produit in produits:
        produit.montant = produit.prix * produit.quantite
        total+=produit.montant
    total_formatte = intcomma(total).replace(",", ".")
    net=total-commande.remise 
    net_formatte = intcomma(net).replace(",", ".")
    infoBoutique=request.entreprise
    est_pret, verse, reste = situation_credit_vente(commande)
    # Vente sans client (comptant) : nom / téléphone saisis au moment d'imprimer
    nom_libre = (request.GET.get('nom') or '').strip()[:100]
    tel_libre = (request.GET.get('tel') or '').strip()[:30]
    client_libre = (nom_libre + (f" ({tel_libre})" if tel_libre else "")).strip() if not commande.client_id else ""
    context = {'listes': produits,'total':total_formatte,'net':net_formatte,'remise':commande.remise,'boutique':infoBoutique,'commande':commande,
               'client_libre': client_libre or tel_libre,
               'est_pret': est_pret, 'montant_verse': intcomma(verse).replace(",", "."), 'montant_restant': intcomma(reste).replace(",", ".")}
    
    # Chemin vers le fichier HTML dans le répertoire templates
    template_name = 'CommercialSoft/recuVente.html'  # Chemin relatif à partir du répertoire templates
    output_filename = 'facture.pdf'  # Nom du fichier PDF généré
    
    return reponse_pdf_en_memoire(template_name, context, output_filename)
    





import json
from django.shortcuts import render
from django.contrib.humanize.templatetags.humanize import intcomma
from datetime import date

from CommercialSoft.models import Client  # ✅ importer en haut

@login_required
@permission_required('CommercialSoft.view_commande')
def recu_offline(request):
    if request.method != "POST":
        return HttpResponse("Méthode non autorisée", status=405)

    try:
        raw_data = request.POST.get("jsonData", "{}")
        data = json.loads(raw_data)

        # Construire produits + totaux
        produits = []
        total = 0
        for item in data.get("lignes", []):
            prix = int(str(item.get("prix", 0)).replace(" ", ""))
            quantite = int(item.get("quantite", 0))
            montant = prix * quantite
            produits.append({
                "produit": {"libelle": item.get("nom", "")},
                "quantite": quantite,
                "prix": prix,
                "montant": montant
            })
            total += montant

        remise = int(str(data.get("remise", 0)).replace(" ", "")) if data.get("remise") else 0
        net = total - remise
        total_formatte = intcomma(total).replace(",", ".")
        net_formatte = intcomma(net).replace(",", ".")

        commande = {
            "id": "_____",
            "date": data.get("date", str(date.today())),
            "client": None
        }

        client_id = data.get("client")
        if client_id:
            from CommercialSoft.models import Client
            try:
                commande["client"] = Client.objects.get(id=client_id)
            except Client.DoesNotExist:
                commande["client"] = f"Client #{client_id}"
        if not commande["client"] and data.get("nomClientSimple"):
            commande["client"] = data["nomClientSimple"] + (f" ({data['telClient']})" if data.get("telClient") else "")

        infoBoutique = request.entreprise

        est_pret = data.get("typePayement") == "Pret"
        try:
            verse = min(max(int(str(data.get("montantVerse") or 0).replace(" ", "")), 0), max(net, 0))
        except ValueError:
            verse = 0
        context = {
            "listes": produits,
            "total": total_formatte,
            "net": net_formatte,
            "remise": remise,
            "boutique": infoBoutique,
            "commande": commande,
            "est_pret": est_pret,
            "montant_verse": intcomma(verse).replace(",", "."),
            "montant_restant": intcomma(max(net - verse, 0)).replace(",", "."),
        }

        template_name = 'CommercialSoft/recuVente.html'
        output_filename = 'recu_offline.pdf'

        return reponse_pdf_en_memoire(template_name, context, output_filename)

    except Exception as e:
        return HttpResponse(f"Erreur lors de la génération du reçu : {str(e)}", status=400)









def generate_pdf_response_vrais(template_src, context_dict):
    try:
        print("Chargement du template...")
        template = get_template(template_src)
    except Exception as e:
        print(f"Erreur de chargement du template : {e}")
        return HttpResponse(f"Erreur de chargement du template : {e}", status=500)

    try:
        print("Rendu du HTML avec le contexte...")
        html = template.render(context_dict)
        print("HTML rendu avec succès.")
    except Exception as e:
        print(f"Erreur lors du rendu du template : {e}")
        traceback.print_exc()
        return HttpResponse(f"Erreur dans le template : {e}", status=500)

    result = BytesIO()
    try:
        pdf = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), result, link_callback=pdf_link_callback)
        if not pdf.err:
            print("PDF généré avec succès.")
            response = HttpResponse(result.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = 'inline; filename="produit_disponible.pdf"'
            return response
        else:
            print("Erreur pisa : PDF non généré")
            return HttpResponse("Erreur lors de la génération du PDF", status=500)
    except Exception as e:
        print(f"Erreur de génération PDF : {e}")
        traceback.print_exc()
        return HttpResponse(f"Erreur lors de la conversion en PDF : {e}", status=500)





# -------------------------- Vue PDF des produits disponibles -----------------------
@login_required
@permission_required('CommercialSoft.view_produit')
def pdf_Produit_disponible(request):
    if request.method == "POST":
        categorieId = request.POST.get('idCategorie')
        produitId = request.POST.get("produitId")

        produits = Produit.objects.all()

        # Filtrer par catégorie si valide
        if categorieId:
            try:
                produits = produits.filter(categorie__id=int(categorieId))
            except (ValueError, Categorie.DoesNotExist):
                return JsonResponse({"error": "Catégorie invalide ou introuvable"}, status=400)

        # Filtrer par produit si valide
        if produitId:
            try:
                produits = produits.filter(id=int(produitId))
            except (ValueError, Produit.DoesNotExist):
                return JsonResponse({"error": "Produit invalide ou introuvable"}, status=400)

        # Construire les données
        produits_data = [
            {
                "id": produit.id,
                "code": produit.codebare,
                "libelle": produit.libelle,
                "quantite": produit.quantite,
                "prixAchat": produit.prixAchat,
                "prixDetail": produit.prixDetail,
                "prixEnGros": produit.prixEnGros,
                "peremption": produit.datePeremption.strftime("%Y-%m-%d") if produit.datePeremption else None,
                "seuil": produit.seuil,
            }
            for produit in produits
        ]

        
        infoBoutique=request.entreprise
        context = {'listes': produits_data,'boutique':infoBoutique}
        return generate_pdf_response_vrais("CommercialSoft/pdfProduitDisponible.html", context)

    return HttpResponse("Méthode non autorisée", status=405)






# Lignes par tableau dans les PDF longs : xhtml2pdf est très lent sur un seul
# tableau de milliers de lignes, rapide sur une suite de petits tableaux.
LIGNES_PAR_BLOC_PDF = 50


# -------------------------- Vue PDF des produits disponibles -----------------------
@login_required
@permission_required('CommercialSoft.view_produit')
def pdf_inventaire(request):
    if request.method == "POST":
        categorieId = request.POST.get('idCategorie')
        produitId = request.POST.get("produitId")

        produits = Produit.objects.all()

        # Filtrer par catégorie si valide
        if categorieId and categorieId != "0":
            try:
                produits = produits.filter(categorie__id=int(categorieId))
            except (ValueError, Categorie.DoesNotExist):
                return JsonResponse({"error": "Catégorie invalide ou introuvable"}, status=400)

        # Filtrer par produit si valide
        if produitId and produitId != "0":
            try:
                produits = produits.filter(id=int(produitId))
            except (ValueError, Produit.DoesNotExist):
                return JsonResponse({"error": "Produit invalide ou introuvable"}, status=400)

        # Construire les données
        produits_data = list(produits.order_by('libelle').values('id', 'codebare', 'libelle', 'quantite'))

        infoBoutique=request.entreprise
        context = {
            'listes': produits_data,
            'blocs': [produits_data[i:i + LIGNES_PAR_BLOC_PDF] for i in range(0, len(produits_data), LIGNES_PAR_BLOC_PDF)],
            'boutique': infoBoutique,
        }
        return generate_pdf_response_vrais("CommercialSoft/pdfInventaire.html", context)

    return HttpResponse("Méthode non autorisée", status=405)












    


#--------------------------liste des produits livrer -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_livraisonproduit')
def pdf_Produit_livrer(request):
    if request.method =="POST":
        livraisonId= request.POST.get('idLivraison')

        livraison=Livraison.objects.get(id=livraisonId)
        produits=LivraisonProduit.objects.filter(livraison=livraison)
        # Construire la réponse JSON
        montant=0
        produits_data = [
            {
                "code": produit.id,
                "libelle": produit.produit.libelle,
                "quantite": produit.quantite,
                "prixAchat": produit.prix,
                "montant": produit.quantite*produit.prix,
            }
            for produit in produits
        ]

        montant = sum(produit["montant"] for produit in produits_data)
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montant_formate = "{:,.0f}".format(montant).replace(",", " ")

        
        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montant': montant_formate,'boutique':infoBoutique}
        return generate_pdf_response_vrais("CommercialSoft/pdfProduitLivrer.html", context)

    return HttpResponse("Méthode non autorisée", status=405)




#--------------------------liste des produits livrer -----------------------
# Exemple d'utilisation
from django.views.decorators.csrf import csrf_exempt

@login_required
@permission_required('CommercialSoft.view_depense')
def pdf_etat_depense(request):
    if request.method == "POST":
        try:
            dateDebut = request.POST.get('dateDebut')
            dateFin = request.POST.get('dateFin')
            categorie_id = request.POST.get('idCategorie')

            depenses = Depense.objects.filter(date__gte=dateDebut, date__lte=dateFin)


            if categorie_id:
                try:
                    categorie = Categorie_Depense.objects.get(id=categorie_id)
                    depenses = depenses.filter(categorie=categorie)
                except Categorie_Depense.DoesNotExist:
                    return JsonResponse({"error": "Catégorie invalide ou introuvable"}, status=404)
                
            produits_data = []
            for depense in depenses:
                montant = (depense.quantite or 0) * (depense.prix or 0)
                produits_data.append({
                    "code": depense.id,
                    "intitule": depense.intitule,
                    "quantite": depense.quantite,
                    "prix": depense.prix,
                    "date": depense.date,
                    "categorie": depense.categorie,
                    "montant": montant,
                })

            montant_total = sum(p["montant"] for p in produits_data)
            montant_formate = "{:,.0f}".format(montant_total).replace(",", " ")

            infoBoutique = request.entreprise

            context = {
                'listes': produits_data,
                'montant': montant_formate,
                'boutique': infoBoutique
            }

            return generate_pdf_response_vrais("CommercialSoft/pdfEtatDepense.html", context)

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)

    return HttpResponse("Méthode non autorisée", status=405)








@login_required
@permission_required('CommercialSoft.view_commande')
def pdf_etat_detail_vente(request):
    if request.method == "POST":
        try:
            idUser = request.POST.get('idUser')
            dateDebut = request.POST.get("dateDebut")
            dateFin = request.POST.get("dateFin")


            filtre = {}

            if dateDebut:
                filtre["date__gte"] = dateDebut
            if dateFin:
                fin = _borne_fin_journee(dateFin)
                if fin:
                    filtre["date__lt"] = fin

            if idUser and idUser != "0":
                user = utilisateur_de_entreprise(request, idUser)
                if user is None:
                    return JsonResponse({"error": "Utilisateur introuvable"}, status=404)
                filtre["user"] = user

            commandes = Commande.objects.filter(**filtre).order_by("id")
            produits_data = []

            for commande in commandes:
                commandesP = CommandeProduit.objects.filter(commande=commande).order_by('id')
                for commandeP in commandesP:
                    produits_data.append({
                        "id": commandeP.id,
                        "produit": commandeP.produit.libelle if commandeP.produit else "inconnu",
                        "quantite": commandeP.quantite,
                        "prix" : commandeP.prix,
                        "date" : commandeP.date,
                        "montant" : commandeP.prix*commandeP.quantite,
                    })

            montant_total = sum(p["montant"] for p in produits_data)
            montant_formate = "{:,.0f}".format(montant_total).replace(",", " ")

            infoBoutique = request.entreprise

            context = {
                'listes': produits_data,
                'montant': montant_formate,
                'boutique': infoBoutique
            }

            return generate_pdf_response_vrais("CommercialSoft/pdfEtatDetailVente.html", context)

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)

    return HttpResponse("Méthode non autorisée", status=405)



#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_versementclient')
def pdf_etat_versementClient(request):
    if request.method =="POST":
        versements = _filtrer_versements_client(request.POST).select_related('client', 'user').order_by('-date')

        # Construire la réponse JSON
        montant=0
        produits_data = [
            {
                "code": versement.id,
                "client": versement.client.nom,
                "montant": versement.montant,
                "date": versement.date,
                "typePayement": versement.typePayement,
                "user": versement.user.first_name +" "+ versement.user.last_name,
            }
            for versement in versements
        ]

        montant = sum(versement["montant"] for versement in produits_data)
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montant_formate = "{:,.0f}".format(montant).replace(",", " ")

        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montant': montant_formate,'boutique':infoBoutique}
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatVersementClient.html", context)

    return HttpResponse("Méthode non autorisée", status=405)






#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_versementfournisseur')
def pdf_etat_versementFournisseur(request):
    if request.method =="POST":
        dateDebut= request.POST.get('dateDebut')
        dateFin= request.POST.get('dateFin')
        fournisseurId= request.POST.get('idFournisseur')

        versements=VersementFournisseur.objects.filter(date__gte=dateDebut, date__lte=dateFin)

        # Filtrer par catégorie si elle est fournie
        if fournisseurId:
            try:
                fournisseur = Fournisseur.objects.get(id=fournisseurId)
                versements=VersementFournisseur.objects.filter(fournisseur=fournisseur,date__gte=dateDebut, date__lte=dateFin)
            except VersementFournisseur.DoesNotExist:
                return JsonResponse({"error": "fournisseur introuvable"}, status=404)

        # Construire la réponse JSON
        montant=0
        produits_data = [
            {
                "code": versement.id,
                "montant": versement.montant,
                "date": versement.date,
            }
            for versement in versements
        ]

        montant = sum(versement["montant"] for versement in produits_data)
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montant_formate = "{:,.0f}".format(montant).replace(",", " ")

        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montant': montant_formate,'boutique':infoBoutique}
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatVersementFournisseur.html", context)

    return HttpResponse("Méthode non autorisée", status=405)





#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_client')
def pdf_etat_client(request):
    if request.method =="POST":
        societeId= request.POST.get('idSociete')

        clients=Client.objects.filter()

        # Filtrer par catégorie si elle est fournie
        if societeId:
            try:
                societe = Societe.objects.get(id=societeId)
                clients=Client.objects.filter(societe=societe)
            except Client.DoesNotExist:
                return JsonResponse({"error": "Client introuvable"}, status=404)

        # Construire la réponse JSON
        montant=0
        produits_data = [
            {
                "code": client.id,
                "nom": client.nom,
                "telephone": client.telephone,
                "adresse": client.adresse,
                "email": client.email,
                "matricule":client.matricule,
                "pourcentage":client.pourcentage,
                "detteMaximale":client.detteMaximale,
            }
            for client in clients
        ]

        montant = sum(client["montant"] for client in produits_data)
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montant_formate = "{:,.0f}".format(montant).replace(",", " ")

        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montant': montant_formate,'boutique':infoBoutique}
          
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatClient.html", context)

    return HttpResponse("Méthode non autorisée", status=405)




#--------------------------liste des Versement des client -----------------------
@login_required
@permission_required('CommercialSoft.view_client')
def pdf_etat_situation_client(request):
    if request.method == "POST":
        id_client_str = request.POST.get('idClient')

        if id_client_str and id_client_str != '0':  # Si un ID spécifique est fourni et différent de '0'
            try:
                id_client = int(id_client_str)
                clients = Client.objects.filter(id=id_client)

                if not clients.exists():
                    return JsonResponse({"error": "Client introuvable"}, status=404)

            except ValueError:
                return JsonResponse({"error": "ID du client invalide"}, status=400)
        else:
            clients = Client.objects.all()  # Si '0' ou rien => tous les clients

        # Reste du traitement…
        produits_data = []
        for client in clients:
            totaux = totaux_dette_client(client)
            total_pret = totaux['total_pret']
            total_versement = totaux['total_versement']
            total_annulation = totaux['total_annulation']
            balance = totaux['solde']

            produits_data.append({
                "id": client.id,
                "nom": client.nom,
                "telephone": client.telephone,
                "email": client.email,
                "adresse": client.adresse,
                "matricule": client.matricule,
                "pourcentage": client.pourcentage,
                "detteMaximale": client.detteMaximale,
                "total_pret": total_pret,
                "total_versement": total_versement,
                "total_annulation": total_annulation,
                "balance": balance,
            })

        # Totaux globaux
        montant_pret = sum(c["total_pret"] for c in produits_data)
        montant_versement = sum(c["total_versement"] for c in produits_data)
        montant_annulation = sum(c["total_annulation"] for c in produits_data)
        balance_total = sum(c["balance"] for c in produits_data)

        # Format
        def formater(montant):
            return "{:,.0f}".format(montant).replace(",", " ")

        infoBoutique = request.entreprise
        context = {
            'listes': produits_data,
            'montantPret': formater(montant_pret),
            'montantVersement': formater(montant_versement),
            'montantAnnulation': formater(montant_annulation),
            'balance': formater(balance_total),
            'boutique': infoBoutique,
        }

        return generate_pdf_response_vrais("CommercialSoft/pdfEtatSituationClient.html", context)

    return HttpResponse("Méthode non autorisée", status=405)





@login_required
@permission_required('CommercialSoft.view_client')
def get_reste_client(request, id):
    totaux = totaux_dette_client(id)

    return JsonResponse({
        'total_pret': totaux['total_pret'],
        'total_versement': totaux['total_versement'],
        'total_annulation': totaux['total_annulation'],
        'balance': totaux['solde'],
    })







#--------------------------liste des Versement des fournisseur -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_fournisseur')
def pdf_etat_situation_fournisseur(request):
    if request.method =="POST":
        fournisseurId= request.POST.get('idFournisseur')
        fournisseurId=int(fournisseurId)
        
        fournisseurs=Fournisseur.objects.filter()

        # Filtrer par catégorie si elle est fournie
        if fournisseurId:
            try:
                fournisseurs = Fournisseur.objects.filter(id=fournisseurId)
            except Fournisseur.DoesNotExist:
                return JsonResponse({"error": "fournisseur introuvable"}, status=404)

        # Construire la réponse JSON
        montantPret=0
        montantVersement=0
        balance=0
        produits_data = [
            {
                "id": fournisseur.id,
                "nom": fournisseur.nom,
                "telephone": fournisseur.telephone,
                "adresse": fournisseur.adresse,
                "total_pret": fournisseur.detteFournisseur.aggregate(Sum('montant'))['montant__sum'] or 0,
                "total_versement": fournisseur.versementFournisseur.aggregate(Sum('montant'))['montant__sum'] or 0,
                "balance": (fournisseur.detteFournisseur.aggregate(Sum('montant'))['montant__sum'] or 0) - 
                           (fournisseur.versementFournisseur.aggregate(Sum('montant'))['montant__sum'] or 0),
            }
            for fournisseur in fournisseurs
        ]

        montantPret = sum(fournisseur["total_pret"] for fournisseur in produits_data)
        montantVersement = sum(fournisseur["total_versement"] for fournisseur in produits_data)
        balance = sum(fournisseur["balance"] for fournisseur in produits_data)
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montantPret_formate = "{:,.0f}".format(montantPret).replace(",", " ")
        montantVersement_formate = "{:,.0f}".format(montantVersement).replace(",", " ")
        balance_formate = "{:,.0f}".format(balance).replace(",", " ")

        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montantPret': montantPret_formate,'montantVersement':montantVersement_formate, 'balance':balance_formate,'boutique':infoBoutique}
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatSituationFournisseur.html", context)

    return HttpResponse("Méthode non autorisée", status=405)






#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_produit')
def pdf_etat_situation_boutique(request):
    if request.method =="POST":
        typePrix= request.POST.get('typePrix')

        # Mapping des types de prix aux attributs correspondants
        prix_mapping = {
            "achat": "prixAchat",
            "enGros": "prixEnGros",  # Correction ici
            "detail": "prixDetail"
        }

        # Vérification de la validité du typePrix
        if typePrix not in prix_mapping:
            return JsonResponse({"error": "Type de prix invalide"}, status=400)

        idCategorie = request.POST.get('idCategorie')

        # Récupération des produits
        produits = Produit.objects.all()
        if idCategorie:
            produits = produits.filter(categorie_id=idCategorie)

        # Construction des données de réponse
        produits_data = [
            {
                "id": produit.id,
                "libelle": produit.libelle,
                "quantite": produit.quantite,
                "prix": getattr(produit, prix_mapping[typePrix]),  # Accès dynamique à l'attribut
                "montant": produit.quantite * getattr(produit, prix_mapping[typePrix]),
                "montantAchat":produit.quantite*produit.prixAchat,
            }
            for produit in produits
        ]

        montantTotal = sum(produit["montant"] for produit in produits_data)
        montantAchat = sum(produit["montantAchat"] for produit in produits_data)
        benefice=montantTotal-montantAchat
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montant_formate = "{:,.0f}".format(montantTotal).replace(",", " ")
        benefice_formate = "{:,.0f}".format(benefice).replace(",", " ")

        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montant': montant_formate,'benefice':benefice_formate,'boutique':infoBoutique}
        
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatSituationBoutique.html", context)

    return HttpResponse("Méthode non autorisée", status=405)






#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_produit')
def pdf_etat_produit_perime(request):
    if request.method =="POST":
        
        etat = 'proche' if request.POST.get('etat') == 'proche' else 'perime'
        produits = produits_selon_peremption(request.entreprise, etat).order_by('datePeremption')

        # Construction des données de réponse
        produits_data = [
            {
                "id": produit.id,
                "codebare":produit.codebare,
                "libelle": produit.libelle,
                "quantite": produit.quantite,
                "datePeremption": produit.datePeremption,  # Accès dynamique à l'attribut
                "seuil": produit.seuil,
            }
            for produit in produits
        ]

        infoBoutique=request.entreprise
        titre = "Liste des produits en voie de péremption" if etat == 'proche' else "Liste des produits perimes"
        context = {'listes': produits_data,'boutique':infoBoutique, 'titre': titre}
        
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatProduitPerime.html", context)

    return HttpResponse("Méthode non autorisée", status=405)





#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_produit')
def pdf_etat_produit_rupture(request):
    if request.method =="POST":
        
        produits=Produit.objects.filter(quantite__lte=F('seuil'))
        
        # Construction des données de réponse
        produits_data = [
            {
                "id": produit.id,
                "codebare":produit.codebare,
                "libelle": produit.libelle,
                "quantite": produit.quantite,
                "seuil": produit.seuil,
                "datePeremption": produit.datePeremption if produit.perissable else "Ne périme pas",
                "prixDetail": produit.prixDetail,
            }
            for produit in produits
        ]

        infoBoutique=request.entreprise
        context = {'listes': produits_data,'boutique':infoBoutique}
        
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatProduitRupture.html", context)

    return HttpResponse("Méthode non autorisée", status=405)







#--------------------------liste des produits livrer -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_pretclient')
def pdf_etat_pretClient(request):
    if request.method =="POST":
        dateDebut= request.POST.get('dateDebut')
        dateFin= request.POST.get('dateFin')
        clientId= request.POST.get('idClient')

        prets=PretClient.objects.all()
        # Dates optionnelles (vides après « Réinitialiser »)
        if dateDebut:
            prets=prets.filter(date__gte=dateDebut)
        if dateFin:
            prets=prets.filter(date__lte=dateFin)

        # Filtrer par client s'il est fourni
        if clientId:
            try:
                client = Client.objects.get(id=clientId)
                prets=prets.filter(client=client)
            except Client.DoesNotExist:
                return JsonResponse({"error": "Client introuvable"}, status=404)

        # Construire la réponse JSON
        montant=0
        produits_data = [
            {
                "code": pret.id,
                "client": pret.client.nom if pret.client else "",
                "montant": pret.montant,
                "date": pret.date,
                "dateEcheance": pret.dateEcheance,
                "user": pret.user.first_name +" "+ pret.user.last_name
            }
            for pret in prets
        ]

        montant = sum(pret["montant"] for pret in produits_data)
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montant_formate = "{:,.0f}".format(montant).replace(",", " ")

        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montant': montant_formate,'boutique':infoBoutique}
        
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatPretClient.html", context)

    return HttpResponse("Méthode non autorisée", status=405)







#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_versementgerant')
def pdf_etat_versementGerant(request):
    if request.method =="POST":
        dateDebut= request.POST.get('dateDebut')
        dateFin= request.POST.get('dateFin')
        gerantId= request.POST.get('idGerant')

        versements=VersementGerant.objects.filter(date__gte=dateDebut, date__lte=dateFin)

        # Filtrer par catégorie si elle est fournie
        if gerantId and gerantId != "0":
            user = utilisateur_de_entreprise(request, gerantId)
            if user is None:
                return JsonResponse({"error": "Utilisateur introuvable"}, status=404)
            versements=VersementGerant.objects.filter(user=user,date__gte=dateDebut, date__lte=dateFin)

        # Construire la réponse JSON
        montant=0
        produits_data = [
            {
                "code": versement.id,
                "montant": versement.montant,
                "date": versement.date,
                "user":versement.user.first_name+" "+versement.user.last_name,
                "commentaire": versement.commentaire or "",
            }
            for versement in versements
        ]

        montant = sum(versement["montant"] for versement in produits_data)
        # Formatage avec séparateur de milliers (ex: 1 234 567)
        montant_formate = "{:,.0f}".format(montant).replace(",", " ")

        infoBoutique=request.entreprise
        context = {'listes': produits_data, 'montant': montant_formate,'boutique':infoBoutique}
        return generate_pdf_response_vrais("CommercialSoft/pdfEtatVersementGerant.html", context)

    return HttpResponse("Méthode non autorisée", status=405)






#--------------------------liste des Versement des client -----------------------
# Exemple d'utilisation
@login_required
@permission_required('CommercialSoft.view_commande')
def pdf_etat_situation_vente(request):
    try:
        if request.method =="POST":
            idProduit = request.POST.get('idProduit')
            dateDebut = request.POST.get("dateDebut")
            dateFin = request.POST.get("dateFin")

            # Récupérer les ventes
            produits_infos = []

            if idProduit != "":
                try:
                    produit = Produit.objects.get(id=idProduit)

                    # Calculer quantités pour ce produit
                    entree = LivraisonProduit.objects.filter(produit=produit)
                    sortie = CommandeProduit.objects.filter(produit=produit)

                    if dateDebut:
                        entree = entree.filter(livraison__date__gte=dateDebut)
                        sortie = sortie.filter(date__gte=dateDebut)
                    if dateFin:
                        entree = entree.filter(livraison__date__lte=dateFin)
                        sortie = sortie.filter(date__lte=dateFin)

                    quantite_entree = entree.aggregate(total=Sum("quantite"))["total"] or 0
                    quantite_sortie = sortie.aggregate(total=Sum("quantite"))["total"] or 0
                    stock = produit.quantite or 0

                    produits_infos.append({
                        "id": produit.id,
                        "libelle": produit.libelle,
                        "quantite_entree": quantite_entree,
                        "quantite_sortie": quantite_sortie,
                        "stock": stock
                    })

                except Produit.DoesNotExist:
                    return JsonResponse({"error": "Produit introuvable"}, status=404)

            else:
                # Parcourir tous les produits : calcul des quantités regroupé
                # par produit en 2 requêtes au lieu d'aggréger pour chaque produit.
                entree_filtre = {}
                sortie_filtre = {}
                if dateDebut:
                    entree_filtre["livraison__date__gte"] = dateDebut
                    sortie_filtre["date__gte"] = dateDebut
                if dateFin:
                    entree_filtre["livraison__date__lte"] = dateFin
                    sortie_filtre["date__lte"] = dateFin

                entrees_par_produit = dict(
                    LivraisonProduit.objects.filter(**entree_filtre)
                    .values("produit")
                    .annotate(total=Sum("quantite"))
                    .values_list("produit", "total")
                )
                sorties_par_produit = dict(
                    CommandeProduit.objects.filter(**sortie_filtre)
                    .values("produit")
                    .annotate(total=Sum("quantite"))
                    .values_list("produit", "total")
                )

                produits = Produit.objects.all()
                for produit in produits:
                    produits_infos.append({
                        "id": produit.id,
                        "libelle": produit.libelle,
                        "quantite_entree": entrees_par_produit.get(produit.id, 0),
                        "quantite_sortie": sorties_par_produit.get(produit.id, 0),
                        "stock": produit.quantite or 0
                    })

            infoBoutique=request.entreprise
            context = {'listes': produits_infos, 'boutique':infoBoutique}
            return generate_pdf_response_vrais("CommercialSoft/pdfEtatSituationVente.html", context)
    except Exception as e:
        print("Erreur ", e)
        traceback.print_exc()
        return JsonResponse({'error': str(e)}, status=500)
        
    return HttpResponse("Méthode non autorisée", status=405)




@login_required
@permission_required('CommercialSoft.view_livraisonproduit')
def pdf_etat_reception_produit(request):
    if request.method == "POST":
        try:
            idFournisseur = request.POST.get('idFournisseur')
            idProduit = request.POST.get('idProduit')
            dateDebut = request.POST.get("dateDebut")
            dateFin = request.POST.get("dateFin")

            # Préparation de la requête avec select_related pour optimiser
            livraisons_produits = LivraisonProduit.objects.select_related('livraison', 'produit', 'livraison__fournisseur')

            # Application des filtres si fournis
            if dateDebut:
                livraisons_produits = livraisons_produits.filter(livraison__date__gte=dateDebut)
            if dateFin:
                livraisons_produits = livraisons_produits.filter(livraison__date__lte=dateFin)
            if idFournisseur:
                livraisons_produits = livraisons_produits.filter(livraison__fournisseur__id=idFournisseur)
            if idProduit:
                livraisons_produits = livraisons_produits.filter(produit__id=idProduit)

            # Construction de la réponse
            resultats = []
            for lp in livraisons_produits:
                resultats.append({
                    "id": lp.produit.id,
                    "fournisseur": lp.livraison.fournisseur.nom,
                    "produit": lp.produit.libelle,
                    "quantite": lp.quantite,
                    "prix": lp.prix,
                    "montant":lp.prix*lp.quantite,
                    "date_livraison": lp.livraison.date.strftime("%Y-%m-%d"),
                })

            infoBoutique=request.entreprise
            context = {
                'listes': resultats, 'boutique':infoBoutique,
                'total_montant': sum(r['montant'] for r in resultats),
                'total_quantite': sum(r['quantite'] for r in resultats),
            }
            return generate_pdf_response_vrais("CommercialSoft/pdfReceptionProduit.html", context)

        except Exception as e:
            print("Erreur ", e)
            traceback.print_exc()
            return JsonResponse({'error': str(e)}, status=500)

    return HttpResponse("Méthode non autorisée", status=405)




@login_required
@user_passes_test(lambda u: u.is_superuser or est_administrateur(u))
def caisse(request):
    # solde fournisseur
    dette_fournisseur = DetteFournisseur.objects.aggregate(total=Sum('montant'))['total'] or 0
    payement_fournisseur=VersementFournisseur.objects.aggregate(total=Sum('montant'))['total'] or 0
    solde_fournisseur=dette_fournisseur-payement_fournisseur

    # solde client : même calcul que la situation des clients
    dettes_clients = totaux_dettes_clients()
    solde_client = dettes_clients['total']

    # depense
    #depense=Depense.objects.aggregate(total=Sum(F('quantite') * F('prix')))['total'] or 0

    # Argent du patron (Espèce/Banque)
    argent_patron = argent_disponible_patron()

    # stock
    # valeur_stock = Produit.objects.aggregate(total=Sum(F('quantite') * F('prixAchat')))['total'] or 0
    valeur_stock = Produit.objects.aggregate(
        total=Sum(
            ExpressionWrapper(
                F('quantite') * F('prixAchat'),
                output_field=DecimalField(max_digits=38, decimal_places=2)
            )
        )
    )['total'] or 0


    # total client et stock
    banque=argent_patron['total']
    client_stock=valeur_stock + solde_client
    solde_general=client_stock+banque
    solde_pdg=solde_general-solde_fournisseur

    return render(request, 'CommercialSoft/caisse.html',{
        'stock': separateur(valeur_stock),
        'dette_client': separateur(solde_client),
        'prets_orphelins_montant': separateur(dettes_clients['orphelins_montant']),
        'prets_orphelins_nombre': dettes_clients['orphelins_nombre'],
        'client_stock': separateur(client_stock),
        'banque': separateur(banque),
        'detail_banque': {cle: separateur(valeur) for cle, valeur in argent_patron.items()},
        'solde_depart_brut': argent_patron['solde_depart'],
        'modif_decaissement_auto': getattr(request.entreprise, 'modif_decaissement_auto', 'superadmin'),
        'solde_general':separateur(solde_general),
        'solde_fournisseur': separateur(solde_fournisseur),
        'solde_pdg': separateur(solde_pdg)
    })






@login_required
def enregistrer_retours(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            with transaction.atomic():
                for item in data['retours']:
                    produit = Produit.objects.select_for_update().get(id=item['produit_id'])
                    
                    qte = int(item.get('quantite') or 0)
                    produit.quantite += qte
                    produit.save()

                    # Création du retour
                    Retour.objects.create(
                        produit=produit,
                        quantite=item['quantite'],
                        date=timezone.now().date(),
                        user=request.user,
                        prix=item['prix']
                    )

            messages.success(request, "Retours enregistrés avec succès.")
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)})

    return JsonResponse({'success': False, 'message': 'Méthode non autorisée'})





@login_required
def recherche_retours(request):
    if request.method == "POST":
        dateDebut = request.POST.get("dateDebut")
        dateFin = request.POST.get("dateFin")

        retours=Retour.objects.select_related('produit', 'user')

        if dateDebut and dateFin:
            retours = retours.filter(date__gte=dateDebut, date__lte=dateFin)

       
        # Construire la réponse JSON
        produits_data = [
            {
                "id":retour.id,
                "produit": retour.produit.libelle,
                "quantite": retour.quantite,
                "prix": retour.prix,
                "date": retour.date,
                "montant": retour.prix * retour.quantite,
                "user": f"{retour.user.first_name} {retour.user.last_name}",
            }
            for retour in retours.order_by('-date')[:MAX_RESULTATS_RECHERCHE]
        ]

        return JsonResponse({"livraison": produits_data})

    return JsonResponse({"error": "Requête invalide"}, status=400)




 # Example for Patient Views
@login_required
def retour_delete(request, pk):
    retour = get_object_or_404(Retour, pk=pk)
    try:
        with transaction.atomic():
            produit=retour.produit
            produit.quantite +=retour.quantite
            produit.save()
            retour.delete()
        messages.success(request, "Retour supprimé avec succès!")
    except IntegrityError:
        messages.error(request, "Erreur: Ce retour est liée à d'autres entités et ne peut pas être supprimée.")
    return redirect('retours')




@login_required
def retours(request):
    users = utilisateurs_de_entreprise(request)
    return render(request, 'CommercialSoft/listeRetour.html',{'users':users})






"""
@csrf_exempt
def pdf_facture_proforma(request):
    if request.method == "POST":
        try:
            data_json = request.POST.get('data')
            donnees = json.loads(data_json)

            infoBoutique = request.entreprise

            # Calcul du total
            total = sum(item.get("montant", 0) for item in donnees)
            total_formate = "{:,}".format(total).replace(",", " ")

            context = {
                'listes': donnees,
                'boutique': infoBoutique,
                'total': total_formate,
                'date': timezone.now().strftime("%d/%m/%Y à %H:%M"),
            }

            return generate_pdf_response_vrais("CommercialSoft/pdfFactureProforma.html", context)

        except Exception as e:
            print("Erreur", e)
            return HttpResponse("Erreur serveur : " + str(e), status=500)

    return HttpResponse("Méthode non autorisée", status=405)
"""





@login_required
@permission_required('CommercialSoft.view_commande')
def pdf_facture_proforma(request):
    if request.method == "POST":
        try:
            data_json = request.POST.get('data')
            data = json.loads(data_json)

            infoBoutique = request.entreprise

            # Liste des articles
            donnees = data.get("produits", [])

            # Calcul du total brut
            total = sum(item.get("montant", 0) for item in donnees)

            # Récupération de la remise (par défaut 0)
            remise = data.get("remise", 0)

            idClient = data.get("clientId", 0)

            nom_client = data.get("nomClientSimple", "")
            tel_client = data.get("telClient", "")


            # Calcul du total net après remise
            total_net = total - remise
            if total_net < 0:
                total_net = 0  # éviter total négatif

            # Formatage
            total_formate = "{:,}".format(total).replace(",", " ")
            remise_formate = "{:,}".format(remise).replace(",", " ")
            total_net_formate = "{:,}".format(total_net).replace(",", " ")

            est_pret = data.get("typePayement") == "Pret"
            montant_verse = 0
            if est_pret:
                try:
                    montant_verse = max(0, min(int(data.get("montantVerse") or 0), total_net))
                except (TypeError, ValueError):
                    montant_verse = 0
            montant_restant = total_net - montant_verse

            context = {
                'listes': donnees,
                'boutique': infoBoutique,
                'total': total_formate,
                'remise': remise_formate,
                'total_net': total_net_formate,
                'date': timezone.now().strftime("%d/%m/%Y à %H:%M"),
                'client': Client.objects.get(id=idClient).nom if idClient else nom_client,
                'numero_client': Client.objects.get(id=idClient).telephone if idClient else tel_client,
                'est_pret': est_pret,
                'montant_verse': "{:,}".format(montant_verse).replace(",", " "),
                'montant_restant': "{:,}".format(montant_restant).replace(",", " "),
            }

            return generate_pdf_response_vrais("CommercialSoft/pdfFactureProforma.html", context)

        except Exception as e:
            print("Erreur", e)
            return HttpResponse("Erreur serveur : " + str(e), status=500)

    return HttpResponse("Méthode non autorisée", status=405)






@login_required
@permission_required('CommercialSoft.view_commande')
def pdf_facture_proforma_2(request, commande_id):
    try:
        # ✅ 1️⃣ Récupération de la commande
        commande = get_object_or_404(Commande, id=commande_id)

        # ✅ 2️⃣ Informations de la boutique
        infoBoutique = request.entreprise

        # ✅ 3️⃣ Liste des lignes de la commande
        lignes = CommandeProduit.objects.filter(commande=commande)

        # ✅ 4️⃣ Conversion en format utilisable par le template
        donnees = []
        for ligne in lignes:
            donnees.append({
                "produit": ligne.produit.libelle,
                "quantite": ligne.quantite,
                "prix": ligne.prix,
                "montant": ligne.quantite*ligne.prix
            })

        # ✅ 5️⃣ Calculs des totaux
        total = sum(l.quantite*l.prix for l in lignes)
        remise = commande.remise if hasattr(commande, 'remise') else 0
        total_net = total - remise if total > remise else 0

        # ✅ 6️⃣ Formatage des montants
        total_formate = "{:,}".format(total).replace(",", " ")
        remise_formate = "{:,}".format(remise).replace(",", " ")
        total_net_formate = "{:,}".format(total_net).replace(",", " ")

        # ✅ 7️⃣ Client
        client = commande.client if hasattr(commande, 'client') else None

        # ✅ 8️⃣ Contexte pour le template
        context = {
            'id':commande.id if commande.id else "",
            'listes': donnees,
            'boutique': infoBoutique,
            'total': total_formate,
            'remise': remise_formate,
            'total_net': total_net_formate,
            'date': commande.date.strftime("%d/%m/%Y à %H:%M") if hasattr(commande, 'date') else timezone.now().strftime("%d/%m/%Y à %H:%M"),
            'client': client.nom if client else (request.GET.get('nom') or '').strip()[:100],
            'numero_client': client.telephone if client else (request.GET.get('tel') or '').strip()[:30],
        }
        est_pret, verse, reste = situation_credit_vente(commande)
        context.update({
            'est_pret': est_pret,
            'montant_verse': "{:,}".format(verse).replace(",", " "),
            'montant_restant': "{:,}".format(reste).replace(",", " "),
        })

        # ✅ 9️⃣ Génération du PDF
        return generate_pdf_response_vrais("CommercialSoft/pdfFactureProforma.html", context)

    except Exception as e:
        print("❌ Erreur :", e)
        return HttpResponse("Erreur serveur : " + str(e), status=500)


@login_required
@permission_required('CommercialSoft.add_commande')
def pdf_facture_proforma_demande(request, demande_id):
    """Apercu/impression proforma d'une demande de commande client pas
    encore validee (donc basee sur les quantites/prix demandes, avant
    tout ajustement par le gerant)."""
    demande = get_object_or_404(CommandeClient, id=demande_id)
    lignes = demande.lignes.select_related('produit')

    donnees = [
        {
            "produit": ligne.produit.libelle,
            "quantite": ligne.quantiteDemandee,
            "prix": ligne.prixUnitaire,
            "montant": ligne.quantiteDemandee * ligne.prixUnitaire,
        }
        for ligne in lignes
    ]

    total = sum(item["montant"] for item in donnees)

    context = {
        'id': demande.id,
        'listes': donnees,
        'boutique': request.entreprise,
        'total': "{:,}".format(total).replace(",", " "),
        'remise': "0",
        'total_net': "{:,}".format(total).replace(",", " "),
        'date': demande.date.strftime("%d/%m/%Y") if demande.date else timezone.now().strftime("%d/%m/%Y à %H:%M"),
        'client': demande.client.nom if demande.client else "",
        'numero_client': demande.client.telephone if demande.client else "",
    }
    return generate_pdf_response_vrais("CommercialSoft/pdfFactureProforma.html", context)







@login_required
@permission_required('CommercialSoft.view_commande')
def pdf_etat_bilan(request):
    if request.method == "POST":
        try:
            dateDebut = request.POST.get("dateDebut")
            dateFin = request.POST.get("dateFin")

            filtre, erreur = _construire_filtre_bilan(request)
            if erreur:
                return erreur

            totaux = _calculer_totaux_bilan(filtre)

            if dateDebut == dateFin:
                intervalle= "du "+dateDebut
            else:
                intervalle= "du "+dateDebut+" au "+dateFin

            infoBoutique = request.entreprise


            def formater(montant):
                return "{:,.0f}".format(montant).replace(",", " ")

            context = {
                "totalVente": formater(totaux["totalVente"]),
                "totalPretReclame": formater(totaux["totalPretReclame"]),
                "totalPret": formater(totaux["totalPret"]),
                "totalDepense":formater(totaux["totalDepense"]),
                "totalRetour":formater(totaux["totalRetour"]),
                "caisse":formater(totaux["caisse"]),
                'boutique': infoBoutique,
                "intervalle": intervalle
            }

            return generate_pdf_response_vrais("CommercialSoft/pdfBilan.html", context)

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)

    return HttpResponse("Méthode non autorisée", status=405)









# views.py
import pandas as pd
from django.shortcuts import render, redirect
from django.contrib import messages
from .forms import UploadFileForm
from .models import Societe, Client, Produit, Categorie

@login_required
@user_passes_test(est_administrateur)
def import_excel_view(request):
    if request.method == "POST":
        form = UploadFileForm(request.POST, request.FILES)
        if form.is_valid():
            fichier_excel = request.FILES["fichier"]
            table = form.cleaned_data["table"]

            try:
                df = pd.read_excel(fichier_excel)

                if table == "societe":
                    for _, row in df.iterrows():
                        Societe.objects.update_or_create(
                            nom=row["nom"],
                            entreprise=request.entreprise,
                            defaults={
                                "adresse": row.get("adresse", None),
                                "telephone": row.get("telephone", None),
                            }
                        )

                elif table == "client":
                    for _, row in df.iterrows():
                        societe_obj = None
                        if "societe" in df.columns and not pd.isna(row["societe"]):
                            societe_obj, _ = Societe.objects.get_or_create(
                                nom=row["societe"], entreprise=request.entreprise
                            )

                        Client.objects.update_or_create(
                            nom=row["nom"],
                            entreprise=request.entreprise,
                            defaults={
                                "societe": societe_obj,
                                "telephone": row.get("telephone", None),
                                "adresse": row.get("adresse", None),
                                "email": row.get("email", None),
                                "matricule": row.get("matricule", None),
                                "pourcentage": row.get("pourcentage", 0),
                                "detteMaximale": row.get("detteMaximale", 0),
                            }
                        )

                elif table == "produit":
                    for _, row in df.iterrows():
                        categorie_obj = None
                        if "categorie" in df.columns and not pd.isna(row["categorie"]):
                            categorie_obj, _ = Categorie.objects.get_or_create(
                                nom=row["categorie"], entreprise=request.entreprise
                            )

                        Produit.objects.update_or_create(
                            libelle=row["libelle"],
                            entreprise=request.entreprise,
                            defaults={
                                "codebare": row.get("codebare", None),
                                "categorie": categorie_obj,
                                "quantite": row.get("quantite", 0),
                                "prixAchat": row.get("prixAchat", 0),
                                "prixEnGros": row.get("prixEnGros", 0),
                                "prixDetail": row.get("prixDetail", 0),
                                "date": row.get("date", None),
                                "datePeremption": row.get("datePeremption", None),
                                "seuil": row.get("seuil", 0),
                                "commentaire": row.get("commentaire", None),
                                "quantiteTotal": row.get("quantiteTotal", 0),
                            }
                        )

                messages.success(request, f"✅ Import réussi dans la table {table}")
                return redirect("chargeDonnee")

            except Exception as e:
                messages.error(request, f"❌ Erreur lors de l’import : {e}")

    else:
        form = UploadFileForm()

    return render(request, "CommercialSoft/import_excel.html", {"form": form})


#---------- Import complet d'une entreprise (depuis main) ---------------------------
DUREE_VIE_TEMP_IMPORT = 24 * 3600  # secondes


def _chemin_temp_import(token, prefixe='wcs_import_', extension='.json'):
    """Chemin du fichier temporaire d'un import, ou None si le jeton est
    invalide (il vient du formulaire : jamais de « ../ » dans un chemin)."""
    import os
    import re
    from django.conf import settings
    if not re.fullmatch(r'[0-9a-f]{32}', token or ''):
        return None
    return os.path.join(settings.IMPORT_TEMP_DIR, f"{prefixe}{token}{extension}")


def _nettoyer_temp_import():
    """Supprime les fichiers d'imports abandonnés depuis plus de 24 h."""
    import os
    import time
    from django.conf import settings
    dossier = settings.IMPORT_TEMP_DIR
    if not os.path.isdir(dossier):
        return
    limite = time.time() - DUREE_VIE_TEMP_IMPORT
    for nom in os.listdir(dossier):
        chemin = os.path.join(dossier, nom)
        try:
            if nom.startswith('wcs_') and os.path.getmtime(chemin) < limite:
                os.remove(chemin)
        except OSError:
            pass


@superadmin_required
def import_entreprise_view(request):
    import uuid
    from tenants.models import Entreprise
    from .import_entreprise import analyser, executer, extraire_utilisateurs

    etape = request.POST.get('etape', '1')

    if request.method == "POST" and etape == '1':
        fichier = request.FILES.get('fichier')
        entreprise_id = request.POST.get('entreprise_id')
        entreprise = get_object_or_404(Entreprise, pk=entreprise_id) if entreprise_id else None

        if not fichier or not entreprise:
            messages.error(request, "Veuillez choisir un fichier et une entreprise cible.")
            return redirect('importEntreprise')

        try:
            paquet = json.loads(fichier.read().decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            messages.error(request, "Fichier invalide : ce n'est pas un export JSON valide.")
            return redirect('importEntreprise')

        if 'objets' not in paquet or 'format_version' not in paquet:
            messages.error(request, "Fichier invalide : ce n'est pas un paquet d'export reconnu.")
            return redirect('importEntreprise')

        import os
        from django.conf import settings
        token = uuid.uuid4().hex
        chemin = _chemin_temp_import(token)
        try:
            _nettoyer_temp_import()
            os.makedirs(settings.IMPORT_TEMP_DIR, exist_ok=True)
            with open(chemin, 'w', encoding='utf-8') as f:
                json.dump(paquet, f)
        except OSError as e:
            if os.path.exists(chemin):
                os.remove(chemin)
            messages.error(
                request,
                "Impossible d'enregistrer le fichier temporaire de l'import "
                f"({e.strerror or e}). L'espace disque du serveur est peut-être plein.",
            )
            return redirect('importEntreprise')

        rapport = analyser(paquet, entreprise)
        return render(request, 'CommercialSoft/import_entreprise_etape2.html', {
            'entreprise': entreprise,
            'token': token,
            'rapport': rapport,
            'utilisateurs_saas': entreprise.utilisateurs.all().order_by('username'),
        })

    if request.method == "POST" and etape == '2':
        token = request.POST.get('token')
        entreprise_id = request.POST.get('entreprise_id')
        entreprise = get_object_or_404(Entreprise, pk=entreprise_id)
        chemin = _chemin_temp_import(token)
        if chemin is None:
            messages.error(request, "Session d'import invalide, veuillez recommencer.")
            return redirect('importEntreprise')

        try:
            with open(chemin, encoding='utf-8') as f:
                paquet = json.load(f)
        except FileNotFoundError:
            messages.error(request, "Session d'import expirée, veuillez recommencer.")
            return redirect('importEntreprise')

        mapping = {}
        for obj in extraire_utilisateurs(paquet):
            ancien_pk = obj['pk']
            choix = request.POST.get(f'mapping_{ancien_pk}')
            if choix == 'creer':
                mapping[ancien_pk] = {'action': 'creer'}
            elif choix and choix.startswith('lier:'):
                mapping[ancien_pk] = {'action': 'lier', 'user_id': int(choix.split(':', 1)[1])}

        try:
            progression = _progression(request)
            rapport = executer(paquet, entreprise, mapping, request.user, progression=progression)
            progression.terminer()
        except ValueError as e:
            messages.error(request, str(e))
            return redirect('importEntreprise')
        finally:
            import os
            if os.path.exists(chemin):
                os.remove(chemin)

        return render(request, 'CommercialSoft/import_entreprise_rapport.html', {
            'entreprise': entreprise,
            'rapport': rapport,
        })

    return render(request, 'CommercialSoft/import_entreprise.html', {
        'entreprises': Entreprise.objects.all().order_by('nom'),
    })




#---------- Suivi d'avancement des imports / exports ---------------------------
@login_required
def progression_tache(request, jeton):
    """État d'avancement d'un import/export (lu par la fenêtre de progression)."""
    from .progression import lire
    return JsonResponse(lire(jeton) or {'etat': 'inconnu'})


def _progression(request):
    from .progression import Progression
    return Progression.depuis_requete(request)


#---------- Export / import d'une table (copie entre entreprises) ---------------------------
@superadmin_required
def export_import_table_view(request):
    """Paramétrage > Exporter / importer une table : exporte une table de
    l'entreprise courante en Excel, ou importe un tel fichier dans
    l'entreprise courante (essai à blanc puis import réel)."""
    import os
    import uuid
    from io import BytesIO
    from django.conf import settings
    from django.http import HttpResponse
    from . import export_table

    entreprise = request.entreprise
    utilisateurs = utilisateurs_de_entreprise(request).order_by('username')
    contexte = {'entreprise': entreprise, 'tables': export_table.TABLES, 'utilisateurs': utilisateurs}

    if request.method != "POST":
        return render(request, 'CommercialSoft/export_import_table.html', contexte)

    action = request.POST.get('action')
    if action == 'exporter':
        cle = request.POST.get('table')
        if cle not in export_table.TABLES_PAR_CLE:
            messages.error(request, "Choisissez une table à exporter.")
            return redirect('exportImportTable')
        flux = BytesIO()
        progression = _progression(request)
        export_table.exporter(cle, entreprise, flux, progression)
        progression.terminer("Export terminé")
        reponse = HttpResponse(flux.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        reponse['Content-Disposition'] = f'attachment; filename="{cle}_{entreprise.slug}_{timezone.localdate():%Y%m%d}.xlsx"'
        return reponse

    remplacement = utilisateurs.filter(pk=request.POST.get('utilisateur_remplacement') or 0).first()
    contexte['remplacement_id'] = remplacement.pk if remplacement else ''

    if action == 'confirmer':
        token = request.POST.get('token')
        chemin = _chemin_temp_import(token, 'wcs_table_', '.xlsx')
        if chemin is None or not os.path.exists(chemin):
            messages.error(request, "Session d'import expirée ou invalide, veuillez recommencer.")
            return redirect('exportImportTable')
        progression = _progression(request)
        try:
            rapport = export_table.importer(chemin, entreprise, remplacement, simuler=False, progression=progression)
            progression.terminer()
        except export_table.ImportTableInvalide as e:
            progression.echouer(str(e))
            messages.error(request, str(e))
            return redirect('exportImportTable')
        if not rapport['erreurs']:
            os.remove(chemin)
        contexte.update({'rapport': rapport, 'termine': not rapport['erreurs'], 'token': token})
        return render(request, 'CommercialSoft/export_import_table.html', contexte)

    # Essai à blanc (nouveau fichier, ou nouvel essai avec un autre remplaçant)
    fichier = request.FILES.get('fichier')
    token = request.POST.get('token')
    if fichier:
        token = uuid.uuid4().hex
        chemin = _chemin_temp_import(token, 'wcs_table_', '.xlsx')
        try:
            _nettoyer_temp_import()
            os.makedirs(settings.IMPORT_TEMP_DIR, exist_ok=True)
            with open(chemin, 'wb') as sortie:
                for morceau in fichier.chunks():
                    sortie.write(morceau)
        except OSError as e:
            messages.error(request, f"Impossible d'enregistrer le fichier ({e.strerror or e}). L'espace disque du serveur est peut-être plein.")
            return redirect('exportImportTable')
    else:
        chemin = _chemin_temp_import(token, 'wcs_table_', '.xlsx')
        if chemin is None or not os.path.exists(chemin):
            messages.error(request, "Choisissez le fichier Excel à importer.")
            return redirect('exportImportTable')
    progression = _progression(request)
    try:
        rapport = export_table.importer(chemin, entreprise, remplacement, simuler=True, progression=progression)
        progression.terminer()
    except export_table.ImportTableInvalide as e:
        progression.echouer(str(e))
        os.remove(chemin)
        messages.error(request, str(e))
        return redirect('exportImportTable')
    contexte.update({'rapport': rapport, 'token': token, 'essai': True})
    return render(request, 'CommercialSoft/export_import_table.html', contexte)


#---------- Import depuis l'ancienne application C# (dump « apphar ») ---------------------
def _executer_import_apphar(chemin, entreprise, dry_run, renommages, partages, jeton=None):
    """Lance la commande import_legacy_apphar et renvoie (succès, rapport).
    L'entreprise cible est forcée comme entreprise courante pendant l'import :
    sinon le filtrage automatique sur l'entreprise choisie par le
    super-administrateur se combinerait aux filtres de la commande et
    fausserait la détection des doublons."""
    from io import StringIO
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from tenants.managers import get_current_entreprise, set_current_entreprise

    sortie = StringIO()
    precedente = get_current_entreprise()
    set_current_entreprise(entreprise)
    try:
        call_command(
            'import_legacy_apphar', chemin,
            entreprise=entreprise.nom, dry_run=dry_run,
            rename_login=renommages, partage_utilisateur=partages,
            progression=jeton, stdout=sortie, no_color=True,
        )
        resultat = True, sortie.getvalue()
    except CommandError as e:
        resultat = False, str(e)
    except Exception as e:
        resultat = False, f"Import interrompu, rien n'a été enregistré : {e}"
    finally:
        set_current_entreprise(precedente)
    from .progression import Progression
    suivi = Progression(jeton)
    suivi.terminer() if resultat[0] else suivi.echouer(resultat[1])
    return resultat


def _prendre_verrou_import(entreprise, duree_max=3 * 3600):
    """Empêche deux imports simultanés vers la même entreprise (par exemple
    un import relancé alors que le premier tourne encore sur le serveur).
    Renvoie (chemin_du_verrou, None) si pris, sinon (None, heure de début)."""
    import os
    import time
    from django.conf import settings
    os.makedirs(settings.IMPORT_TEMP_DIR, exist_ok=True)
    chemin = os.path.join(settings.IMPORT_TEMP_DIR, f"wcs_verrou_import_{entreprise.pk}")
    try:
        if time.time() - os.path.getmtime(chemin) > duree_max:
            os.remove(chemin)  # verrou abandonné (serveur redémarré pendant un import)
    except OSError:
        pass
    try:
        fd = os.open(chemin, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        return chemin, None
    except FileExistsError:
        try:
            debut = timezone.localtime(timezone.datetime.fromtimestamp(os.path.getmtime(chemin), tz=timezone.get_current_timezone()))
            return None, debut.strftime('%H:%M')
        except OSError:
            return None, '?'


def _options_import_apphar(request):
    renommages = [
        ligne.strip() for ligne in (request.POST.get('renommages') or '').splitlines()
        if ':' in ligne
    ]
    partages = [
        login.strip() for login in (request.POST.get('partages') or '').replace(';', ',').split(',')
        if login.strip()
    ]
    return renommages, partages


@superadmin_required
def import_ancienne_application_view(request):
    """Paramétrage > Importer depuis l'ancienne application (C#) : 1) fichier
    .sql + entreprise -> essai à blanc et rapport ; 2) confirmation -> import
    réel (mots de passe temporaires des comptes créés affichés une fois)."""
    import os
    import uuid
    from django.conf import settings
    from tenants.models import Entreprise

    entreprises = Entreprise.objects.all().order_by('nom')
    contexte = {'entreprises': entreprises}
    if request.method != "POST":
        return render(request, 'CommercialSoft/import_ancienne_application.html', contexte)

    renommages, partages = _options_import_apphar(request)
    entreprise = get_object_or_404(Entreprise, pk=request.POST.get('entreprise_id') or 0)
    contexte.update({
        'entreprise': entreprise,
        'renommages': request.POST.get('renommages', ''),
        'partages': request.POST.get('partages', ''),
    })

    if request.POST.get('etape') == '2':
        chemin = _chemin_temp_import(request.POST.get('token'), 'wcs_apphar_', '.sql')
        if chemin is None or not os.path.exists(chemin):
            messages.error(
                request,
                "Fichier d'import introuvable : cet import a peut-être déjà été effectué, ou la session a expiré. "
                f"Vérifiez les données de « {entreprise.nom} » avant de recommencer.",
            )
            return redirect('importAncienneApplication')
        verrou, debut = _prendre_verrou_import(entreprise)
        if verrou is None:
            messages.error(
                request,
                f"Un import vers « {entreprise.nom} » est déjà en cours (démarré à {debut}). "
                "Attendez qu'il se termine : ne relancez pas l'import.",
            )
            return redirect('importAncienneApplication')
        try:
            succes, rapport = _executer_import_apphar(chemin, entreprise, False, renommages, partages, request.POST.get('progression'))
        finally:
            os.remove(verrou)
        if succes:
            if os.path.exists(chemin):
                os.remove(chemin)
            contexte.update({'rapport': rapport, 'termine': True})
        else:
            contexte.update({'erreur': rapport, 'token': request.POST.get('token'), 'nom_fichier': request.POST.get('nom_fichier')})
        return render(request, 'CommercialSoft/import_ancienne_application.html', contexte)

    # Étape 1 : enregistrement du fichier puis essai à blanc
    fichier = request.FILES.get('fichier')
    token = request.POST.get('token')
    chemin = _chemin_temp_import(token, 'wcs_apphar_', '.sql') if token else None
    if fichier:
        token = uuid.uuid4().hex
        chemin = _chemin_temp_import(token, 'wcs_apphar_', '.sql')
        try:
            _nettoyer_temp_import()
            os.makedirs(settings.IMPORT_TEMP_DIR, exist_ok=True)
            with open(chemin, 'wb') as sortie:
                for morceau in fichier.chunks():
                    sortie.write(morceau)
        except OSError as e:
            messages.error(request, f"Impossible d'enregistrer le fichier ({e.strerror or e}). L'espace disque du serveur est peut-être plein.")
            return redirect('importAncienneApplication')
        nom_fichier = fichier.name
    elif chemin and os.path.exists(chemin):
        nom_fichier = request.POST.get('nom_fichier')  # nouvel essai avec d'autres options
    else:
        messages.error(request, "Veuillez choisir le fichier .sql de l'ancienne application.")
        return redirect('importAncienneApplication')

    succes, rapport = _executer_import_apphar(chemin, entreprise, True, renommages, partages, request.POST.get('progression'))
    contexte.update({'token': token, 'nom_fichier': nom_fichier})
    contexte['rapport' if succes else 'erreur'] = rapport
    if succes:
        contexte['deja_des_ventes'] = Commande.all_objects.filter(entreprise=entreprise).exists()
    return render(request, 'CommercialSoft/import_ancienne_application.html', contexte)


#---------- Sauvegarde / restauration de toute la base (SaaS) ---------------------------
@superadmin_required
def sauvegarde_view(request):
    """Page Paramétrage > Sauvegarde : exporter ou restaurer toute la base."""
    return render(request, 'CommercialSoft/sauvegarde.html')


@superadmin_required
@require_POST
def sauvegarde_exporter(request):
    """Télécharge la sauvegarde complète de la base (.json.gz)."""
    import os
    import uuid
    from django.conf import settings
    from django.http import FileResponse
    from . import sauvegarde

    os.makedirs(settings.IMPORT_TEMP_DIR, exist_ok=True)
    _nettoyer_temp_import()
    chemin = os.path.join(settings.IMPORT_TEMP_DIR, f"wcs_export_{uuid.uuid4().hex}.json.gz")
    progression = _progression(request)
    try:
        sauvegarde.exporter(chemin, progression)
        fichier = open(chemin, 'rb')
        progression.terminer("Sauvegarde prête")
    except OSError as e:
        messages.error(request, f"Impossible de créer la sauvegarde ({e.strerror or e}). L'espace disque du serveur est peut-être plein.")
        return redirect('sauvegarde')
    finally:
        # Le fichier ouvert reste lisible après suppression : rien ne reste sur le disque.
        if os.path.exists(chemin):
            os.remove(chemin)
    nom = f"sauvegarde_wcs_{timezone.localtime():%Y%m%d_%H%M}.json.gz"
    return FileResponse(fichier, as_attachment=True, filename=nom, content_type='application/gzip')


@superadmin_required
@require_POST
def sauvegarde_importer(request):
    """Restauration en deux étapes : 1) téléversement + aperçu, 2) confirmation."""
    import os
    import uuid
    from django.conf import settings
    from . import sauvegarde

    if request.POST.get('etape') == '2':
        chemin = _chemin_temp_import(request.POST.get('token'), 'wcs_restore_', '.json.gz')
        if chemin is None or not os.path.exists(chemin):
            messages.error(request, "Session de restauration expirée ou invalide, veuillez recommencer.")
            return redirect('sauvegarde')
        if request.POST.get('confirmation', '').strip() != 'RESTAURER':
            messages.error(request, "Restauration annulée : tapez RESTAURER pour confirmer.")
            return redirect('sauvegarde')
        progression = _progression(request)
        try:
            progression.etape("Lecture de la sauvegarde")
            contenu = sauvegarde.lire(chemin)
            securite = sauvegarde.sauvegarde_de_securite(settings.SAUVEGARDE_DIR, progression=progression)
            sauvegarde.restaurer(contenu, settings.IMPORT_TEMP_DIR, progression=progression)
            progression.terminer()
        except sauvegarde.SauvegardeInvalide as e:
            messages.error(request, str(e))
            return redirect('sauvegarde')
        except Exception as e:
            messages.error(request, f"Restauration impossible, la base n'a pas été modifiée : {e}")
            return redirect('sauvegarde')
        finally:
            if os.path.exists(chemin):
                os.remove(chemin)
        messages.success(
            request,
            "Base restaurée. La base d'avant a été sauvegardée sur le serveur dans "
            f"{os.path.relpath(securite, settings.BASE_DIR)}. Reconnectez-vous si besoin.",
        )
        return redirect('sauvegarde')

    fichier = request.FILES.get('fichier')
    if not fichier:
        messages.error(request, "Veuillez choisir un fichier de sauvegarde.")
        return redirect('sauvegarde')
    token = uuid.uuid4().hex
    chemin = _chemin_temp_import(token, 'wcs_restore_', '.json.gz')
    try:
        _nettoyer_temp_import()
        os.makedirs(settings.IMPORT_TEMP_DIR, exist_ok=True)
        sauvegarde.copier_televersement(fichier, chemin)
        contenu = sauvegarde.lire(chemin)
    except sauvegarde.SauvegardeInvalide as e:
        os.remove(chemin)
        messages.error(request, str(e))
        return redirect('sauvegarde')
    except OSError as e:
        if os.path.exists(chemin):
            os.remove(chemin)
        messages.error(request, f"Impossible d'enregistrer le fichier ({e.strerror or e}). L'espace disque du serveur est peut-être plein.")
        return redirect('sauvegarde')

    return render(request, 'CommercialSoft/sauvegarde_confirmation.html', {
        'token': token,
        'nom_fichier': fichier.name,
        'cree_le': contenu.get('cree_le'),
        'resume': sauvegarde.resume(contenu),
        'total': len(contenu['objets']),
        'migrations_manquantes': sauvegarde.migrations_manquantes(contenu),
    })


@superadmin_required
def remise_zero_stock(request):
    """Remet à 0 le stock (quantité) de tous les produits de l'entreprise
    courante. L'historique et la quantité totale reçue ne changent pas."""
    entreprise = request.entreprise
    if entreprise is None:
        messages.error(request, "Choisissez d'abord une entreprise.")
        return redirect('choisir_entreprise')
    produits = Produit.objects.filter(entreprise=entreprise)
    if request.method == "POST":
        if request.POST.get('confirmation', '').strip() != 'ZERO':
            messages.error(request, "Opération annulée : tapez ZERO pour confirmer.")
            return redirect('remiseZeroStock')
        nombre = produits.exclude(quantite=0).update(quantite=0)
        messages.success(request, f"Stock remis à 0 pour {nombre} produit(s) de {entreprise.nom}.")
        return redirect('remiseZeroStock')
    return render(request, 'CommercialSoft/remise_zero_stock.html', {
        'entreprise': entreprise,
        'nb_produits': produits.count(),
        'nb_en_stock': produits.exclude(quantite=0).count(),
    })




#---------- Gestion horconnexion ---------------------------
@login_required
def api_produits(request):
    produits = list(Produit.objects.values("id", "codebare", "categorie","libelle", "quantite", "prixAchat", "prixEnGros", "prixDetail", "autrePrix", "date", "datePeremption", "seuil", "commentaire", "quantiteTotal", "special", "quantiteMaxVente", "perissable"))
    clients = list(Client.objects.values("id", "nom", "telephone", "adresse", "email", "matricule", "pourcentage", "detteMaximale"))
    from .models import Apporteur
    apporteurs = list(Apporteur.objects.filter(actif=True).values("id", "nom"))
    return JsonResponse({
        "produits": produits,
        "clients": clients,
        "apporteurs": apporteurs,
    }, safe=False)


@login_required
def api_demandes_commande_en_attente(request):
    if not request.user.has_perm('CommercialSoft.add_commande'):
        return JsonResponse({"count": 0}, status=403)
    count = CommandeClient.objects.filter(statut='En attente').count()
    return JsonResponse({"count": count})



# ---- Service worker à la racine ----
# CommercialSoft/views.py
from django.http import HttpResponse
from django.template import loader

def service_worker(request):
    """
    Retourne le Service Worker à la racine (/serviceworker.js)
    """
    template = loader.get_template("CommercialSoft/serviceworker.js")
    return HttpResponse(template.render(), content_type="application/javascript")





def offline(request):
    return render(request, "CommercialSoft/offline.html")






from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
import json
"""
@csrf_exempt  # à remplacer plus tard par un décorateur avec authentification/token
def sync_ventes(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Méthode non autorisée"}, status=405)

    try:
        data = json.loads(request.body)
        ventes = data.get("ventes", [])

        for vente in ventes:
            # Créer une Commande
            user_id=int(vente.get("user")) if vente.get("user") else request.user.id
            client_id = vente.get("client")
            if vente.get("typePayement") == "Pret":
                client =Client.objects.get(id=int(client_id))
            else:
                client = None
            
            montant_sans_remise = vente.get("montant", 0) + vente.get("remise", 0)
            commande = Commande.objects.create(
                user=User.objects.get(id=user_id),
                client =  client,
                montant=montant_sans_remise,
                remise=vente.get("remise", 0),
                date=vente.get("date", timezone.now().date()),
                typeVente=vente.get("typeVente"),
                typePayement=vente.get("typePayement", "Espece"),
                montantAchat=0,
            )
            
            montant_achat = 0

            for item in vente.get("lignes", []):
                produit = Produit.objects.get(id=int(item["produit_id"]))
                quantite = int(item["quantite"])
                prix = int(item["prix"])

                # décrémenter le stock
                produit.quantite -= quantite
                produit.save()

                CommandeProduit.objects.create(
                    commande=commande,
                    produit=produit,
                    quantite=quantite,
                    prix=prix,
                    date=vente.get("date", timezone.now().date()),
                )

                montant_achat += produit.prixAchat * quantite
            
            commande.montantAchat = montant_achat
            commande.save()

            
            
            if vente.get("typePayement") == "Pret":
                montant_pret = vente.get("montant")
                if montant_pret > 0 and client_id:
                    PretClient.objects.create(
                        client=client,
                        montant=montant_pret,
                        date=vente.get("date", timezone.now().date()),
                        dateEcheance=vente.get("dateEcheance", timezone.now().date()),
                        commande=commande,
                        user=User.objects.get(id=user_id),
                    )
        return JsonResponse({"success": True, "message": "Ventes synchronisées"})
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=400)
"""

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
from django.contrib.auth import get_user_model
import json

from CommercialSoft.models import Commande, CommandeProduit, Produit, Client, ClientSpecial, PretClient, VersementClient

User = get_user_model()  # ✅ Récupère ton CustomUser

def _get_or_create_client_special(nom, prenom, telephone):
    """Recupere ou cree l'acheteur d'un produit special (table ClientSpecial,
    distincte des clients habituels), identifie par son telephone (numerique).
    Scope automatiquement a l'entreprise courante (TenantManager)."""
    import re
    nom = (nom or "").strip()
    prenom = (prenom or "").strip()
    telephone = re.sub(r'\D', '', telephone or "")
    if not nom or not telephone:
        return None

    existant = ClientSpecial.objects.filter(telephone=telephone).first()
    if existant:
        return existant

    return ClientSpecial.objects.create(nom=nom, prenom=prenom or None, telephone=telephone)


def _parse_date_vente(date_str):
    """Accepte yyyy-MM-dd (ISO) ou dd/MM/yyyy (ancien format), retourne un objet date."""
    from datetime import datetime
    if not date_str:
        return timezone.now().date()
    date_str = date_str.replace('\xa0', ' ').strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(date_str[:10], fmt).date()
        except ValueError:
            continue
    return timezone.now().date()


def _parse_datetime_vente(date_str):
    """Comme _parse_date_vente mais renvoie un datetime timezone-aware,
    pour les champs DateTimeField (ex: Commande.date)."""
    from datetime import datetime
    return timezone.make_aware(datetime.combine(_parse_date_vente(date_str), datetime.min.time()))


def _borne_fin_journee(date_str):
    """Retourne la date (ISO) du lendemain de date_str, pour filtrer un
    DateTimeField avec 'date__lt' plutot que 'date__lte'/'date__lte' :
    Commande.date a une heure, donc date__lte=dateFin (interprete comme
    dateFin 00:00:00) exclurait les ventes faites plus tard dans la journee.
    On evite aussi le lookup '__date' (fonction SQL custom sur SQLite) qui
    peut lever une erreur selon le format de stockage des dates."""
    from datetime import datetime, timedelta
    if not date_str:
        return None
    # Datetime avec fuseau : une date seule (« 2026-12-07 ») sur un DateTimeField
    # déclenchait « received a naive datetime » dans le journal du serveur.
    return timezone.make_aware(datetime.combine(_parse_date_vente(date_str) + timedelta(days=1), datetime.min.time()))


def _apporteur_de_vente(valeur):
    """Apporteur choisi à la vente (de l'entreprise courante) ; inconnu = aucun, sans refuser la vente."""
    from .models import Apporteur
    try:
        return Apporteur.objects.filter(pk=int(valeur)).first() if valeur else None
    except (TypeError, ValueError):
        return None


def _refus_sync_vente(request, id_local, raison):
    """Refus d'une vente synchronisée : la raison est écrite dans le journal
    du serveur (sinon seul « Bad Request » y apparaît)."""
    logger_ventes.warning("Vente %s refusée (%s, %s) : %s", id_local or '?', request.user.username,
                          getattr(getattr(request, 'entreprise', None), 'nom', '?'), raison)
    return JsonResponse({"success": False, "message": raison}, status=400)


def sync_ventes(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Méthode non autorisée"}, status=405)

    id_local = None
    try:
        vente = json.loads(request.body)  # une seule vente envoyée
        # Correction double-sérialisation : si vente est une string, on la parse à nouveau
        if isinstance(vente, str):
            vente = json.loads(vente)
        if not vente or not isinstance(vente, dict):
            return _refus_sync_vente(request, None, "données invalides")

        user_id = int(vente.get("user")) if vente.get("user") else request.user.id
        id_local = vente.get("id_local")
        client_id = vente.get("client")

        # Vente faite (hors-ligne) pour une autre entreprise que celle de la
        # session : on ne la refuse pas, elle reste en attente sur le poste.
        entreprise_vente = vente.get("entreprise")
        if entreprise_vente and request.entreprise and str(entreprise_vente) != str(request.entreprise.pk):
            logger_ventes.warning("Vente %s mise en attente (%s) : faite pour l'entreprise n° %s, session sur %s",
                                  id_local or '?', request.user.username, entreprise_vente, request.entreprise.nom)
            return JsonResponse({"success": False, "attente": True, "message": (
                "Cette vente a été faite pour une autre entreprise que celle ouverte actuellement. "
                "Elle sera envoyée quand vous serez connecté sur cette entreprise."
            )}, status=409)

        if vente.get("typePayement") == "Pret":
            client = Client.objects.filter(id=int(client_id)).first() if client_id else None
            if client is None:
                return _refus_sync_vente(request, id_local, "Client du prêt introuvable dans cette entreprise.")
        else:
            client = None

        # user_id vient du client (poste hors-ligne) : on le restreint aux
        # comptes de l'entreprise courante pour ne jamais attribuer une vente
        # a un utilisateur d'une autre entreprise cliente du Saas.
        vendeur = utilisateur_de_entreprise(request, user_id)
        if vendeur is None:
            return _refus_sync_vente(request, id_local, "Utilisateur introuvable pour cette entreprise.")

        if id_local and Commande.objects.filter(client_uid=id_local).exists():
            # Deja synchronisee (rejeu apres coupure reseau juste apres un
            # premier succes cote serveur) : on repond succes pour que le
            # client la retire de la file, sans la recreer en double.
            return JsonResponse({"success": True, "message": "Vente déjà synchronisée"})

        # Produits inconnus dans cette entreprise (supprimés depuis, ou liste
        # de produits d'une autre entreprise restée en mémoire sur le poste) :
        # refus clair au lieu d'une erreur, la vente n'est pas enregistrée.
        lignes_vente = [l for l in vente.get("lignes", []) if isinstance(l, dict)]
        ids_produits = {int(l["produit_id"]) for l in lignes_vente if str(l.get("produit_id", "")).isdigit()}
        connus = set(Produit.objects.filter(id__in=ids_produits).values_list('id', flat=True))
        inconnus = [l for l in lignes_vente if not str(l.get("produit_id", "")).isdigit() or int(l["produit_id"]) not in connus]
        if inconnus:
            noms = ", ".join(f"{l.get('nom') or 'produit'} (n° {l.get('produit_id')})" for l in inconnus)
            return _refus_sync_vente(request, id_local, (
                f"Produit(s) introuvable(s) dans « {getattr(request.entreprise, 'nom', '')} » : {noms}. "
                "Le produit a peut-être été supprimé : la vente n'a pas été enregistrée."
            ))

        depassements = depassements_quantite_max(
            (item.get("produit_id"), item.get("quantite")) for item in vente.get("lignes", [])
        )
        if depassements:
            return _refus_sync_vente(request, id_local, message_quantite_max(depassements))

        client_special = _get_or_create_client_special(
            vente.get("clientSpecialNom"),
            vente.get("clientSpecialPrenom"),
            vente.get("clientSpecialTelephone"),
        )

        # Toute la creation (commande + lignes + stock + pret/versement) est
        # atomique : si une ligne echoue en cours de route (produit
        # introuvable...), on ne doit pas laisser une Commande partielle en
        # base — un retry ulterieur du meme id_local la retrouverait via le
        # controle anti-doublon ci-dessus et repondrait "deja synchronisee"
        # sans que la vente ait jamais ete correctement enregistree.
        with transaction.atomic():
            montant_sans_remise = vente.get("montant", 0) + vente.get("remise", 0)
            commande = Commande.objects.create(
                user=vendeur,
                client =  client,
                clientSpecial = client_special,
                montant=montant_sans_remise,
                remise=vente.get("remise", 0),
                date = _parse_datetime_vente(vente.get("date")),
                #date = date(2025, 10, 14),  # Pour test
                typeVente=vente.get("typeVente"),
                typePayement=vente.get("typePayement", "Espece"),
                montantAchat=0,
                client_uid=id_local,  # Stocke l'ID local du client (si nécessaire pour le suivi
                apporteur=_apporteur_de_vente(vente.get("apporteur")),
            )

            montant_achat = 0

            for item in vente.get("lignes", []):
                produit = Produit.objects.get(id=int(item["produit_id"]))
                quantite = int(item["quantite"])
                prix = int(item["prix"])

                # décrémenter le stock
                produit.quantite -= quantite
                produit.save()

                CommandeProduit.objects.create(
                    commande=commande,
                    produit=produit,
                    quantite=quantite,
                    prix=prix,
                    date=_parse_date_vente(vente.get("date")),
                )

                montant_achat += produit.prixAchat * quantite

            commande.montantAchat = montant_achat
            commande.save()

            if vente.get("typePayement") == "Pret" and client_id:
                montant_total = vente.get("montant") or 0
                try:
                    montant_verse = int(vente.get("montantVerse") or 0)
                except (TypeError, ValueError):
                    montant_verse = 0
                montant_verse = max(0, min(montant_verse, montant_total))
                montant_restant = montant_total - montant_verse

                if montant_verse > 0:
                    VersementClient.objects.create(
                        client=client,
                        montant=montant_verse,
                        date=_parse_date_vente(vente.get("date")),
                        user=vendeur,
                    )

                if montant_restant > 0:
                    PretClient.objects.create(
                        client=client,
                        montant=montant_restant,
                        date=_parse_date_vente(vente.get("date")),
                        dateEcheance=_parse_date_vente(vente.get("dateEcheance")),
                        commande=commande,
                        commentaire=vente.get("commentaire"),
                        user=vendeur,
                    )

        return JsonResponse({"success": True, "message": "✅ Vente synchronisée avec succès !"})

    except IntegrityError:
        # Même vente envoyée en même temps par deux onglets / deux sondages :
        # l'autre envoi l'a déjà enregistrée (contrainte unique sur client_uid).
        if id_local and Commande.objects.filter(client_uid=id_local).exists():
            return JsonResponse({"success": True, "message": "Vente déjà synchronisée"})
        import traceback
        logger_ventes.warning("Synchronisation de vente en échec (%s) :\n%s", request.user.username, traceback.format_exc())
        return JsonResponse({"success": False, "error": "Erreur d'enregistrement de la vente"}, status=400)
    except Exception as e:
        import traceback
        logger_ventes.warning("Synchronisation de vente en échec (%s) :\n%s", request.user.username, traceback.format_exc())
        return JsonResponse({"success": False, "error": str(e), "traceback": traceback.format_exc()}, status=400)


# ============================================================
# PORTAIL CLIENT : commandes a distance, suivi, versements, solde
# ============================================================

@client_required
def portail_accueil(request):
    client = request.user.client_profile
    solde = totaux_dette_client(client)['solde']
    nombre_commandes = Commande.objects.filter(client=client).count()
    demandes_en_attente = client.demandes_commande.filter(statut='En attente').count()
    dernieres_demandes = client.demandes_commande.order_by('-date', '-id')[:5]
    return render(request, 'CommercialSoft/portail/accueil.html', {
        'client': client,
        'nombre_commandes': nombre_commandes,
        'demandes_en_attente': demandes_en_attente,
        'solde': solde,
        'dernieres_demandes': dernieres_demandes,
    })


@client_required
def portail_produits(request):
    produits = Produit.objects.filter(quantite__gt=0).order_by('libelle')
    return render(request, 'CommercialSoft/portail/produits.html', {'produits': produits})


@client_required
@require_POST
def portail_commande_creer(request):
    client = request.user.client_profile
    try:
        produits_data = json.loads(request.POST.get('jsonDataInput', '[]'))
    except json.JSONDecodeError:
        produits_data = []

    if not produits_data:
        messages.error(request, "Veuillez sélectionner au moins un produit.")
        return redirect('portail_produits')

    with transaction.atomic():
        demande = CommandeClient.objects.create(
            entreprise=client.entreprise,
            client=client,
            commentaire=request.POST.get('commentaire') or None,
        )
        for item in produits_data:
            produit_id = item.get('id')
            quantite = int(item.get('quantite', 0))
            if not produit_id or quantite <= 0:
                continue
            try:
                produit = Produit.objects.get(id=produit_id)
            except Produit.DoesNotExist:
                continue
            CommandeClientProduit.objects.get_or_create(
                entreprise=client.entreprise,
                demande=demande,
                produit=produit,
                defaults={'quantiteDemandee': quantite, 'prixUnitaire': produit.prixDetail},
            )

    messages.success(request, "Votre commande a été envoyée. Elle sera traitée par notre équipe.")
    return redirect('portail_commande_detail', pk=demande.pk)


def _parse_date_filtre(valeur):
    from datetime import datetime as _datetime
    try:
        return _datetime.strptime(valeur, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


@client_required
def portail_mes_commandes(request):
    demandes = request.user.client_profile.demandes_commande.order_by('-date', '-id')

    statut = request.GET.get('statut', '')
    date_debut = request.GET.get('date_debut', '')
    date_fin = request.GET.get('date_fin', '')

    if statut in ('En attente', 'Traitee', 'Rejetee'):
        demandes = demandes.filter(statut=statut)
    if _parse_date_filtre(date_debut):
        demandes = demandes.filter(date__gte=date_debut)
    if _parse_date_filtre(date_fin):
        demandes = demandes.filter(date__lte=date_fin)

    return render(request, 'CommercialSoft/portail/commandes.html', {
        'demandes': demandes,
        'statut': statut,
        'date_debut': date_debut,
        'date_fin': date_fin,
    })


@client_required
def portail_commande_detail(request, pk):
    demande = get_object_or_404(CommandeClient, pk=pk, client=request.user.client_profile)
    lignes = list(demande.lignes.select_related('produit'))
    total_facture = 0
    if demande.statut == 'Traitee':
        for ligne in lignes:
            ligne.sous_total = (ligne.quantiteAcceptee or 0) * ligne.prixUnitaire
            total_facture += ligne.sous_total
    produits = []
    if demande.statut == 'En attente':
        produits = Produit.objects.filter(entreprise=request.entreprise, quantite__gt=0).order_by('libelle')
    return render(request, 'CommercialSoft/portail/commande_detail.html', {
        'demande': demande,
        'lignes': lignes,
        'total_facture': total_facture,
        'boutique': request.entreprise,
        'produits': produits,
    })


@client_required
@require_POST
def portail_commande_ajouter_produit(request, pk):
    client = request.user.client_profile
    demande = get_object_or_404(CommandeClient, pk=pk, client=client)

    if demande.statut != 'En attente':
        messages.error(request, "Cette commande a déjà été traitée, vous ne pouvez plus la modifier.")
        return redirect('portail_commande_detail', pk=pk)

    produit_id = request.POST.get('produit_id')
    try:
        quantite = int(request.POST.get('quantite', 0))
    except (TypeError, ValueError):
        quantite = 0

    if not produit_id or quantite <= 0:
        messages.error(request, "Veuillez sélectionner un produit et une quantité valide.")
        return redirect('portail_commande_detail', pk=pk)

    produit = get_object_or_404(Produit, id=produit_id, entreprise=client.entreprise)

    ligne, created = CommandeClientProduit.objects.get_or_create(
        entreprise=client.entreprise,
        demande=demande,
        produit=produit,
        defaults={'quantiteDemandee': quantite, 'prixUnitaire': produit.prixDetail},
    )
    if not created:
        ligne.quantiteDemandee += quantite
        ligne.save(update_fields=['quantiteDemandee'])

    messages.success(request, "Produit ajouté à votre commande.")
    return redirect('portail_commande_detail', pk=pk)


@client_required
@require_POST
def portail_commande_retirer_produit(request, pk, ligne_id):
    client = request.user.client_profile
    demande = get_object_or_404(CommandeClient, pk=pk, client=client)

    if demande.statut != 'En attente':
        messages.error(request, "Cette commande a déjà été traitée, vous ne pouvez plus la modifier.")
        return redirect('portail_commande_detail', pk=pk)

    ligne = get_object_or_404(CommandeClientProduit, pk=ligne_id, demande=demande)

    if demande.lignes.count() <= 1:
        messages.error(request, "Une commande doit contenir au moins un produit.")
        return redirect('portail_commande_detail', pk=pk)

    ligne.delete()
    messages.success(request, "Produit retiré de votre commande.")
    return redirect('portail_commande_detail', pk=pk)


@client_required
def portail_facture_pdf(request, pk):
    demande = get_object_or_404(CommandeClient, pk=pk, client=request.user.client_profile, statut='Traitee')
    lignes = list(demande.lignes.select_related('produit'))
    total_facture = 0
    for ligne in lignes:
        ligne.sous_total = (ligne.quantiteAcceptee or 0) * ligne.prixUnitaire
        total_facture += ligne.sous_total
    context = {
        'demande': demande,
        'lignes': lignes,
        'total_facture': total_facture,
        'boutique': request.entreprise,
    }
    return generate_pdf_response_vrais("CommercialSoft/portail/factureA4.html", context)


@client_required
def portail_versements(request):
    a_filtre = bool(request.GET)
    date_debut = request.GET.get('date_debut', '')
    date_fin = request.GET.get('date_fin', '')

    if a_filtre:
        versements = request.user.client_profile.versements.order_by('-date', '-id')
        if _parse_date_filtre(date_debut):
            versements = versements.filter(date__gte=date_debut)
        if _parse_date_filtre(date_fin):
            versements = versements.filter(date__lte=date_fin)
        total_versements = versements.aggregate(total=Sum('montant'))['total'] or 0
    else:
        versements = VersementClient.objects.none()
        total_versements = 0

    return render(request, 'CommercialSoft/portail/versements.html', {
        'versements': versements,
        'total_versements': total_versements,
        'date_debut': date_debut,
        'date_fin': date_fin,
        'a_filtre': a_filtre,
    })


# ============================================================
# GESTION DES DEMANDES DE COMMANDE PAR LE PERSONNEL (validation/rejet)
# ============================================================

@login_required
@permission_required('CommercialSoft.add_commande')
def demandes_commande_liste(request):
    demandes = (
        CommandeClient.objects.select_related('client')
        .filter(statut='En attente')
        .annotate(nb_lignes=Count('lignes'))
        .order_by('-date', '-id')
    )
    en_attente = demandes.count()
    paginated = paginer(request, demandes)
    return render(request, 'CommercialSoft/demandesCommande.html', {
        'demandes': paginated,
        'en_attente': en_attente,
    })


@login_required
@permission_required('CommercialSoft.add_commande')
def demandes_commande_historique(request):
    demandes = (
        CommandeClient.objects.select_related('client')
        .annotate(nb_lignes=Count('lignes'))
        .order_by('-date', '-id')
    )

    statut = request.GET.get('statut', '')
    date_debut = request.GET.get('date_debut', '')
    date_fin = request.GET.get('date_fin', '')
    client_id = request.GET.get('client', '')

    if statut in ('En attente', 'Traitee', 'Rejetee'):
        demandes = demandes.filter(statut=statut)
    if _parse_date_filtre(date_debut):
        demandes = demandes.filter(date__gte=date_debut)
    if _parse_date_filtre(date_fin):
        demandes = demandes.filter(date__lte=date_fin)
    if client_id.isdigit():
        demandes = demandes.filter(client_id=client_id)

    clients = Client.objects.filter(demandes_commande__isnull=False).distinct().order_by('nom')

    paginated = paginer(request, demandes)

    querystring = request.GET.copy()
    querystring.pop('page', None)

    return render(request, 'CommercialSoft/demandesCommandeHistorique.html', {
        'demandes': paginated,
        'statut': statut,
        'date_debut': date_debut,
        'date_fin': date_fin,
        'client_id': client_id,
        'clients': clients,
        'querystring': querystring.urlencode(),
    })


@login_required
@permission_required('CommercialSoft.add_commande')
def demandes_commande_traiter(request, pk):
    demande = get_object_or_404(CommandeClient, pk=pk)
    lignes = list(demande.lignes.select_related('produit'))

    if request.method == 'POST':
        if demande.statut != 'En attente':
            messages.error(request, "Cette demande a déjà été traitée.")
            return redirect('demandes_commande_liste')

        action = request.POST.get('action')

        if action == 'rejeter':
            demande.statut = 'Rejetee'
            demande.traitePar = request.user
            demande.dateTraitement = timezone.now()
            demande.motifRejet = request.POST.get('motifRejet', '').strip() or None
            demande.save()
            messages.success(request, "Demande rejetée.")
            return redirect('demandes_commande_liste')

        typeVente = request.POST.get('typeVente', 'detail')
        typePayement = request.POST.get('typePayement', 'Espece')
        remise = int(request.POST.get('remise') or 0)

        quantites_acceptees = {}
        prix_retenus = {}
        for ligne in lignes:
            quantite = int(request.POST.get(f'quantite_{ligne.id}') or 0)
            quantites_acceptees[ligne.id] = max(0, min(quantite, ligne.produit.quantite))
            prix = int(request.POST.get(f'prix_{ligne.id}') or 0)
            prix_retenus[ligne.id] = prix if prix > 0 else ligne.prixUnitaire

        if not any(quantites_acceptees.values()):
            messages.error(request, "Aucune quantité acceptée : la demande n'a pas été validée.")
            return redirect('demandes_commande_traiter', pk=pk)

        with transaction.atomic():
            commande = Commande.objects.create(
                user=request.user,
                client=demande.client,
                montant=0,
                remise=remise,
                typeVente=typeVente,
                typePayement=typePayement,
                montantAchat=0,
            )

            montant_total = 0
            montant_achat = 0

            for ligne in lignes:
                quantite_acceptee = quantites_acceptees[ligne.id]
                ligne.quantiteAcceptee = quantite_acceptee
                ligne.prixUnitaire = prix_retenus[ligne.id]
                ligne.save()

                if quantite_acceptee <= 0:
                    continue

                produit = ligne.produit
                produit.quantite -= quantite_acceptee
                produit.save()

                CommandeProduit.objects.create(
                    commande=commande,
                    produit=produit,
                    quantite=quantite_acceptee,
                    prix=ligne.prixUnitaire,
                )

                montant_total += ligne.prixUnitaire * quantite_acceptee
                montant_achat += produit.prixAchat * quantite_acceptee

            commande.montant = montant_total
            commande.montantAchat = montant_achat
            commande.save()

            if typePayement == 'Pret':
                PretClient.objects.create(
                    client=demande.client,
                    montant=commande.montant,
                    dateEcheance=timezone.now().date(),
                    payer='Non',
                    commande=commande,
                    user=request.user,
                )

            demande.statut = 'Traitee'
            demande.commande = commande
            demande.traitePar = request.user
            demande.dateTraitement = timezone.now()
            demande.save()

        messages.success(request, "Demande validée : la vente a été enregistrée.")
        return redirect('commerce_recu', pk=commande.id)

    return render(request, 'CommercialSoft/demandeCommandeTraiter.html', {
        'demande': demande,
        'lignes': lignes,
    })


# ============================================================
# CREATION DU COMPTE PORTAIL D'UN CLIENT (par le gerant)
# ============================================================

@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@permission_required('CommercialSoft.change_client')
def client_compte_creer(request, pk):
    client = get_object_or_404(Client, pk=pk)

    if request.method == 'POST':
        if client.user_id:
            messages.error(request, "Ce client possède déjà un compte portail.")
            return redirect('commerce_listeClient')

        username = request.POST.get('username', '').strip()
        password1 = request.POST.get('password1', '')
        password2 = request.POST.get('password2', '')

        if not username or not password1:
            messages.error(request, "Nom d'utilisateur et mot de passe requis.")
        elif password1 != password2:
            messages.error(request, "Les mots de passe ne correspondent pas.")
        elif User.objects.filter(username=username).exists():
            messages.error(request, "Ce nom d'utilisateur est déjà utilisé.")
        else:
            user = User.objects.create_user(
                username=username, password=password1, is_staff=False,
                entreprise=request.entreprise,
            )
            groupe_client, _ = Group.objects.get_or_create(name=GROUPE_CLIENT_BOUTIQUE)
            user.groups.add(groupe_client)
            client.user = user
            client.save()
            messages.success(request, f"Compte portail créé pour {client.nom}.")
            return redirect('commerce_listeClient')

    return render(request, 'CommercialSoft/clientCompte.html', {'client': client})
