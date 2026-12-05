"""Export / import d'une table choisie, pour copier ses données d'une
entreprise vers une autre (super-administrateur).

Format : classeur Excel (.xlsx) avec une feuille « donnees » (une ligne par
enregistrement, colonne « id » = n° dans l'entreprise source) et une feuille
« info » (table, entreprise source, date).

Liens entre tables :
- vers une table à nom unique (produit, client, catégorie…) : par ce nom ;
- vers une table d'historique (vente, réception…) : par la correspondance
  n° source -> n° cible enregistrée lors de l'import de cette table
  (CorrespondanceImportTable) ; il faut donc importer les tables dans l'ordre ;
- vers un utilisateur : par son identifiant s'il a accès à l'entreprise
  cible, sinon l'utilisateur de remplacement choisi à l'import.

Import « mettre à jour + ajouter » : une ligne déjà copiée (correspondance)
ou de même nom est mise à jour avec les colonnes du fichier, les autres sont
ajoutées ; rien n'est supprimé. Tout ou rien : une seule erreur annule tout.
"""
from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.db import IntegrityError, models, transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    AnnulationDetteClient, Categorie, Categorie_Decaissement, Categorie_Depense, Client,
    ClientSpecial, Commande, CommandeClient, CommandeClientProduit, CommandeProduit,
    CorrespondanceImportTable, Decaissement, Depense, DetteFournisseur, Fournisseur, Livraison,
    LivraisonProduit, PretClient, Produit, Retour, Societe, VersementClient,
    VersementFournisseur, VersementGerant,
)

FORMAT = "wcs-table"
VERSION = 1

# Dans l'ordre où il faut les importer (une table après celles qu'elle référence).
TABLES = [
    ('societe', "Sociétés", Societe),
    ('categorie', "Catégories de produits", Categorie),
    ('fournisseur', "Fournisseurs", Fournisseur),
    ('categorie_depense', "Catégories de dépense", Categorie_Depense),
    ('categorie_decaissement', "Catégories de décaissement", Categorie_Decaissement),
    ('client', "Clients", Client),
    ('clientspecial', "Clients spéciaux", ClientSpecial),
    ('produit', "Produits", Produit),
    ('livraison', "Réceptions", Livraison),
    ('livraisonproduit', "Lignes de réception", LivraisonProduit),
    ('dettefournisseur', "Dettes fournisseurs", DetteFournisseur),
    ('versementfournisseur', "Paiements fournisseurs", VersementFournisseur),
    ('commande', "Ventes", Commande),
    ('commandeproduit', "Lignes de vente", CommandeProduit),
    ('pretclient', "Prêts clients", PretClient),
    ('versementclient', "Versements clients", VersementClient),
    ('annulationdetteclient', "Annulations de dette", AnnulationDetteClient),
    ('commandeclient', "Demandes de commande (portail)", CommandeClient),
    ('commandeclientproduit', "Lignes de demande de commande", CommandeClientProduit),
    ('depense', "Dépenses", Depense),
    ('decaissement', "Décaissements", Decaissement),
    ('versementgerant', "Versements gérant", VersementGerant),
    ('retour', "Retours", Retour),
]
TABLES_PAR_CLE = {cle: (libelle, modele) for cle, libelle, modele in TABLES}

# Tables à nom unique : lien et correspondance par ce champ
CLES_NATURELLES = {
    Societe: 'nom', Categorie: 'nom', Fournisseur: 'nom', Categorie_Depense: 'nom',
    Categorie_Decaissement: 'nom', Client: 'nom', Produit: 'libelle',
}

# Comptes propres à une entreprise : jamais copiés (compte du portail client)
CHAMPS_IGNORES = {(Client, 'user')}
# Lien utilisateur facultatif : vidé si l'utilisateur n'a pas accès à la cible
UTILISATEURS_FACULTATIFS = {(CommandeClient, 'traitePar')}


class ImportTableInvalide(Exception):
    pass


def identifiant_source(entreprise):
    return f"{entreprise.pk}:{entreprise.slug}"


def _champs(modele):
    return [
        f for f in modele._meta.concrete_fields
        if not f.primary_key and f.name != 'entreprise' and (modele, f.name) not in CHAMPS_IGNORES
    ]


