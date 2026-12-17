from django.db import models
from django.contrib.auth.models import AbstractUser, Group, Permission, User
from django.utils import timezone
from django.conf import settings
from django.core.validators import RegexValidator

from tenants.models import TenantScopedModel
# Create your models here.




class Fournisseur(TenantScopedModel):
    nom=models.CharField(max_length=100)
    adresse=models.CharField(max_length=30)
    telephone=models.CharField(max_length=20)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'nom'], name='fournisseur_nom_unique_par_entreprise'),
        ]

    def __str__(self):
        return self.nom


class Categorie(TenantScopedModel):
    nom=models.CharField(max_length=30)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'nom'], name='categorie_nom_unique_par_entreprise'),
        ]

    def __str__(self):
        return self.nom


class Produit(TenantScopedModel):
    codebare=models.CharField(max_length=100, null=True, blank=True)
    categorie=models.ForeignKey(Categorie, on_delete=models.SET_NULL, null=True, blank=True)
    libelle=models.CharField(max_length=60)
    quantite=models.IntegerField()
    prixAchat=models.DecimalField(max_digits=30, decimal_places=0)
    prixEnGros=models.DecimalField(max_digits=30, decimal_places=0)
    prixDetail=models.DecimalField(max_digits=30, decimal_places=0)
    autrePrix=models.DecimalField(max_digits=30, decimal_places=0, default=0)
    date=models.DateField(default=timezone.now)
    datePeremption=models.DateField(default=timezone.now)
    perissable=models.BooleanField(default=True, verbose_name="Périssable (a une date de péremption)")
    quantiteMaxVente=models.PositiveIntegerField(
        null=True, blank=True,
        verbose_name="Quantité maximale par vente",
        help_text="Au-delà, la vente est refusée. Vide = pas de limite.",
    )
    seuil=models.PositiveIntegerField(default=0)
    commentaire=models.CharField(max_length=60, null=True, blank=True)
    quantiteTotal=models.PositiveBigIntegerField(default=0)
    special=models.BooleanField(default=False, verbose_name="Produit special (infos client requises a la vente)")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'codebare'], name='produit_codebare_unique_par_entreprise'),
            models.UniqueConstraint(fields=['entreprise', 'libelle'], name='produit_libelle_unique_par_entreprise'),
        ]
        indexes = [
            models.Index(fields=['entreprise', 'datePeremption'], name='produit_entr_peremption_idx'),
        ]

    def __str__(self):
        return self.libelle


class Livraison(TenantScopedModel):
    fournisseur=models.ForeignKey(Fournisseur, on_delete=models.CASCADE)
    date=models.DateField(default=timezone.now, db_index=True)
    montant=models.BigIntegerField()
    numeroFacture=models.CharField(max_length=20, blank=True, null=True)
    typePayement=models.CharField(max_length=15, default="Espece", choices=[('Espece','Espece'),('Pret','Pret')])
    # pour la gestion hors ligne
    client_uid = models.CharField(max_length=64, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'client_uid'], name='livraison_client_uid_unique_par_entreprise'),
        ]
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='livraison_entr_date_idx'),
        ]

    def __str__(self):
        return self.fournisseur.nom


class LivraisonProduit(TenantScopedModel):
    livraison=models.ForeignKey(Livraison, on_delete=models.CASCADE)
    produit=models.ForeignKey(Produit, on_delete=models.CASCADE)
    quantite=models.PositiveIntegerField()
    prix=models.PositiveBigIntegerField()
    prixEnGros=models.PositiveBigIntegerField(default=0, blank=True)
    prixDetail=models.PositiveBigIntegerField()
    peremption=models.DateField(null=True, blank=True)


class Societe(TenantScopedModel):
    nom=models.CharField(max_length=100)
    adresse=models.CharField(max_length=100, null=True, blank=True)
    telephone=models.CharField(max_length=20)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'nom'], name='societe_nom_unique_par_entreprise'),
        ]

    def __str__(self):
        return self.nom


class Client(TenantScopedModel):
    societe=models.ForeignKey(Societe, on_delete=models.CASCADE, null=True)
    nom=models.CharField(max_length=70)
    telephone=models.CharField(max_length=20,null=True,blank=True)
    adresse=models.CharField(max_length=30, null=True, blank=True)
    email=models.EmailField(max_length=50, null=True, blank=True)
    matricule=models.CharField(max_length=20,null=True, blank=True)
    pourcentage=models.PositiveSmallIntegerField()
    detteMaximale=models.PositiveBigIntegerField()
    # Compte du portail client, cree et lie par le gerant
    user=models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='client_profile')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'nom'], name='client_nom_unique_par_entreprise'),
        ]

    def __str__(self):
        return self.nom


