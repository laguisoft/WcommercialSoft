"""Import ponctuel d'une ancienne base MySQL (dump mysqldump/phpMyAdmin,
schema type 'apphar' : pharmacie/grossiste avec vente a credit) vers une
entreprise du nouveau Saas.

Voir la conversation d'origine pour le detail des choix de mapping :
- Un compte utilisateur Django est cree par utilisateur historique
  (mot de passe temporaire genere, a communiquer puis a faire changer).
- Les references texte libres sans equivalent dans le nouveau modele
  (ex : commentaire de dette fournisseur) sont volontairement abandonnees.
- Les clients supprimes de l'ancienne base mais encore references par une
  vente sont recrees a partir du nom texte conserve sur la vente.
- Aucun logo n'est importe (fichier absent du dump).
"""
from datetime import date, datetime, time

from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import get_random_string

from accounts.models import CustomUser
from CommercialSoft.models import (
    Categorie,
    Categorie_Depense,
    Client,
    Commande,
    CommandeProduit,
    Depense,
    DetteFournisseur,
    Fournisseur,
    Livraison,
    LivraisonProduit,
    PretClient,
    Produit,
    Retour,
    Societe,
    VersementClient,
    VersementFournisseur,
)
from tenants.models import Entreprise

from CommercialSoft.progression import ListeSuivie, Progression

from ._mysqldump_parser import iter_insert_rows

LIBELLES_TABLES = {
    'utilisateur': "Utilisateurs", 'societe': "Sociétés", 'client': "Clients", 'vente': "Ventes",
    'fournisseur': "Fournisseurs", 'typemed': "Catégories", 'produit': "Produits",
    'livraison': "Réceptions", 'livrer': "Lignes de réception", 'consommer': "Lignes de vente",
    'pret': "Prêts clients", 'verssementsortie': "Versements clients", 'dette': "Dettes fournisseurs",
    'payement': "Paiements fournisseurs", 'retour': "Retours", 'depense': "Dépenses",
    'autrepret': "Autres prêts",
}

ROLE_VERS_GROUPE = {
    'Super_Administrateur': 'Administrateur',
    'Administrateur': 'Administrateur',
    'Gerant stock': 'Gestionnaire',
    'Gestionnaire': 'Gestionnaire',
    'Utilisateur': 'Utilisateur',
}


def _texte(valeur):
    if valeur is None:
        return None
    valeur = str(valeur).strip()
    return valeur or None


def _cle_libelle(libelle):
    """Libellé comparé comme le fait MySQL (unicité) : sans accents, sans
    majuscules, sans espaces de fin. « PÄTE » et « Pate » sont le même nom."""
    import unicodedata
    texte = unicodedata.normalize('NFKD', str(libelle or ''))
    return ''.join(c for c in texte if not unicodedata.combining(c)).casefold().rstrip()


def _negatif(*valeurs):
    """Une valeur négative ne rentre pas dans les champs positifs du nouveau
    modèle (MySQL : « 1264 Out of range value ») : la ligne est écartée."""
    return any((v or 0) < 0 for v in valeurs)


def _tel(valeur):
    if not valeur:
        return None
    return str(valeur)


def _datetime_aware(d):
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return timezone.make_aware(datetime.combine(d, time.min))