def _valeur_export(objet, champ):
    if champ.is_relation:
        lie = getattr(objet, champ.name)
        if lie is None:
            return None
        if champ.related_model is get_user_model():
            return lie.username
        cle = CLES_NATURELLES.get(champ.related_model)
        return getattr(lie, cle) if cle else lie.pk
    valeur = getattr(objet, champ.attname)
    if isinstance(valeur, datetime) and timezone.is_aware(valeur):
        valeur = timezone.localtime(valeur).replace(tzinfo=None)  # Excel n'accepte pas les fuseaux
    if isinstance(valeur, models.Model):
        return valeur.pk
    if hasattr(valeur, 'is_finite'):  # Decimal
        return float(valeur) if valeur % 1 else int(valeur)
    return valeur


def exporter(cle, entreprise, flux, progression=None):
    """Écrit la table `cle` de `entreprise` dans `flux` (classeur .xlsx)."""
    from openpyxl import Workbook
    libelle, modele = TABLES_PAR_CLE[cle]
    champs = _champs(modele)
    classeur = Workbook()
    feuille = classeur.active
    feuille.title = "donnees"
    feuille.append(['id'] + [c.name for c in champs])
    objets = modele.all_objects.filter(entreprise=entreprise).order_by('pk')
    if progression:
        progression.etape(f"Export : {libelle}", objets.count())
    for i, objet in enumerate(objets.select_related(*[c.name for c in champs if c.is_relation]).iterator(), start=1):
        feuille.append([objet.pk] + [_valeur_export(objet, c) for c in champs])
        if progression:
            progression.avancer(i)
    info = classeur.create_sheet("info")
    for ligne in (
        ('format', FORMAT), ('version', VERSION), ('table', cle), ('libelle', libelle),
        ('entreprise', entreprise.nom), ('source', identifiant_source(entreprise)),
        ('exporte_le', timezone.localtime().strftime('%Y-%m-%d %H:%M')), ('lignes', objets.count()),
    ):
        info.append(list(ligne))
    classeur.save(flux)


def lire(chemin):
    """Lit un fichier exporté : (info, colonnes, lignes)."""
    from openpyxl import load_workbook
    try:
        classeur = load_workbook(chemin, read_only=True, data_only=True)
        info = {str(k): v for k, v, *_ in classeur['info'].iter_rows(values_only=True) if k}
        lignes = list(classeur['donnees'].iter_rows(values_only=True))
    except Exception:
        raise ImportTableInvalide("Fichier illisible : ce n'est pas un export de table de l'application (.xlsx).")
    if info.get('format') != FORMAT or info.get('table') not in TABLES_PAR_CLE:
        raise ImportTableInvalide("Ce fichier n'est pas un export de table de l'application.")
    if not lignes or not lignes[0] or lignes[0][0] != 'id':
        raise ImportTableInvalide("Feuille « donnees » vide ou sans colonne « id ».")
    colonnes = [str(c) for c in lignes[0]]
    return info, colonnes, [l for l in lignes[1:] if any(v not in (None, '') for v in l)]


def _convertir(champ, valeur):
    if valeur in (None, ''):
        if isinstance(champ, (models.CharField, models.TextField)) and not champ.null:
            return ''
        return None
    if isinstance(champ, models.DateTimeField):
        if isinstance(valeur, date) and not isinstance(valeur, datetime):
            valeur = datetime.combine(valeur, datetime.min.time())
        valeur = champ.to_python(valeur)
        return timezone.make_aware(valeur) if timezone.is_naive(valeur) else valeur
    if isinstance(champ, models.DateField) and isinstance(valeur, datetime):
        return valeur.date()
    if isinstance(valeur, float) and isinstance(champ, (models.IntegerField, models.BooleanField)):
        valeur = int(valeur)
    return champ.to_python(valeur)