class ClientSpecial(TenantScopedModel):
    """Acheteur d'un produit special (table distincte des clients habituels)."""
    nom=models.CharField(max_length=70)
    prenom=models.CharField(max_length=70, null=True, blank=True)
    telephone=models.CharField(max_length=20, validators=[RegexValidator(r'^\d+$', "Le telephone doit contenir uniquement des chiffres.")])

    def __str__(self):
        return f"{self.nom} {self.prenom}".strip() if self.prenom else self.nom


class Commande(TenantScopedModel):
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    client=models.ForeignKey(Client, on_delete=models.SET_NULL, null=True)
    clientSpecial=models.ForeignKey(ClientSpecial, on_delete=models.SET_NULL, null=True, blank=True, related_name='achats')
    montant=models.PositiveBigIntegerField()
    remise=models.PositiveBigIntegerField(default=0)
    date=models.DateTimeField(default=timezone.now, db_index=True)
    typeVente=models.CharField(max_length=15, default="detail", choices=[('detail','Detail'),('en gros','En gros')])
    typePayement=models.CharField(max_length=20, default="Espece", choices=[('Espece','Espece'),('Pret','Pret'),('Don','Don'),('Orange Money','Orange Money')])
    montantAchat=models.PositiveBigIntegerField()
    # pour la gestion hors ligne
    client_uid = models.CharField(max_length=64, null=True, blank=True)
    # Personne qui a envoyé le client (prescripteur...), choisie discrètement à la vente
    apporteur = models.ForeignKey('Apporteur', on_delete=models.SET_NULL, null=True, blank=True, related_name='ventes')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'client_uid'], name='commande_client_uid_unique_par_entreprise'),
        ]
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='commande_entr_date_idx'),
        ]

    def __str__(self):
        return str(self.montant)


class CommandeProduit(TenantScopedModel):
    produit=models.ForeignKey(Produit, on_delete=models.CASCADE, null=True)
    commande=models.ForeignKey(Commande, on_delete=models.CASCADE)
    quantite=models.PositiveIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    prix=models.PositiveBigIntegerField()

    class Meta:
        unique_together = ['produit', 'commande']
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='commandeproduit_entr_date_idx'),
        ]


class CommandeClient(TenantScopedModel):
    """Demande de commande passee par un client depuis le portail.
    Reste 'En attente' tant qu'un employe n'a pas verifie les quantites
    disponibles et valide; la validation declenche la vente reelle (Commande)."""
    client=models.ForeignKey(Client, on_delete=models.CASCADE, related_name='demandes_commande')
    date=models.DateField(default=timezone.now, db_index=True)
    statut=models.CharField(max_length=15, default='En attente', choices=[
        ('En attente', 'En attente'),
        ('Traitee', 'Traitee'),
        ('Rejetee', 'Rejetee'),
    ])
    commentaire=models.CharField(max_length=200, null=True, blank=True)
    motifRejet=models.TextField(max_length=500, null=True, blank=True)
    commande=models.OneToOneField(Commande, on_delete=models.SET_NULL, null=True, blank=True, related_name='demande_origine')
    traitePar=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='demandes_traitees')
    dateTraitement=models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='commandeclient_entr_date_idx'),
        ]

    def __str__(self):
        return f"Demande #{self.id} - {self.client.nom}"


class CommandeClientProduit(TenantScopedModel):
    demande=models.ForeignKey(CommandeClient, on_delete=models.CASCADE, related_name='lignes')
    produit=models.ForeignKey(Produit, on_delete=models.CASCADE)
    quantiteDemandee=models.PositiveIntegerField()
    quantiteAcceptee=models.PositiveIntegerField(null=True, blank=True)
    prixUnitaire=models.PositiveBigIntegerField()

    class Meta:
        unique_together = ['demande', 'produit']


class Categorie_Depense(TenantScopedModel):
    nom=models.CharField(max_length=50)
    description=models.CharField(max_length=50, null=True, blank=True)

    def __str__(self):
        return self.nom




class Depense(TenantScopedModel):
    intitule=models.CharField(max_length=100)
    quantite=models.PositiveIntegerField()
    prix=models.PositiveIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    categorie=models.ForeignKey(Categorie_Depense, on_delete=models.CASCADE)
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    # Part d'une réception en espèces payée avec la caisse du jour (gérants)
    livraison = models.ForeignKey('Livraison', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='depenses_auto')

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='depense_entr_date_idx'),
        ]




