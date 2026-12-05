"""Vérifie qu'un import depuis l'ancienne application n'a pas été enregistré
deux fois : compare, pour une entreprise, le nombre d'éléments en base avec
celui du fichier .sql d'origine. Lecture seule : ne modifie rien.

    python manage.py diagnostic_import_apphar fichier.sql --entreprise "Nom"
"""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Sum

from CommercialSoft.models import (
    Commande, CommandeProduit, Livraison, LivraisonProduit, PretClient, Retour, VersementClient,
)
from tenants.models import Entreprise

from ._mysqldump_parser import iter_insert_rows


class Command(BaseCommand):
    help = "Compare une entreprise avec le fichier .sql importé (détecte un import en double). Lecture seule."

    def add_arguments(self, parser):
        parser.add_argument('dump_path')
        parser.add_argument('--entreprise', required=True)

    def handle(self, *args, **options):
        try:
            entreprise = Entreprise.objects.get(nom=options['entreprise'])
        except Entreprise.DoesNotExist:
            raise CommandError(f"Aucune entreprise nommée « {options['entreprise']} ».")
        with open(options['dump_path'], 'rb') as f:
            brut = f.read()
        try:
            sql = brut.decode('utf-8')
        except UnicodeDecodeError:
            sql = brut.decode('latin-1')

        def nb_dump(table):
            return sum(1 for _ in iter_insert_rows(sql, table))

        e = entreprise
        lignes = [
            ("Ventes", nb_dump('vente'), Commande.all_objects.filter(entreprise=e).count()),
            ("Lignes de vente", nb_dump('consommer'), CommandeProduit.all_objects.filter(entreprise=e).count()),
            ("Réceptions", nb_dump('livraison'), Livraison.all_objects.filter(entreprise=e).count()),
            ("Lignes de réception", nb_dump('livrer'), LivraisonProduit.all_objects.filter(entreprise=e).count()),
            ("Prêts clients", nb_dump('pret') + nb_dump('autrepret'), PretClient.all_objects.filter(entreprise=e).count()),
            ("Versements clients", nb_dump('verssementsortie'), VersementClient.all_objects.filter(entreprise=e).count()),
            ("Retours", nb_dump('retour'), Retour.all_objects.filter(entreprise=e).count()),
        ]
        self.stdout.write(self.style.MIGRATE_HEADING(f"== {entreprise.nom} =="))
        self.stdout.write(f"  {'':22} {'fichier':>9} {'en base':>9}")
        suspect = False
        for libelle, fichier, base in lignes:
            note = ""
            if fichier and base >= 2 * fichier:
                note, suspect = "  <-- au moins le double : import en double probable", True
            elif base > fichier:
                note = "  (plus qu'au fichier : ventes faites depuis dans la nouvelle version ?)"
            self.stdout.write(f"  {libelle:22} {fichier:9} {base:9}{note}")

        # Ventes identiques (même date, vendeur, montant, remise, paiement, client) en plusieurs exemplaires
        doublons = (
            Commande.all_objects.filter(entreprise=e)
            .values('date', 'user', 'montant', 'remise', 'typePayement', 'client')
            .annotate(n=Count('id')).filter(n__gt=1)
        )
        nb_groupes = doublons.count()
        en_trop = (doublons.aggregate(t=Sum('n'))['t'] or 0) - nb_groupes
        self.stdout.write(
            f"\n  Ventes identiques en plusieurs exemplaires : {nb_groupes} groupe(s), {en_trop} vente(s) en plus.\n"
            "  (Une partie peut être normale : l'ancienne application n'enregistrait que le jour, pas l'heure.)"
        )
        if suspect:
            self.stdout.write(self.style.WARNING(
                "\n  L'import semble avoir été enregistré deux fois. Ne corrigez rien à la main : "
                "envoyez ce résultat pour préparer le nettoyage."
            ))
        else:
            self.stdout.write(self.style.SUCCESS("\n  Pas d'import en double détecté."))
