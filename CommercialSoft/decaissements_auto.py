"""Décaissements créés automatiquement.

Tout l'argent qui sort de chez le patron passe par la liste des décaissements :
une réception payée en espèces et un paiement fournisseur créent chacun un
décaissement lié. L'argent du patron (Caisse, « Espèce/Banque ») vaut donc :
solde de départ + versements gérant − décaissements.

Quand la réception ou le paiement est modifié ou supprimé, l'utilisateur
choisit de mettre à jour / supprimer aussi le décaissement lié.
"""
from django.db.models import F, Sum

from .models import Categorie_Decaissement, Decaissement, LivraisonProduit

CATEGORIE_RECEPTION = "Achat fournisseur (réception)"
CATEGORIE_PAIEMENT = "Paiement fournisseur"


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


def pour_livraison(livraison, user):
    """Réception payée en espèces : décaissement lié (rien pour une fourniture à dette)."""
    if livraison.typePayement != 'Espece' or not livraison.montant or livraison.montant <= 0:
        return None
    return Decaissement.all_objects.create(
        entreprise_id=livraison.entreprise_id, livraison=livraison, automatique=True, user=user,
        categorie=_categorie(livraison.entreprise_id, CATEGORIE_RECEPTION),
        motif=_motif_livraison(livraison), montant=livraison.montant, date=livraison.date,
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


def lies_versement(versement):
    return Decaissement.all_objects.filter(versement_fournisseur=versement)


def total_lignes(livraison, sauf=None):
    """Montant de la réception d'après ses lignes (quantité × prix d'achat)."""
    lignes = LivraisonProduit.all_objects.filter(livraison=livraison)
    if sauf is not None:
        lignes = lignes.exclude(pk=sauf)
    return lignes.aggregate(t=Sum(F('quantite') * F('prix')))['t'] or 0


def mettre_a_jour_livraison(livraison, montant):
    lies_livraison(livraison).update(montant=max(0, int(montant)), date=livraison.date)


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
