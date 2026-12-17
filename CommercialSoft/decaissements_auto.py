"""Décaissements créés automatiquement.

Tout l'argent qui sort de chez le patron passe par la liste des décaissements :
une réception payée en espèces et un paiement fournisseur créent chacun un
décaissement lié. L'argent du patron (Caisse, « Espèce/Banque ») vaut donc :
solde de départ + versements gérant − décaissements.

Une réception en espèces peut aussi être payée, en tout ou en partie, avec la
caisse du jour (argent des gérants) : cette part est enregistrée comme dépense
liée à la réception (elle diminue la caisse du jour), le reste comme décaissement.

Quand la réception ou le paiement est modifié ou supprimé, l'utilisateur
choisit de mettre à jour / supprimer aussi le paiement lié (décaissement / dépense).
"""
from django.db.models import F, Sum

from .models import Categorie_Decaissement, Categorie_Depense, Decaissement, Depense, LivraisonProduit

CATEGORIE_RECEPTION = "Achat fournisseur (réception)"
CATEGORIE_PAIEMENT = "Paiement fournisseur"
CATEGORIE_DEPENSE_RECEPTION = "Achat fournisseur (réception)"
DEPENSE_MAX = 2147483647  # limite du champ Depense.prix


def _categorie(entreprise_id, nom):
    categorie = Categorie_Decaissement.all_objects.filter(entreprise_id=entreprise_id, nom=nom).first()
    if categorie is None:
        categorie = Categorie_Decaissement.all_objects.create(
            entreprise_id=entreprise_id, nom=nom, description="Créée automatiquement")
    return categorie


def _motif_livraison(livraison):
    motif = f"Réception n° {livraison.pk} – {livraison.fournisseur.nom}"
    if livraison.numeroFacture:
        motif += f" (facture {livraison.numeroFacture})"
    return motif[:100]


def _motif_versement(versement):
    return f"Paiement fournisseur – {versement.fournisseur.nom}"[:100]


def _categorie_depense(entreprise_id):
    nom = CATEGORIE_DEPENSE_RECEPTION[:50]
    categorie = Categorie_Depense.all_objects.filter(entreprise_id=entreprise_id, nom=nom).first()
    if categorie is None:
        categorie = Categorie_Depense.all_objects.create(
            entreprise_id=entreprise_id, nom=nom, description="Créée automatiquement")
    return categorie


def part_caisse_valide(montant_caisse, montant):
    """Part payée avec la caisse du jour, ramenée entre 0 et le montant de la réception."""
    try:
        part = int(float(montant_caisse or 0))
    except (TypeError, ValueError):
        part = 0
    return max(0, min(part, int(montant or 0)))


def pour_livraison(livraison, user, montant_caisse=0):
    """Réception payée en espèces (rien pour une fourniture à dette) :
    - montant_caisse : part prise dans la caisse du jour → dépense liée ;
    - le reste, pris dans l'argent du patron (Espèce/Banque) → décaissement lié.
    Renvoie le décaissement créé (ou None)."""
    if livraison.typePayement != 'Espece' or not livraison.montant or livraison.montant <= 0:
        return None
    part_caisse = part_caisse_valide(montant_caisse, livraison.montant)
    if part_caisse > DEPENSE_MAX:
        raise ValueError("Montant trop élevé pour la caisse du jour.")
    if part_caisse:
        Depense.all_objects.create(
            entreprise_id=livraison.entreprise_id, livraison=livraison, user=user,
            categorie=_categorie_depense(livraison.entreprise_id),
            intitule=_motif_livraison(livraison), quantite=1, prix=part_caisse, date=livraison.date,
        )
    part_patron = livraison.montant - part_caisse
    if part_patron <= 0:
        return None
    return Decaissement.all_objects.create(
        entreprise_id=livraison.entreprise_id, livraison=livraison, automatique=True, user=user,
        categorie=_categorie(livraison.entreprise_id, CATEGORIE_RECEPTION),
        motif=_motif_livraison(livraison), montant=part_patron, date=livraison.date,
    )


