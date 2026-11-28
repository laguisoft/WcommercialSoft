"""Explique l'écart entre le total des dettes clients de la caisse (ancien
calcul) et celui de la situation des clients, entreprise par entreprise.

Lecture seule : ne modifie rien.

    python manage.py diagnostic_dettes_clients
    python manage.py diagnostic_dettes_clients --entreprise "Nom de la boutique"
    python manage.py diagnostic_dettes_clients --details   # liste les prêts sans client
"""
from django.core.management.base import BaseCommand
from django.db.models import Sum

from CommercialSoft.models import AnnulationDetteClient, PretClient, VersementClient
from tenants.models import Entreprise


def _somme(qs):
    return qs.aggregate(total=Sum('montant'))['total'] or 0


def _f(montant):
    return f"{montant:,}".replace(",", " ")


class Command(BaseCommand):
    help = "Diagnostic de l'écart des dettes clients entre la caisse et la situation des clients (lecture seule)."

    def add_arguments(self, parser):
        parser.add_argument('--entreprise', help="Nom exact d'une entreprise (par défaut : toutes).")
        parser.add_argument('--details', action='store_true', help="Liste les prêts sans client.")

    def handle(self, *args, **options):
        entreprises = Entreprise.objects.order_by('nom')
        if options['entreprise']:
            entreprises = entreprises.filter(nom=options['entreprise'])
            if not entreprises.exists():
                self.stderr.write(f"Entreprise introuvable : {options['entreprise']}")
                return

        for entreprise in entreprises:
            prets = PretClient.all_objects.filter(entreprise=entreprise)
            versements = _somme(VersementClient.all_objects.filter(entreprise=entreprise))
            annulations = _somme(AnnulationDetteClient.all_objects.filter(entreprise=entreprise))
            orphelins = prets.filter(client__isnull=True)
            montant_orphelins = _somme(orphelins)

            ancien_caisse = _somme(prets) - versements - annulations
            situation = _somme(prets.filter(client__isnull=False)) - versements - annulations

            self.stdout.write(self.style.MIGRATE_HEADING(f"\n== {entreprise.nom} =="))
            self.stdout.write(f"  Dettes clients — ancien calcul caisse : {_f(ancien_caisse)} GNF")
            self.stdout.write(f"  Dettes clients — situation des clients : {_f(situation)} GNF")
            self.stdout.write(f"  Écart                                  : {_f(ancien_caisse - situation)} GNF")
            if orphelins.exists():
                self.stdout.write(self.style.WARNING(
                    f"  -> {orphelins.count()} prêt(s) sans client pour {_f(montant_orphelins)} GNF "
                    "(clients supprimés ou prêts importés sans client). Ils expliquent l'écart."
                ))
                if options['details']:
                    for pret in orphelins.select_related('commande', 'user').order_by('date', 'id'):
                        vente = f"vente n° {pret.commande_id}" if pret.commande_id else "sans vente"
                        self.stdout.write(
                            f"     prêt n° {pret.id} du {pret.date} : {_f(pret.montant)} GNF, {vente}, "
                            f"saisi par {pret.user.username}"
                            + (f", commentaire « {pret.commentaire} »" if pret.commentaire else "")
                        )
            else:
                self.stdout.write(self.style.SUCCESS("  Aucun prêt sans client : les deux totaux sont identiques."))