class Command(BaseCommand):
    help = (
        "Importe un dump mysqldump/phpMyAdmin de l'ancienne application "
        "(schema type 'apphar') vers une entreprise du Saas. Ne necessite "
        "aucun serveur MySQL supplementaire : le fichier .sql est lu et "
        "parse directement."
    )

    def add_arguments(self, parser):
        parser.add_argument('dump_path', help="Chemin du fichier .sql exporte de l'ancienne base")
        parser.add_argument(
            '--entreprise', required=True,
            help="Nom exact de l'entreprise cible (colonne 'nom' de tenants.Entreprise)",
        )
        parser.add_argument(
            '--dry-run', action='store_true',
            help="Simule l'import et affiche le resume sans rien ecrire en base",
        )
        parser.add_argument(
            '--force', action='store_true',
            help=(
                "Autorise l'import meme si cette entreprise a deja des ventes "
                "importees (sinon la commande refuse de relancer pour eviter "
                "de dupliquer tout l'historique transactionnel)."
            ),
        )
        parser.add_argument(
            '--rename-login', action='append', default=[], metavar='ANCIEN:NOUVEAU',
            help=(
                "Remplace le login ANCIEN (tel qu'il apparait dans le dump) par "
                "NOUVEAU avant creation du compte. Repetable. Utile quand le meme "
                "login designe des personnes differentes selon l'ancienne base "
                "(ex: --rename-login=donso:SOGUI)."
            ),
        )
        parser.add_argument(
            '--partage-utilisateur', action='append', default=[], metavar='LOGIN',
            help=(
                "Si LOGIN existe deja pour une AUTRE entreprise, ne pas echouer : "
                "accorder a ce compte un acces supplementaire a l'entreprise cible "
                "(entreprises_additionnelles) au lieu de creer un nouveau compte. "
                "A utiliser uniquement quand il s'agit reellement de la meme "
                "personne. Repetable."
            ),
        )
        parser.add_argument(
            '--progression', default=None,
            help="Jeton de suivi d'avancement (utilisé par la page d'import de l'application).",
        )
        parser.add_argument(
            '--categorie-depense', default='Divers',
            help="Nom de la categorie de depense a utiliser pour les depenses importees (defaut: 'Divers').",
        )

    def handle(self, *args, **options):
        try:
            entreprise = Entreprise.objects.get(nom=options['entreprise'])
        except Entreprise.DoesNotExist as exc:
            raise CommandError(
                f"Aucune entreprise nommee \"{options['entreprise']}\"."
            ) from exc

        def verifier_aucune_vente():
            if not options['force'] and not options['dry_run'] and Commande.all_objects.filter(entreprise=entreprise).exists():
                raise CommandError(
                    f"L'entreprise \"{entreprise.nom}\" a deja des ventes enregistrees. "
                    "Un nouvel import creerait des doublons (ventes, prets, versements...). "
                    "Relancez avec --force uniquement si vous etes sur de vouloir "
                    "importer une seconde fois (ex : apres avoir vide la base manuellement)."
                )

        verifier_aucune_vente()

        renommages = {}
        for paire in options['rename_login']:
            if ':' not in paire:
                raise CommandError(f"--rename-login attend ANCIEN:NOUVEAU, recu {paire!r}.")
            ancien, nouveau = paire.split(':', 1)
            renommages[ancien.strip()] = nouveau.strip()
        logins_partages = {l.strip() for l in options['partage_utilisateur']}

        progression = Progression(options.get('progression'))
        progression.etape("Lecture du fichier")
        with open(options['dump_path'], 'rb') as fichier:
            brut = fichier.read()
        try:
            sql = brut.decode('utf-8')
        except UnicodeDecodeError:
            # Les anciennes bases sont en latin1 : export phpMyAdmin parfois
            # dans cet encodage plutôt qu'en UTF-8.
            sql = brut.decode('latin-1')

        def lignes(table):
            return ListeSuivie(iter_insert_rows(sql, table), progression, LIBELLES_TABLES.get(table, table))

        dry_run = options['dry_run']
        comptes_crees = []
        avertissements = []

        with transaction.atomic():
            # Verrou sur l'entreprise : un second import lancé en même temps
            # attend la fin du premier, puis voit ses ventes et s'arrête.
            Entreprise.objects.select_for_update().get(pk=entreprise.pk)
            verifier_aucune_vente()

            # ---------------------------------------------------------- Utilisateurs
            user_par_codeu = {}
            for row in lignes('utilisateur'):
                login_origine = row['LOGIN'].strip()
                login = renommages.get(login_origine, login_origine)
                user = CustomUser.objects.filter(username=login).first()
                if user is not None and user.entreprise_id not in (None, entreprise.id):
                    if login_origine in logins_partages or login in logins_partages:
                        user.entreprises_additionnelles.add(entreprise)
                        avertissements.append(
                            f"Compte existant \"{login}\" (entreprise principale : "
                            f"{user.entreprise}) : acces supplementaire accorde a "
                            f"\"{entreprise.nom}\" (mot de passe inchange)."
                        )
                        user_par_codeu[row['CODEU']] = user
                        continue
                    raise CommandError(
                        f"Le login \"{login}\" existe deja et appartient a une autre "
                        f"entreprise ({user.entreprise}). Renommez-le avec "
                        "--rename-login ou autorisez le partage avec "
                        "--partage-utilisateur avant de relancer l'import."
                    )
                if user is None:
                    mot_de_passe = get_random_string(12)
                    user = CustomUser.objects.create_user(
                        username=login,
                        password=mot_de_passe,
                        first_name=row['NOMPRENOMU'].strip(),
                        entreprise=entreprise,
                        is_active=(row['Activer'] or '').strip().lower() == 'oui',
                    )
                    groupe_nom = ROLE_VERS_GROUPE.get(row['type'].strip())
                    if groupe_nom:
                        groupe, _ = Group.objects.get_or_create(name=groupe_nom)
                        user.groups.add(groupe)
                    comptes_crees.append((login, mot_de_passe))
                elif user.entreprise_id is None:
                    user.entreprise = entreprise
                    user.save(update_fields=['entreprise'])
                    avertissements.append(
                        f"Compte existant \"{login}\" rattache a l'entreprise "
                        f"\"{entreprise.nom}\" (mot de passe inchange)."
                    )
                else:
                    avertissements.append(
                        f"Compte existant \"{login}\" deja rattache a "
                        f"\"{entreprise.nom}\" : reutilise tel quel (mot de passe inchange)."
                    )
                user_par_codeu[row['CODEU']] = user

            if not user_par_codeu:
                raise CommandError("Aucun utilisateur trouve dans le dump : import annule.")
            premier_user = user_par_codeu[min(user_par_codeu)]

            # -------------------------------------------------------------- Societe
            societe_par_numero = {}
            for row in lignes('societe'):
                societe, _ = Societe.objects.get_or_create(
                    entreprise=entreprise,
                    nom=row['NOM'].strip(),
                    defaults={'adresse': _texte(row['ADRESSE']) or '', 'telephone': ''},
                )
                societe_par_numero[row['NUMERO']] = societe

            # --------------------------------------------------------------- Client
            client_par_codecl = {}
            for row in lignes('client'):
                client, _ = Client.objects.get_or_create(
                    entreprise=entreprise,
                    nom=row['Nom'].strip(),
                    defaults=dict(
                        # Colonnes absentes dans les anciennes versions de l'application : valeurs par défaut
                        societe=societe_par_numero.get(row.get('Societe')),
                        telephone=_tel(row.get('Tel')),
                        adresse=_texte(row.get('Adresse')),
                        email=_texte(row.get('Email')),
                        matricule=_texte(row.get('matricule')),
                        pourcentage=max(row.get('Pourcentage') or 0, 0),
                        detteMaximale=max(row.get('detteMaximal') or 0, 0),
                    ),
                )
                client_par_codecl[row['CodeCl']] = client

            # ---------------------------------------------- Clients "orphelins"
            # (supprimes de l'ancienne base mais encore references par une vente ;
            # on les recree a partir du nom texte conserve sur la vente)
            ventes_src = lignes('vente')
            for row in ventes_src:
                code_cl = row['CodeCl']
                if code_cl in client_par_codecl:
                    continue
                nom = _texte(row['NomClient']) or f"Client historique #{code_cl}"
                client, cree = Client.objects.get_or_create(
                    entreprise=entreprise,
                    nom=nom,
                    defaults=dict(pourcentage=0, detteMaximale=0),
                )
                client_par_codecl[code_cl] = client
                if cree:
                    avertissements.append(
                        f"Client #{code_cl} ({nom}) absent de l'ancienne table client : "
                        "recree avec des valeurs par defaut (0% remise, 0 dette max)."
                    )

            # ---------------------------------------------------------- Fournisseur
            fournisseur_par_codefour = {}
            for row in lignes('fournisseur'):
                fournisseur, _ = Fournisseur.objects.get_or_create(
                    entreprise=entreprise,
                    nom=row['NOMFOUR'].strip(),
                    defaults=dict(
                        adresse=_texte(row['ADRFOUR']) or '',
                        telephone=_tel(row['Tel']) or '',
                    ),
                )
                fournisseur_par_codefour[row['CODEFOUR']] = fournisseur

            # ------------------------------------------------------------ Categorie
            categorie_par_codet = {}
            for row in lignes('typemed'):
                categorie, _ = Categorie.objects.get_or_create(
                    entreprise=entreprise, nom=row['NOMT'].strip(),
                )
                categorie_par_codet[row['CODET']] = categorie

            # -------------------------------------------------------------- Produit
            # Créés par lots (une requête par produit était trop lente sur MySQL)
            par_cle = {_cle_libelle(p.libelle): p for p in Produit.all_objects.filter(entreprise=entreprise)}
            libelle_par_codep = {}
            nouveaux_produits = []
            quantites_totales_negatives = 0
            for row in lignes('produit'):
                libelle = row['LIBP'].strip()
                existant = par_cle.get(_cle_libelle(libelle))
                if existant and (existant.codebare or '').strip() != (row['CODEP'] or '').strip():
                    # Même libellé mais autre produit (code différent) : le
                    # libellé est unique dans le nouveau modèle, on le distingue
                    # au lieu de fusionner deux produits différents.
                    n = 2
                    while _cle_libelle(f"{libelle[:55]} ({n})") in par_cle:
                        n += 1
                    nouveau_libelle = f"{libelle[:55]} ({n})"
                    avertissements.append(
                        f"Libellé « {libelle} » porté par deux produits différents (« {existant.libelle} », codes "
                        f"{(existant.codebare or '').strip()} et {(row['CODEP'] or '').strip()}) : le second est importé "
                        f"sous « {nouveau_libelle} »."
                    )
                    libelle = nouveau_libelle
                    existant = None
                if existant is not None:
                    libelle = existant.libelle  # même produit (même code) : on reprend son nom exact
                else:
                    produit = Produit(
                        entreprise=entreprise,
                        libelle=libelle,
                        codebare=row['CODEP'],
                        categorie=categorie_par_codet.get(row['CODET']),
                        quantite=row['QTEP'] or 0,
                        prixAchat=row['PRXACHAT'],
                        prixEnGros=row['PRXGP'],
                        prixDetail=row['PRXDP'],
                        date=row['DATEENGP'],
                        datePeremption=row['DATEPERP'],
                        seuil=max(row.get('Seuil') or 0, 0),
                        commentaire=_texte(row.get('OBS')),
                        # Cumul des entrées : parfois négatif dans l'ancienne base
                        # (refusé par le nouveau modèle) ; ramené à 0.
                        quantiteTotal=max(row.get('QteTotalEntrer') or 0, 0),
                    )
                    par_cle[_cle_libelle(libelle)] = produit
                    nouveaux_produits.append(produit)
                if (row['QteTotalEntrer'] or 0) < 0:
                    quantites_totales_negatives += 1
                libelle_par_codep[row['CODEP']] = libelle
            Produit.objects.bulk_create(nouveaux_produits, batch_size=1000)
            # MySQL ne renvoie pas les n° créés par lot : on relit les produits
            par_libelle = {p.libelle: p for p in Produit.all_objects.filter(entreprise=entreprise)}
            produit_par_codep = {codep: par_libelle[lib] for codep, lib in libelle_par_codep.items()}
            if quantites_totales_negatives:
                avertissements.append(
                    f"{quantites_totales_negatives} produit(s) avaient une quantité totale entrée "
                    "négative dans l'ancienne base : ramenée à 0 (le stock n'est pas concerné)."
                )

            # ------------------------------------------------------------ Livraison
            livraison_par_codeliv = {}
            for row in lignes('livraison'):
                fournisseur = fournisseur_par_codefour.get(row['CODEFOUR'])
                if fournisseur is None:
                    avertissements.append(
                        f"Livraison #{row['CODELIV']} ignoree : fournisseur "
                        f"#{row['CODEFOUR']} introuvable."
                    )
                    continue
                livraison_par_codeliv[row['CODELIV']] = Livraison(
                    entreprise=entreprise,
                    fournisseur=fournisseur,
                    date=row['DATELIVRAISON'],
                    montant=row['Montant'],
                    numeroFacture=_texte(row['NumFacture']),
                    typePayement='Espece',
                    # Repère unique (entreprise, client_uid) : un même import ne
                    # peut pas être enregistré deux fois.
                    client_uid=f"apphar-liv:{row['CODELIV']}",
                )
            Livraison.objects.bulk_create(livraison_par_codeliv.values(), batch_size=1000)
            par_uid = {l.client_uid: l for l in Livraison.all_objects.filter(entreprise=entreprise, client_uid__startswith='apphar-liv:')}
            livraison_par_codeliv = {code: par_uid[f"apphar-liv:{code}"] for code in livraison_par_codeliv}

            # -------------------------------------------------------- LivraisonProduit
            livraison_produits = []
            lignes_livrees_negatives = 0
            for row in lignes('livrer'):
                if _negatif(row['QTELIVRER'], row['Prix']):
                    lignes_livrees_negatives += 1
                    continue
                livraison = livraison_par_codeliv.get(row['CODELIV'])
                produit = produit_par_codep.get(row['CODEP'])
                if livraison is None or produit is None:
                    avertissements.append(
                        f"Ligne de livraison #{row['NUMLIVRER']} ignoree "
                        f"(livraison ou produit introuvable)."
                    )
                    continue
                livraison_produits.append(LivraisonProduit(
                    entreprise=entreprise,
                    livraison=livraison,
                    produit=produit,
                    quantite=row['QTELIVRER'],
                    prix=row['Prix'],
                    prixEnGros=max(produit.prixEnGros or 0, 0),
                    prixDetail=max(produit.prixDetail or 0, 0),
                ))
            if lignes_livrees_negatives:
                avertissements.append(
                    f"{lignes_livrees_negatives} ligne(s) de réception à quantité ou prix négatif : non importées.")
            LivraisonProduit.objects.bulk_create(livraison_produits, batch_size=1000)

            # ----------------------------------------------------------- Commande
            commande_par_codev = {}
            # Le nouveau modèle n'accepte pas de vente à montant négatif (retours /
            # corrections de l'ancienne application) : MySQL refusait tout l'import
            # (« 1264 Out of range value for column 'montant' »). Ces ventes sont
            # écartées et signalées.
            ventes_negatives = []
            for row in ventes_src:
                if (row['MONTANTV'] or 0) < 0:
                    ventes_negatives.append(row)
                    continue
                user = user_par_codeu.get(row['CODEU'])
                client = client_par_codecl.get(row['CodeCl'])
                if user is None:
                    avertissements.append(
                        f"Vente #{row['CODEV']} ignoree : utilisateur "
                        f"#{row['CODEU']} introuvable."
                    )
                    continue
                commande_par_codev[row['CODEV']] = Commande(
                    entreprise=entreprise,
                    user=user,
                    client=client,
                    montant=row['MONTANTV'] or 0,
                    remise=max(row['REMISEV'] or 0, 0),
                    date=_datetime_aware(row['DATEV']),
                    typeVente='detail' if row['TypeV'].strip().lower() == 'detail' else 'en gros',
                    typePayement=row['typePayement'].strip(),
                    montantAchat=max(row['MontantAchat'] or 0, 0),
                    # Repère unique (entreprise, client_uid) : un même import ne
                    # peut pas être enregistré deux fois.
                    client_uid=f"apphar:{row['CODEV']}",
                )
            if ventes_negatives:
                def gnf(n):
                    return f"{n:,}".replace(",", " ")
                exemples = ", ".join(f"#{r['CODEV']} ({gnf(r['MONTANTV'])} GNF le {r['DATEV']})" for r in ventes_negatives[:15])
                avertissements.append(
                    f"{len(ventes_negatives)} vente(s) à montant négatif dans l'ancienne base (retours ou corrections, "
                    f"total {gnf(sum(r['MONTANTV'] for r in ventes_negatives))} GNF) : non importées, avec leurs lignes. "
                    f"Exemples : {exemples}"
                )
            codes_ventes_negatives = {r['CODEV'] for r in ventes_negatives}
            Commande.objects.bulk_create(commande_par_codev.values(), batch_size=1000)
            par_uid = {c.client_uid: c for c in Commande.all_objects.filter(entreprise=entreprise, client_uid__startswith='apphar:')}
            commande_par_codev = {code: par_uid[f"apphar:{code}"] for code in commande_par_codev}

            # ------------------------------------------------------- CommandeProduit
            commande_produits = []
            lignes_negatives = 0
            for row in lignes('consommer'):
                if row['CODEV'] in codes_ventes_negatives:
                    continue  # vente négative écartée (déjà signalée)
                if _negatif(row['QTEV'], row['prixVente']):
                    lignes_negatives += 1
                    continue
                commande = commande_par_codev.get(row['CODEV'])
                produit = produit_par_codep.get(row['CODEP'])
                if commande is None or produit is None:
                    avertissements.append(
                        f"Ligne de vente (produit {row['CODEP']!r}, vente "
                        f"#{row['CODEV']}) ignoree (vente ou produit introuvable)."
                    )
                    continue
                commande_produits.append(CommandeProduit(
                    entreprise=entreprise,
                    commande=commande,
                    produit=produit,
                    quantite=row['QTEV'],
                    date=row['DATEV'],
                    prix=row['prixVente'],
                ))
            if lignes_negatives:
                avertissements.append(
                    f"{lignes_negatives} ligne(s) de vente à quantité ou prix négatif : non importées.")
            CommandeProduit.objects.bulk_create(commande_produits, batch_size=1000)

            # ----------------------------------------------------------- PretClient
            prets = []
            for row in lignes('pret'):
                client = client_par_codecl.get(row['NUMCLI'])
                user = user_par_codeu.get(row['CODEU'])
                if client is None or user is None:
                    avertissements.append(
                        f"Pret #{row['CODEPR']} ignore (client ou utilisateur introuvable)."
                    )
                    continue
                commande = commande_par_codev.get(row['NumVente']) if row['NumVente'] else None
                prets.append(PretClient(
                    entreprise=entreprise,
                    client=client,
                    montant=row['MTNTPR'],
                    date=row['DATEPR'],
                    dateEcheance=row['DATEECH'],
                    payer=row['PAYER'].strip(),
                    commande=commande,
                    user=user,
                    commentaire=_texte(row['Commentaire']),
                ))
            PretClient.objects.bulk_create(prets, batch_size=1000)

            # ------------------------------------------------------- VersementClient
            versements_client = []
            for row in lignes('verssementsortie'):
                client = client_par_codecl.get(row['CODEClVerser'])
                user = user_par_codeu.get(row['CODEUtEnrg'])
                if client is None or user is None:
                    avertissements.append(
                        f"Versement client #{row['CODEV']} ignore "
                        "(client ou utilisateur introuvable)."
                    )
                    continue
                versements_client.append(VersementClient(
                    entreprise=entreprise,
                    client=client,
                    montant=row['MTNTVER'],
                    date=row['DATER'],
                    user=user,
                ))
            VersementClient.objects.bulk_create(versements_client, batch_size=1000)

            # ----------------------------------------------------- DetteFournisseur
            # Le numero de reference libre (COMMENTAIRE) de l'ancienne table n'a pas
            # d'equivalent dans DetteFournisseur : il est volontairement abandonne.
            dettes = []
            for row in lignes('dette'):
                fournisseur = fournisseur_par_codefour.get(row['CODEF'])
                if fournisseur is None:
                    avertissements.append(f"Dette #{row['CODED']} ignoree (fournisseur introuvable).")
                    continue
                dettes.append(DetteFournisseur(
                    entreprise=entreprise,
                    fournisseur=fournisseur,
                    montant=row['MTNTD'],
                    date=row['DATED'],
                ))
            DetteFournisseur.objects.bulk_create(dettes, batch_size=1000)

            # --------------------------------------------------- VersementFournisseur
            versements_fournisseur = []
            for row in lignes('payement'):
                fournisseur = fournisseur_par_codefour.get(row['CODEF'])
                if fournisseur is None:
                    avertissements.append(f"Versement fournisseur #{row['CODEP']} ignore (fournisseur introuvable).")
                    continue
                versements_fournisseur.append(VersementFournisseur(
                    entreprise=entreprise,
                    fournisseur=fournisseur,
                    montant=row['MTNTP'] or 0,
                    date=row['DATEP'],
                ))
            VersementFournisseur.objects.bulk_create(versements_fournisseur, batch_size=1000)

            # ------------------------------------------------------------- Retour
            # L'ancienne table ne conserve pas l'utilisateur ayant enregistre le
            # retour : on l'attribue au premier utilisateur du dump (defaut
            # documente, a corriger manuellement si besoin).
            retours = []
            retours_negatifs = 0
            for row in lignes('retour'):
                if _negatif(row['qte'], row['prix']):
                    retours_negatifs += 1
                    continue
                produit = produit_par_codep.get(row['produit'])
                if produit is None:
                    avertissements.append(f"Retour #{row['Code']} ignore (produit introuvable).")
                    continue
                retours.append(Retour(
                    entreprise=entreprise,
                    produit=produit,
                    quantite=row['qte'],
                    date=row['date'],
                    user=premier_user,
                    prix=row['prix'],
                ))
            if retours_negatifs:
                avertissements.append(f"{retours_negatifs} retour(s) à quantité ou prix négatif : non importés.")
            Retour.objects.bulk_create(retours, batch_size=1000)

            # ------------------------------------------------------------- Depense
            categorie_depense, _ = Categorie_Depense.objects.get_or_create(
                entreprise=entreprise, nom=options['categorie_depense'],
            )
            depenses = []
            depenses_negatives = 0
            for row in lignes('depense'):
                if _negatif(row['quantite'], row['prix']):
                    depenses_negatives += 1
                    continue
                user = user_par_codeu.get(row['CODEU'])
                if user is None:
                    avertissements.append(f"Depense #{row['CODED']} ignoree (utilisateur introuvable).")
                    continue
                depenses.append(Depense(
                    entreprise=entreprise,
                    intitule=row['INTITD'].strip(),
                    quantite=row['quantite'],
                    prix=row['prix'],
                    date=row['DATED'],
                    categorie=categorie_depense,
                    user=user,
                ))
            if depenses_negatives:
                avertissements.append(f"{depenses_negatives} dépense(s) à quantité ou prix négatif : non importées.")
            Depense.objects.bulk_create(depenses, batch_size=1000)

            # ------------------------------------------------------------- Autrepret
            # Ancienne table de prets "hors client" (juste un nom en texte libre,
            # sans lien vers la table client) : importee en PretClient sans client
            # rattache, le nom d'origine etant conserve dans le commentaire pour ne
            # pas le perdre.
            autre_prets = []
            for row in lignes('autrepret'):
                user = user_par_codeu.get(row['CODEU'])
                if user is None:
                    avertissements.append(f"Autre pret #{row['CODEPR']} ignore (utilisateur introuvable).")
                    continue
                commande = commande_par_codev.get(row['NumVente']) if row['NumVente'] else None
                nom = _texte(row['NOMCLI'])
                commentaire_origine = _texte(row['Commentaire'])
                commentaire = " - ".join(p for p in (nom, commentaire_origine) if p) or None
                if commentaire:
                    commentaire = commentaire[:50]
                autre_prets.append(PretClient(
                    entreprise=entreprise,
                    client=None,
                    montant=row['MTNTPR'],
                    date=row['DATEPR'],
                    dateEcheance=row['DATEECH'],
                    payer=row['PAYER'].strip(),
                    commande=commande,
                    user=user,
                    commentaire=commentaire,
                ))
            PretClient.objects.bulk_create(autre_prets, batch_size=1000)

            if dry_run:
                transaction.set_rollback(True)

        for avert in avertissements:
            self.stdout.write(self.style.WARNING(avert))

        self.stdout.write(self.style.SUCCESS(
            f"Utilisateurs : {len(user_par_codeu)} (dont {len(comptes_crees)} nouveaux).\n"
            f"Societes : {len(societe_par_numero)}.\n"
            f"Clients : {len(client_par_codecl)}.\n"
            f"Fournisseurs : {len(fournisseur_par_codefour)}.\n"
            f"Categories : {len(categorie_par_codet)}.\n"
            f"Produits : {len(produit_par_codep)}.\n"
            f"Livraisons : {len(livraison_par_codeliv)} ({len(livraison_produits)} lignes).\n"
            f"Ventes : {len(commande_par_codev)} ({len(commande_produits)} lignes).\n"
            f"Prets clients : {len(prets)}.\n"
            f"Versements clients : {len(versements_client)}.\n"
            f"Dettes fournisseurs : {len(dettes)}.\n"
            f"Versements fournisseurs : {len(versements_fournisseur)}.\n"
            f"Retours : {len(retours)}.\n"
            f"Depenses : {len(depenses)} (categorie \"{options['categorie_depense']}\").\n"
            f"Autres prets (sans client) : {len(autre_prets)}."
            + (" [DRY RUN, rien n'a ete ecrit en base]" if dry_run else "")
        ))

        if comptes_crees and not dry_run:
            self.stdout.write(self.style.WARNING(
                "\nComptes utilisateurs crees (mots de passe temporaires a "
                "communiquer puis a faire changer) :"
            ))
            for login, mdp in comptes_crees:
                self.stdout.write(f"  {login} : {mdp}")