def pour_versement(versement, user):
    if not versement.montant or versement.montant <= 0:
        return None
    return Decaissement.all_objects.create(
        entreprise_id=versement.entreprise_id, versement_fournisseur=versement, automatique=True, user=user,
        categorie=_categorie(versement.entreprise_id, CATEGORIE_PAIEMENT),
        motif=_motif_versement(versement), montant=versement.montant, date=versement.date,
    )


def lies_livraison(livraison):
    return Decaissement.all_objects.filter(livraison=livraison)


def depenses_livraison(livraison):
    return Depense.all_objects.filter(livraison=livraison)


def a_paiement_lie(livraison):
    """La réception a un décaissement et/ou une dépense (caisse du jour) liés."""
    return lies_livraison(livraison).exists() or depenses_livraison(livraison).exists()


def montants_lies(livraison):
    """(part caisse du jour, part Espèce/Banque) actuellement liées à la réception."""
    caisse = depenses_livraison(livraison).aggregate(t=Sum(F('quantite') * F('prix')))['t'] or 0
    patron = lies_livraison(livraison).aggregate(t=Sum('montant'))['t'] or 0
    return caisse, patron


def supprimer_paiements_livraison(livraison):
    lies_livraison(livraison).delete()
    depenses_livraison(livraison).delete()


def lies_versement(versement):
    return Decaissement.all_objects.filter(versement_fournisseur=versement)


def total_lignes(livraison, sauf=None):
    """Montant de la réception d'après ses lignes (quantité × prix d'achat)."""
    lignes = LivraisonProduit.all_objects.filter(livraison=livraison)
    if sauf is not None:
        lignes = lignes.exclude(pk=sauf)
    return lignes.aggregate(t=Sum(F('quantite') * F('prix')))['t'] or 0


def mettre_a_jour_livraison(livraison, montant):
    """Nouveau total de la réception : la part caisse du jour reste la même (sauf si
    le total devient plus petit), la différence passe sur le décaissement."""
    montant = max(0, int(montant))
    depenses = list(depenses_livraison(livraison))
    caisse = sum(d.quantite * d.prix for d in depenses)
    if depenses and caisse > montant:
        premiere, autres = depenses[0], depenses[1:]
        for d in autres:
            d.delete()
        premiere.quantite, premiere.prix, premiere.date = 1, montant, livraison.date
        premiere.save(update_fields=['quantite', 'prix', 'date'])
        caisse = montant
    reste = montant - caisse
    decaissements = lies_livraison(livraison)
    if decaissements.exists():
        premier = decaissements.order_by('pk').first()
        decaissements.exclude(pk=premier.pk).delete()
        decaissements.update(montant=reste, date=livraison.date)
    elif reste > 0 and depenses:
        Decaissement.all_objects.create(
            entreprise_id=livraison.entreprise_id, livraison=livraison, automatique=True, user=depenses[0].user,
            categorie=_categorie(livraison.entreprise_id, CATEGORIE_RECEPTION),
            motif=_motif_livraison(livraison), montant=reste, date=livraison.date,
        )


def mettre_a_jour_versement(versement):
    lies_versement(versement).update(montant=versement.montant, date=versement.date,
                                     motif=_motif_versement(versement))


def peut_modifier_auto(user, entreprise):
    """Suppression / modification d'un décaissement automatique : réglé par le super-administrateur."""
    if user.is_superuser:
        return True
    if getattr(entreprise, 'modif_decaissement_auto', 'superadmin') == 'administrateur':
        return user.groups.filter(name='Administrateur').exists()
    return False


def choix_coche(request, nom):
    """Case à cocher d'un formulaire de confirmation ; absente du formulaire = oui."""
    if f'{nom}_present' in request.POST:
        return request.POST.get(nom) == 'on'
    return True
