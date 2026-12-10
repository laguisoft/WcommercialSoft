from django.db import models
from django.utils.text import slugify

from .managers import TenantManager


class Entreprise(models.Model):
    """Le tenant : une entreprise/boutique cliente de la plateforme SaaS.

    Reprend les champs de l'ancien modèle CommercialSoft.InfoBoutique
    (fusionné ici) afin que les templates existants ({{ boutique.nom }},
    {{ boutique.ville }}, ...) continuent de fonctionner sans changement.
    """
    nom = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True, blank=True)
    actif = models.BooleanField(default=True)
    date_creation = models.DateTimeField(auto_now_add=True)
    emplacement = models.CharField(max_length=50, null=True, blank=True)
    ville = models.CharField(max_length=30)
    telephone = models.CharField(max_length=20, null=True, blank=True)
    email = models.EmailField(max_length=70, null=True, blank=True)
    proprietaire = models.CharField(max_length=100, null=True, blank=True)
    quantiteNegative = models.BooleanField(default=True)
    delai_alerte_peremption_mois = models.PositiveSmallIntegerField(
        default=3,
        verbose_name="Délai d'alerte péremption (mois)",
        help_text="Un produit est « en voie de péremption » s'il périme dans ce nombre de mois.",
    )
    # Argent du patron (Caisse, « Espèce/Banque ») = solde de départ + versements gérant − décaissements
    solde_depart_tresorerie = models.BigIntegerField(default=0, verbose_name="Argent du patron au départ (GNF)")
    # Qui peut supprimer / modifier les décaissements créés automatiquement (réglé par le super-administrateur)
    MODIF_DECAISSEMENT_AUTO = [('superadmin', 'Super-administrateur seulement'),
                               ('administrateur', 'Administrateurs de la boutique aussi')]
    modif_decaissement_auto = models.CharField(max_length=20, default='superadmin', choices=MODIF_DECAISSEMENT_AUTO,
                                               verbose_name="Suppression / modification des décaissements automatiques")
    logo = models.ImageField(upload_to='logos/entreprises/', null=True, blank=True)
    date_fin_contrat = models.DateField(null=True, blank=True, verbose_name="Fin du contrat")
    montant_contrat = models.PositiveIntegerField(
        null=True, blank=True,
        verbose_name="Montant du contrat (annuel, GNF)",
        help_text="Montant annuel du contrat de cette entreprise, utilisé pour calculer le prix du renouvellement via Djomy.",
    )

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.nom)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nom


class TenantScopedModel(models.Model):
    """Base abstraite pour tout modèle métier appartenant à une Entreprise."""
    entreprise = models.ForeignKey(Entreprise, on_delete=models.CASCADE)

    objects = TenantManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True