class Categorie_Decaissement(TenantScopedModel):
    nom=models.CharField(max_length=50)
    description=models.CharField(max_length=50, null=True, blank=True)

    def __str__(self):
        return self.nom




class Decaissement(TenantScopedModel):
    motif=models.CharField(max_length=100)
    montant=models.PositiveBigIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    categorie=models.ForeignKey(Categorie_Decaissement, on_delete=models.CASCADE)
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    # Décaissement créé automatiquement pour une réception en espèces ou un paiement fournisseur
    livraison = models.ForeignKey('Livraison', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='decaissements_auto')
    versement_fournisseur = models.ForeignKey('VersementFournisseur', on_delete=models.SET_NULL, null=True, blank=True,
                                              related_name='decaissements_auto')
    automatique = models.BooleanField(default=False)

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='decaissement_entr_date_idx'),
        ]




class VersementClient(TenantScopedModel):
    client=models.ForeignKey(Client, on_delete=models.CASCADE, related_name='versements')
    montant=models.BigIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    typePayement=models.CharField(max_length=15, default="Espece", choices=[('Espece','Espece'),('Orange Money','Orange Money'),('Banque','Banque')])

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='versementclient_entr_date_idx'),
        ]




class AnnulationDetteClient(TenantScopedModel):
    """Part de la dette d'un client abandonnée par l'entreprise (geste
    commercial, accord...). Réduit le solde du client sans être un paiement :
    aucun argent n'entre en caisse, donc jamais compté dans le bilan."""
    client=models.ForeignKey(Client, on_delete=models.CASCADE, related_name='annulations')
    montant=models.BigIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    motif=models.CharField(max_length=200)
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='annuldette_entr_date_idx'),
        ]




class PretClient(TenantScopedModel):
    client=models.ForeignKey(Client, on_delete=models.SET_NULL, null=True, related_name='prets')
    montant=models.BigIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    dateEcheance=models.DateField(default=timezone.now)
    payer=models.CharField(max_length=5, choices=[('Non','Non'),('Oui','Oui')], default='Non')
    commande=models.ForeignKey(Commande, on_delete=models.SET_NULL, null=True, blank=True)
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    commentaire=models.CharField(max_length=50, null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='pretclient_entr_date_idx'),
        ]





class DetteFournisseur(TenantScopedModel):
    fournisseur=models.ForeignKey(Fournisseur, on_delete=models.CASCADE, related_name='detteFournisseur')
    montant=models.BigIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    facture=models.ForeignKey(Livraison, on_delete=models.CASCADE, related_name='livraison', null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='dettefournisseur_entr_date_idx'),
        ]


class VersementFournisseur(TenantScopedModel):
    fournisseur=models.ForeignKey(Fournisseur, on_delete=models.CASCADE, related_name='versementFournisseur')
    montant=models.BigIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    typePayement=models.CharField(max_length=15, default="Espece", choices=[('Espece','Espece'),('Orange Money','Orange Money'),('Banque','Banque')])

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='versementfourn_entr_date_idx'),
        ]


class VersementGerant(TenantScopedModel):
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    montant=models.BigIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    commentaire=models.CharField(max_length=200, null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='versementgerant_entr_date_idx'),
        ]


class Retour(TenantScopedModel):
    produit=models.ForeignKey(Produit, on_delete=models.CASCADE)
    quantite=models.PositiveIntegerField()
    date=models.DateField(default=timezone.now, db_index=True)
    user=models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    prix=models.PositiveBigIntegerField()

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'date'], name='retour_entr_date_idx'),
        ]

    def __str__(self):
        return f"{self.produit.libelle} - {self.quantite} - {self.date}"


class ImportJournal(TenantScopedModel):
    """Trace chaque import d'un export 'main' vers cette entreprise : sert de
    garde-fou anti double-import (meme empreinte deja importee) et de journal
    d'audit consultable."""
    empreinte_sha256 = models.CharField(max_length=64, db_index=True)
    importe_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    date_import = models.DateTimeField(default=timezone.now)
    rapport = models.JSONField(default=dict)

    class Meta:
        indexes = [
            models.Index(fields=['entreprise', 'empreinte_sha256'], name='importjournal_empreinte_idx'),
        ]

    def __str__(self):
        return f"Import {self.empreinte_sha256[:8]} vers {self.entreprise} le {self.date_import:%d/%m/%Y}"