def importer(chemin, entreprise, utilisateur_remplacement, simuler=True, progression=None):
    """Importe le fichier dans `entreprise`. Renvoie un rapport
    {'table', 'libelle', 'source', 'crees', 'mis_a_jour', 'erreurs', 'avertissements'}.
    Avec simuler=True ou s'il y a des erreurs, rien n'est enregistré."""
    from django.db import connection
    if CorrespondanceImportTable._meta.db_table not in connection.introspection.table_names():
        raise ImportTableInvalide(
            "La base de données n'est pas à jour (table des correspondances absente). "
            "Lancez « python manage.py migrate » sur le serveur, puis rechargez l'application."
        )
    info, colonnes, lignes = lire(chemin)
    cle = info['table']
    libelle, modele = TABLES_PAR_CLE[cle]
    source = str(info.get('source') or '')
    meme_entreprise = source == identifiant_source(entreprise)
    champs = {c.name: c for c in _champs(modele)}
    rapport = {
        'table': cle, 'libelle': libelle, 'source': info.get('entreprise'), 'lignes': len(lignes),
        'crees': 0, 'mis_a_jour': 0, 'erreurs': [], 'avertissements': [],
    }
    inconnues = [c for c in colonnes[1:] if c not in champs]
    if inconnues:
        rapport['avertissements'].append("Colonnes ignorées (inconnues) : " + ", ".join(inconnues))

    User = get_user_model()
    utilisateurs = {
        u.username: u for u in User.objects.filter(
            Q(entreprise=entreprise) | Q(entreprises_additionnelles=entreprise)
        ).distinct()
    }
    remplaces = set()

    def correspondance(modele_lie, id_source):
        if meme_entreprise:
            return modele_lie.all_objects.filter(entreprise=entreprise, pk=id_source).first()
        lien = CorrespondanceImportTable.all_objects.filter(
            entreprise=entreprise, source=source, modele=modele_lie._meta.label_lower, id_source=id_source,
        ).first()
        return modele_lie.all_objects.filter(entreprise=entreprise, pk=lien.id_cible).first() if lien else None

    def resoudre(champ, valeur):
        cible = champ.related_model
        if valeur in (None, ''):
            return None
        if cible is User:
            user = utilisateurs.get(str(valeur))
            if user is None:
                if (modele, champ.name) in UTILISATEURS_FACULTATIFS:
                    return None
                remplaces.add(str(valeur))
                return utilisateur_remplacement
            return user
        cle_nat = CLES_NATURELLES.get(cible)
        if cle_nat:
            lie = cible.all_objects.filter(entreprise=entreprise, **{cle_nat: valeur}).first()
            if lie is None:
                raise ValueError(
                    f"{cible._meta.verbose_name} « {valeur} » introuvable dans {entreprise.nom} "
                    f"(importez d'abord cette table)"
                )
            return lie
        lie = correspondance(cible, int(valeur))
        if lie is None:
            raise ValueError(
                f"{cible._meta.verbose_name} n° {valeur} de l'entreprise source introuvable "
                f"(importez d'abord cette table)"
            )
        return lie

    with transaction.atomic():
        if progression:
            progression.etape(f"{'Vérification' if simuler else 'Import'} : {libelle}", len(lignes))
        for numero, ligne in enumerate(lignes, start=2):  # n° de ligne Excel
            if progression:
                progression.avancer(numero - 1)
            donnees = dict(zip(colonnes, ligne))
            try:
                valeurs = {}
                for nom, valeur in donnees.items():
                    if nom == 'id' or nom not in champs:
                        continue
                    champ = champs[nom]
                    if champ.is_relation:
                        valeurs[nom] = resoudre(champ, valeur)
                    else:
                        valeurs[champ.attname] = _convertir(champ, valeur)

                id_source = int(donnees['id']) if donnees.get('id') not in (None, '') else None
                objet = correspondance(modele, id_source) if id_source is not None else None
                cle_nat = CLES_NATURELLES.get(modele)
                if objet is None and cle_nat and valeurs.get(cle_nat):
                    objet = modele.all_objects.filter(entreprise=entreprise, **{cle_nat: valeurs[cle_nat]}).first()

                with transaction.atomic():
                    if objet is None:
                        if not utilisateur_remplacement and any(
                            c.related_model is User and not c.null for c in champs.values()
                        ):
                            raise ValueError("choisissez un utilisateur de remplacement")
                        objet = modele(entreprise=entreprise, **valeurs)
                        objet.save()
                        rapport['crees'] += 1
                    else:
                        for attr, valeur in valeurs.items():
                            setattr(objet, attr, valeur)
                        objet.save()
                        rapport['mis_a_jour'] += 1
                    if id_source is not None and not meme_entreprise:
                        CorrespondanceImportTable.all_objects.update_or_create(
                            entreprise=entreprise, source=source,
                            modele=modele._meta.label_lower, id_source=id_source,
                            defaults={'id_cible': objet.pk},
                        )
            except (ValueError, TypeError, IntegrityError) as e:
                rapport['erreurs'].append(f"Ligne {numero} : {e}")
            except Exception as e:  # message de validation Django, etc.
                rapport['erreurs'].append(f"Ligne {numero} : {e}")
            if len(rapport['erreurs']) >= 50:
                rapport['erreurs'].append("… (arrêt après 50 erreurs)")
                break

        if remplaces:
            rapport['avertissements'].append(
                "Utilisateurs sans accès à cette entreprise, remplacés par "
                f"{utilisateur_remplacement.username if utilisateur_remplacement else '—'} : "
                + ", ".join(sorted(remplaces))
            )
        if simuler or rapport['erreurs']:
            transaction.set_rollback(True)
    return rapport