class CorrespondanceImportTable(TenantScopedModel):
    """Export/import par table entre entreprises : n° d'une ligne dans
    l'entreprise source -> n° de la ligne copiée dans l'entreprise cible.
    Permet de rattacher les tables liées (ex. lignes de vente -> ventes) et
    de mettre à jour au lieu de dupliquer lors d'un nouvel import."""
    source = models.CharField(max_length=120)
    modele = models.CharField(max_length=60)
    id_source = models.BigIntegerField()
    id_cible = models.BigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'source', 'modele', 'id_source'], name='correspondance_import_table_unique'),
        ]


# ---------------------------------------------------------------------------
# Inventaire par comptage (saisi comme une réception, depuis plusieurs postes)
# ---------------------------------------------------------------------------
class Inventaire(TenantScopedModel):
    OUVERT, CLOTURE = 'ouvert', 'cloture'
    libelle = models.CharField(max_length=100)
    date = models.DateField(default=timezone.localdate)
    statut = models.CharField(max_length=10, default=OUVERT,
                              choices=[(OUVERT, 'Ouvert'), (CLOTURE, 'Clôturé')])
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='inventaires_crees')
    date_creation = models.DateTimeField(auto_now_add=True)
    cloture_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='inventaires_clotures')
    date_cloture = models.DateTimeField(null=True, blank=True)
    # Choix fait à la clôture pour les produits que personne n'a comptés
    NON_COMPTES_ZERO, NON_COMPTES_THEORIQUE, NON_COMPTES_VALEUR = 'zero', 'theorique', 'valeur'
    non_comptes = models.CharField(max_length=10, blank=True, default='', choices=[
        (NON_COMPTES_ZERO, 'Stock mis à 0'),
        (NON_COMPTES_THEORIQUE, 'Stock théorique maintenu'),
        (NON_COMPTES_VALEUR, 'Stock fixé à une valeur'),
    ])
    valeur_non_comptes = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ['-date', '-id']

    @property
    def est_ouvert(self):
        return self.statut == self.OUVERT

    def __str__(self):
        return self.libelle


class InventaireStock(TenantScopedModel):
    """Stock théorique (et prix) de chaque produit, figé à la création de
    l'inventaire. quantite_reelle est remplie à la clôture."""
    inventaire = models.ForeignKey(Inventaire, on_delete=models.CASCADE, related_name='stocks')
    produit = models.ForeignKey(Produit, on_delete=models.CASCADE)
    quantite_theorique = models.IntegerField()
    quantite_reelle = models.IntegerField(null=True, blank=True)
    prixAchat = models.DecimalField(max_digits=30, decimal_places=0, default=0)
    prixEnGros = models.DecimalField(max_digits=30, decimal_places=0, default=0)
    prixDetail = models.DecimalField(max_digits=30, decimal_places=0, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['inventaire', 'produit'], name='inventaire_stock_unique_produit'),
        ]


class InventaireSaisie(TenantScopedModel):
    """Une feuille de comptage envoyée par un poste (comme une facture de réception)."""
    inventaire = models.ForeignKey(Inventaire, on_delete=models.CASCADE, related_name='saisies')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    date = models.DateField(default=timezone.localdate)
    date_enregistrement = models.DateTimeField(auto_now_add=True)
    client_uid = models.CharField(max_length=64, null=True, blank=True)

    class Meta:
        ordering = ['-date_enregistrement', '-id']
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'client_uid'], name='inventaire_saisie_client_uid_unique'),
        ]


class InventaireLigne(TenantScopedModel):
    saisie = models.ForeignKey(InventaireSaisie, on_delete=models.CASCADE, related_name='lignes')
    produit = models.ForeignKey(Produit, on_delete=models.CASCADE)
    quantite = models.PositiveIntegerField()
    # Facultative : saisie au format MM/AA, reportée sur le produit à la clôture
    peremption = models.DateField(null=True, blank=True)


class Apporteur(TenantScopedModel):
    """Personne qui envoie des clients à la boutique (prescripteur pour une pharmacie...)."""
    nom = models.CharField(max_length=100)
    telephone = models.CharField(max_length=30, blank=True, default='')
    commentaire = models.CharField(max_length=200, blank=True, default='')
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['nom']
        constraints = [
            models.UniqueConstraint(fields=['entreprise', 'nom'], name='apporteur_nom_unique_par_entreprise'),
        ]

    def __str__(self):
        return self.nom
