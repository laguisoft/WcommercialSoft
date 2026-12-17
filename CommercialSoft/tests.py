import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from . import import_entreprise as import_entreprise_module
from . import reparer_import_client_portail as reparation_module
from .models import (
    Categorie, Client, ClientSpecial, Commande, CommandeProduit, Fournisseur,
    ImportJournal, Livraison, LivraisonProduit, Produit,
)
from .views import utilisateur_de_entreprise, utilisateurs_de_entreprise
from tenants.models import Entreprise


def _paquet_export_exemple():
    """Construit un paquet minimal au format produit par export_entreprise (branche main),
    couvrant categorie/produit special/client/clientspecial/commande/utilisateur."""
    return {
        'format_version': 1,
        'exporte_le': '2026-08-01T00:00:00+00:00',
        'empreinte_sha256': 'abc123',
        'compteurs': {},
        'objets': [
            {'model': 'accounts.customuser', 'pk': 1, 'fields': {
                'username': 'ancien_vendeur', 'first_name': 'Amara', 'last_name': 'Kaba',
                'is_active': True, 'groupes': ['Administrateur'],
            }},
            {'model': 'commercialsoft.categorie', 'pk': 10, 'fields': {'nom': 'Medicaments'}},
            {'model': 'commercialsoft.produit', 'pk': 20, 'fields': {
                'codebare': None, 'categorie': 10, 'libelle': 'Paracetamol', 'quantite': 100,
                'prixAchat': '500', 'prixEnGros': '700', 'prixDetail': '1000', 'autrePrix': '0',
                'date': '2026-01-01', 'datePeremption': '2027-01-01', 'seuil': 5,
                'commentaire': None, 'quantiteTotal': 100, 'special': True,
            }},
            {'model': 'commercialsoft.client', 'pk': 30, 'fields': {
                'societe': None, 'nom': 'Client Ancien', 'telephone': '620000001', 'adresse': None,
                'email': None, 'matricule': None, 'pourcentage': 0, 'detteMaximale': 0, 'user': None,
            }},
            {'model': 'commercialsoft.clientspecial', 'pk': 40, 'fields': {
                'nom': 'Diallo', 'prenom': 'Fatou', 'telephone': '620000002',
            }},
            {'model': 'commercialsoft.commande', 'pk': 50, 'fields': {
                'user': 1, 'client': 30, 'clientSpecial': 40, 'montant': 2000, 'remise': 0,
                'date': '2026-01-15T10:00:00+00:00', 'typeVente': 'detail', 'typePayement': 'Espece',
                'montantAchat': 1000, 'client_uid': 'uid-ancien-50',
            }},
            {'model': 'commercialsoft.commandeproduit', 'pk': 60, 'fields': {
                'produit': 20, 'commande': 50, 'quantite': 2, 'date': '2026-01-15', 'prix': 1000,
            }},
        ],
    }


class ProduitsSpeciauxTests(TestCase):
    """Verifie le fonctionnement de ClientSpecial et son etancheite entre tenants."""


class UtilisateurDeEntrepriseTests(TestCase):
    """CustomUser n'est pas un TenantScopedModel (login partage par tout le
    Saas) : ces helpers doivent etre le seul point de resolution d'un
    utilisateur a partir d'un id fourni par le client, pour ne jamais
    exposer/filtrer par un compte d'une autre entreprise."""


    def setUp(self):
        User = get_user_model()
        self.entreprise_a = Entreprise.objects.create(nom="Boutique A", ville="Conakry")
        self.entreprise_b = Entreprise.objects.create(nom="Boutique B", ville="Kankan")

        self.user_a = User.objects.create_user(username="vendeur_a", password="secret123", entreprise=self.entreprise_a)
        self.user_b = User.objects.create_user(username="vendeur_b", password="secret123", entreprise=self.entreprise_b)
        permission_vente = Permission.objects.get(codename="view_commande")
        self.user_a.user_permissions.add(permission_vente)
        self.user_b.user_permissions.add(permission_vente)

        self.categorie_a = Categorie.objects.create(entreprise=self.entreprise_a, nom="Medicaments")
        self.produit_special_a = Produit.objects.create(
            entreprise=self.entreprise_a,
            categorie=self.categorie_a,
            libelle="Antibiotique",
            quantite=50,
            prixAchat=1000,
            prixEnGros=1500,
            prixDetail=2000,
            special=True,
        )

    def test_sync_ventes_cree_le_client_special_scope_a_lentreprise(self):
        self.client.login(username="vendeur_a", password="secret123")
        payload = {
            "id_local": "abc123",
            "user": self.user_a.id,
            "lignes": [{"produit_id": self.produit_special_a.id, "quantite": 2, "prix": 2000}],
            "montant": 4000,
            "remise": 0,
            "date": "2026-08-17",
            "typeVente": "detail",
            "typePayement": "Espece",
            "clientSpecialNom": "Diallo",
            "clientSpecialPrenom": "Aminata",
            "clientSpecialTelephone": "622334455",
        }
        response = self.client.post(
            reverse("sync_ventes"), data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(response.status_code, 200, response.content)

        self.assertEqual(ClientSpecial.objects.count(), 1)
        client_special = ClientSpecial.objects.get()
        self.assertEqual(client_special.entreprise, self.entreprise_a)
        self.assertEqual(client_special.telephone, "622334455")

        commande = Commande.objects.get(client_uid="abc123")
        self.assertEqual(commande.clientSpecial, client_special)
        self.assertEqual(commande.entreprise, self.entreprise_a)

    def test_client_special_dune_entreprise_invisible_pour_une_autre(self):
        ClientSpecial.objects.create(entreprise=self.entreprise_a, nom="Diallo", telephone="622334455")

        self.client.login(username="vendeur_b", password="secret123")
        response = self.client.post(reverse("rechercheClientSpecial"), data={"recherche": "Diallo"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["clients"], [])

    def test_recherche_client_special_globale_ne_remonte_que_lentreprise_courante(self):
        commande = Commande.objects.create(
            entreprise=self.entreprise_a,
            user=self.user_a,
            montant=2000,
            montantAchat=1000,
        )
        CommandeProduit.objects.create(
            entreprise=self.entreprise_a,
            commande=commande,
            produit=self.produit_special_a,
            quantite=1,
            prix=2000,
        )

        self.client.login(username="vendeur_b", password="secret123")
        response = self.client.post(reverse("rechercheClientSpecial"), data={"recherche": ""})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["global"])
        self.assertEqual(data["achats"], [])


class ModifierCommandeTests(TestCase):
    @staticmethod
    def _permissions_commande():
        return Permission.objects.filter(codename__in=["change_commande", "view_commande"])

    def setUp(self):
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique C", ville="Nzerekore")
        groupe_admin, _ = Group.objects.get_or_create(name="Administrateur")
        self.user = User.objects.create_user(username="gerant_c", password="secret123", entreprise=self.entreprise)
        self.user.groups.add(groupe_admin)
        self.user.user_permissions.add(*self._permissions_commande())
        self.client.login(username="gerant_c", password="secret123")

        self.produit = Produit.objects.create(
            entreprise=self.entreprise,
            libelle="Riz 25kg",
            quantite=20,
            prixAchat=100000,
            prixEnGros=110000,
            prixDetail=120000,
        )
        self.commande = Commande.objects.create(
            entreprise=self.entreprise,
            user=self.user,
            montant=120000,
            montantAchat=100000,
        )
        CommandeProduit.objects.create(
            entreprise=self.entreprise,
            commande=self.commande,
            produit=self.produit,
            quantite=1,
            prix=120000,
        )
        self.produit.quantite = 19
        self.produit.save()

    def test_page_modification_commande_s_affiche(self):
        response = self.client.get(reverse("commerce_modVente", args=[self.commande.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Modifier la commande")

    def test_page_client_special_s_affiche(self):
        response = self.client.get(reverse("commerce_clientSpecial"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Historique client produit special")

    def test_modification_reajuste_le_stock(self):
        response = self.client.post(
            reverse("commerce_modVente", args=[self.commande.id]),
            data={
                "jsonDataInput": json.dumps([
                    {"produit_id": self.produit.id, "quantite": 3, "prix": 120000},
                ]),
                "date": "2026-08-17",
                "typeVente": "detail",
                "typePayement": "Espece",
                "remise": "0",
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["success"])

        self.produit.refresh_from_db()
        # stock initial 20, -1 (vente d'origine) puis reajuste +1 -3 (nouvelle vente) = 17
        self.assertEqual(self.produit.quantite, 17)

        self.commande.refresh_from_db()
        self.assertEqual(self.commande.montant, 360000)


class ImportEntrepriseModuleTests(TestCase):
    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique D", ville="Labe")
        self.autre_entreprise = Entreprise.objects.create(nom="Boutique E", ville="Mamou")
        User = get_user_model()
        self.superadmin = User.objects.create_superuser(username="root", password="secret123")

    def test_analyser_signale_le_produit_deja_present(self):
        Produit.objects.create(
            entreprise=self.entreprise, libelle="Paracetamol", quantite=1,
            prixAchat=1, prixEnGros=1, prixDetail=1,
        )
        rapport = import_entreprise_module.analyser(_paquet_export_exemple(), self.entreprise)
        self.assertTrue(any("Paracetamol" in c for c in rapport['conflits']))
        self.assertEqual(rapport['utilisateurs'][0]['username'], 'ancien_vendeur')

    def test_executer_cree_et_scope_toutes_les_donnees(self):
        paquet = _paquet_export_exemple()
        mapping = {1: {'action': 'creer'}}
        rapport = import_entreprise_module.executer(paquet, self.entreprise, mapping, self.superadmin)

        self.assertEqual(rapport['crees']['commercialsoft.produit'], 1)
        self.assertEqual(rapport['crees']['commercialsoft.commande'], 1)
        self.assertIn('ancien_vendeur', rapport['comptes_crees'])

        produit = Produit.objects.get(libelle="Paracetamol")
        self.assertEqual(produit.entreprise, self.entreprise)
        self.assertTrue(produit.special)

        client_special = ClientSpecial.objects.get(telephone="620000002")
        self.assertEqual(client_special.entreprise, self.entreprise)

        commande = Commande.objects.get(client_uid="uid-ancien-50")
        self.assertEqual(commande.entreprise, self.entreprise)
        self.assertEqual(commande.clientSpecial, client_special)
        self.assertEqual(commande.user.username, "ancien_vendeur")

        self.assertTrue(ImportJournal.objects.filter(entreprise=self.entreprise, empreinte_sha256="abc123").exists())

    def test_executer_refuse_le_double_import(self):
        paquet = _paquet_export_exemple()
        mapping = {1: {'action': 'creer'}}
        import_entreprise_module.executer(paquet, self.entreprise, mapping, self.superadmin)

        with self.assertRaises(ValueError):
            import_entreprise_module.executer(paquet, self.entreprise, {1: {'action': 'creer'}}, self.superadmin)

    def test_import_ne_fuite_pas_vers_une_autre_entreprise(self):
        paquet = _paquet_export_exemple()
        import_entreprise_module.executer(paquet, self.entreprise, {1: {'action': 'creer'}}, self.superadmin)

        self.assertFalse(Produit.objects.filter(entreprise=self.autre_entreprise, libelle="Paracetamol").exists())
        self.assertFalse(Client.objects.filter(entreprise=self.autre_entreprise, nom="Client Ancien").exists())
        self.assertFalse(ClientSpecial.objects.filter(entreprise=self.autre_entreprise).exists())

    def test_lier_a_un_utilisateur_saas_existant_ne_cree_pas_de_compte(self):
        User = get_user_model()
        vendeur_existant = User.objects.create_user(username="vendeur_existant", password="x", entreprise=self.entreprise)
        paquet = _paquet_export_exemple()
        rapport = import_entreprise_module.executer(
            paquet, self.entreprise, {1: {'action': 'lier', 'user_id': vendeur_existant.id}}, self.superadmin,
        )
        self.assertEqual(rapport['comptes_crees'], [])
        commande = Commande.objects.get(client_uid="uid-ancien-50")
        self.assertEqual(commande.user, vendeur_existant)

    def _paquet_avec_client_portail(self, empreinte, nom_client="Client Avec Compte"):
        return {
            'format_version': 1,
            'exporte_le': '2026-08-01T00:00:00+00:00',
            'empreinte_sha256': empreinte,
            'compteurs': {},
            'objets': [
                {'model': 'accounts.customuser', 'pk': 1, 'fields': {
                    'username': 'ancien_vendeur', 'first_name': '', 'last_name': '',
                    'is_active': True, 'groupes': ['Administrateur'],
                }},
                {'model': 'accounts.customuser', 'pk': 2, 'fields': {
                    'username': 'ancien_client_portail', 'first_name': '', 'last_name': '',
                    'is_active': True, 'groupes': ['Client Boutique'],
                }},
                {'model': 'commercialsoft.client', 'pk': 30, 'fields': {
                    'societe': None, 'nom': nom_client, 'telephone': '620000001', 'adresse': None,
                    'email': None, 'matricule': None, 'pourcentage': 0, 'detteMaximale': 0, 'user': 2,
                }},
            ],
        }

    def test_executer_relie_le_compte_portail_dun_client_cree(self):
        """Le compte portail (Client.user, cote main) doit etre restaure a
        l'import, sinon hasattr(user, 'client_profile') devient faux et le
        client se retrouve route vers le tableau de bord staff au login."""
        paquet = self._paquet_avec_client_portail('empreinte-client-portail-1')
        mapping = {1: {'action': 'creer'}, 2: {'action': 'creer'}}
        import_entreprise_module.executer(paquet, self.entreprise, mapping, self.superadmin)

        client = Client.objects.get(entreprise=self.entreprise, nom="Client Avec Compte")
        compte_portail = get_user_model().objects.get(username='ancien_client_portail')
        self.assertEqual(client.user_id, compte_portail.id)
        self.assertTrue(hasattr(compte_portail, 'client_profile'))
        self.assertEqual(compte_portail.client_profile, client)

    def test_executer_relie_le_compte_portail_dun_client_deja_existant_sans_lien(self):
        """Un client deja reutilise (meme nom pour l'entreprise cible) mais
        sans compte portail doit recevoir celui de l'export, sans dupliquer
        le client (principe : jamais d'ecrasement, mais pas d'orphelin non plus)."""
        Client.objects.create(
            entreprise=self.entreprise, nom="Client Avec Compte",
            pourcentage=0, detteMaximale=0,
        )
        paquet = self._paquet_avec_client_portail('empreinte-client-portail-2')
        mapping = {1: {'action': 'creer'}, 2: {'action': 'creer'}}
        rapport = import_entreprise_module.executer(paquet, self.entreprise, mapping, self.superadmin)

        self.assertEqual(rapport['reutilises'].get('commercialsoft.client'), 1)
        client = Client.objects.get(entreprise=self.entreprise, nom="Client Avec Compte")
        compte_portail = get_user_model().objects.get(username='ancien_client_portail')
        self.assertEqual(client.user_id, compte_portail.id)

    def test_executer_ne_pas_ecraser_un_compte_portail_deja_lie(self):
        """Un client reutilise qui a deja son propre compte portail cote Saas
        ne doit jamais se faire reassigner celui de l'export."""
        User = get_user_model()
        compte_saas_existant = User.objects.create_user(
            username="compte_saas_deja_la", password="x", entreprise=self.entreprise,
        )
        client_existant = Client.objects.create(
            entreprise=self.entreprise, nom="Client Avec Compte",
            pourcentage=0, detteMaximale=0, user=compte_saas_existant,
        )
        paquet = self._paquet_avec_client_portail('empreinte-client-portail-3')
        mapping = {1: {'action': 'creer'}, 2: {'action': 'creer'}}
        import_entreprise_module.executer(paquet, self.entreprise, mapping, self.superadmin)

        client_existant.refresh_from_db()
        self.assertEqual(client_existant.user_id, compte_saas_existant.id)


class ReparationImportClientPortailTests(TestCase):
    """Outil de reparation pour les Client importes AVANT le correctif du
    lien vers leur compte portail (import_entreprise.executer) : rejoue le
    meme fichier d'export deja utilise, sans repasser par un nouvel import
    (bloque par le controle 'deja importe')."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique G", ville="Kindia")
        User = get_user_model()
        self.superadmin = User.objects.create_superuser(username="root3", password="secret123")

    def _paquet(self, empreinte, nom_client="Client Avec Compte"):
        return {
            'format_version': 1,
            'exporte_le': '2026-08-01T00:00:00+00:00',
            'empreinte_sha256': empreinte,
            'compteurs': {},
            'objets': [
                {'model': 'accounts.customuser', 'pk': 1, 'fields': {
                    'username': 'ancien_vendeur', 'first_name': '', 'last_name': '',
                    'is_active': True, 'groupes': ['Administrateur'],
                }},
                {'model': 'accounts.customuser', 'pk': 2, 'fields': {
                    'username': 'ancien_client_portail', 'first_name': '', 'last_name': '',
                    'is_active': True, 'groupes': ['Client Boutique'],
                }},
                {'model': 'commercialsoft.client', 'pk': 30, 'fields': {
                    'societe': None, 'nom': nom_client, 'telephone': '620000001', 'adresse': None,
                    'email': None, 'matricule': None, 'pourcentage': 0, 'detteMaximale': 0, 'user': 2,
                }},
            ],
        }

    def _importer_sans_lien(self, paquet):
        """Simule un import fait avant le correctif : le Client se retrouve
        sans compte portail, mais le compte Saas existe deja (cas --creer)."""
        mapping = {1: {'action': 'creer'}, 2: {'action': 'creer'}}
        import_entreprise_module.executer(paquet, self.entreprise, mapping, self.superadmin)
        Client.objects.filter(entreprise=self.entreprise, nom="Client Avec Compte").update(user=None)

    def test_analyser_resout_automatiquement_le_meme_nom_dutilisateur(self):
        paquet = self._paquet('empreinte-reparation-1')
        self._importer_sans_lien(paquet)

        rapport = reparation_module.analyser_reparation(paquet, self.entreprise)
        self.assertEqual(rapport['resolus'], [{
            'client': 'Client Avec Compte', 'username': 'ancien_client_portail',
            'user_id': get_user_model().objects.get(username='ancien_client_portail').id,
        }])
        self.assertEqual(rapport['deja_lies'], [])
        self.assertEqual(rapport['ambigus'], [])

    def test_executer_reparation_relie_automatiquement(self):
        paquet = self._paquet('empreinte-reparation-2')
        self._importer_sans_lien(paquet)

        rapport = reparation_module.executer_reparation(paquet, self.entreprise)
        self.assertEqual(rapport['lies'], ['Client Avec Compte'])

        client = Client.objects.get(entreprise=self.entreprise, nom="Client Avec Compte")
        compte_portail = get_user_model().objects.get(username='ancien_client_portail')
        self.assertEqual(client.user_id, compte_portail.id)

    def test_executer_reparation_ne_touche_pas_un_client_deja_relie(self):
        paquet = self._paquet('empreinte-reparation-3')
        self._importer_sans_lien(paquet)
        client = Client.objects.get(entreprise=self.entreprise, nom="Client Avec Compte")
        autre_compte = get_user_model().objects.create_user(
            username="deja_correct", password="x", entreprise=self.entreprise,
        )
        client.user = autre_compte
        client.save(update_fields=['user'])

        rapport = reparation_module.executer_reparation(paquet, self.entreprise)
        self.assertEqual(rapport['lies'], [])

        client.refresh_from_db()
        self.assertEqual(client.user_id, autre_compte.id)

    def test_executer_reparation_avec_lier_explicite_pour_un_cas_ambigu(self):
        paquet = self._paquet('empreinte-reparation-4')
        # Le compte Saas n'a pas garde le meme username (ex : relie via --lier
        # a un compte deja existant lors de l'import d'origine).
        mapping = {1: {'action': 'creer'}, 2: {'action': 'creer'}}
        import_entreprise_module.executer(paquet, self.entreprise, mapping, self.superadmin)
        client = Client.objects.get(entreprise=self.entreprise, nom="Client Avec Compte")
        compte_reel = client.user
        compte_reel.username = "nom_different_du_username_saas"
        compte_reel.save(update_fields=['username'])
        client.user = None
        client.save(update_fields=['user'])

        rapport_analyse = reparation_module.analyser_reparation(paquet, self.entreprise)
        self.assertEqual(rapport_analyse['ambigus'], [{
            'client': 'Client Avec Compte', 'ancien_username': 'ancien_client_portail',
        }])

        rapport = reparation_module.executer_reparation(
            paquet, self.entreprise, overrides={'Client Avec Compte': 'nom_different_du_username_saas'},
        )
        self.assertEqual(rapport['lies'], ['Client Avec Compte'])
        client.refresh_from_db()
        self.assertEqual(client.user_id, compte_reel.id)


class ImportEntrepriseViewTests(TestCase):
    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        self.dossier_temp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier_temp, ignore_errors=True)
        reglage = override_settings(IMPORT_TEMP_DIR=self.dossier_temp)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.entreprise = Entreprise.objects.create(nom="Boutique F", ville="Boke")
        User = get_user_model()
        self.superadmin = User.objects.create_superuser(username="root2", password="secret123")
        self.gerant = User.objects.create_user(username="gerant_f", password="secret123", entreprise=self.entreprise)

    def _fichier_export(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        contenu = json.dumps(_paquet_export_exemple()).encode('utf-8')
        return SimpleUploadedFile("export.json", contenu, content_type="application/json")

    def test_disque_plein_affiche_un_message_au_lieu_dune_erreur_500(self):
        from unittest import mock
        self.client.login(username="root2", password="secret123")
        with mock.patch("CommercialSoft.views.json.dump", side_effect=OSError(122, "Disk quota exceeded")):
            response = self.client.post(reverse("importEntreprise"), data={
                'etape': '1', 'fichier': self._fichier_export(), 'entreprise_id': self.entreprise.id,
            }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "espace disque")
        import os
        self.assertEqual(os.listdir(self.dossier_temp), [])

    def test_jeton_invalide_refuse(self):
        self.client.login(username="root2", password="secret123")
        response = self.client.post(reverse("importEntreprise"), data={
            'etape': '2', 'token': '../../etc/passwd', 'entreprise_id': self.entreprise.id,
        }, follow=True)
        self.assertContains(response, "Session d&#x27;import invalide")

    def test_anciens_fichiers_temporaires_nettoyes(self):
        import os
        import time
        ancien = os.path.join(self.dossier_temp, "wcs_import_" + "a" * 32 + ".json")
        with open(ancien, "w") as f:
            f.write("{}")
        vieux = time.time() - 2 * 24 * 3600
        os.utime(ancien, (vieux, vieux))
        self.client.login(username="root2", password="secret123")
        etape1 = self.client.post(reverse("importEntreprise"), data={
            'etape': '1', 'fichier': self._fichier_export(), 'entreprise_id': self.entreprise.id,
        })
        self.assertEqual(etape1.status_code, 200)
        self.assertFalse(os.path.exists(ancien))
        self.assertTrue(os.path.exists(os.path.join(self.dossier_temp, f"wcs_import_{etape1.context['token']}.json")))

    def test_reservee_au_superadmin(self):
        self.client.login(username="gerant_f", password="secret123")
        response = self.client.get(reverse("importEntreprise"))
        self.assertEqual(response.status_code, 403)

    def test_import_correct_meme_si_le_superadmin_navigue_une_autre_entreprise(self):
        """Le superadmin a 'Boutique F' comme entreprise courante en session
        (choisie sur une autre page) mais importe vers une AUTRE entreprise :
        le filtrage automatique par entreprise courante ne doit jamais se
        combiner avec les filtres explicites du moteur d'import (sinon les
        verifications de doublon renverraient toujours "rien trouve" et
        dupliqueraient les donnees a chaque import)."""
        autre_entreprise = Entreprise.objects.create(nom="Boutique G", ville="Kindia")
        Produit.objects.create(
            entreprise=autre_entreprise, libelle="Paracetamol", quantite=1,
            prixAchat=1, prixEnGros=1, prixDetail=1,
        )

        self.client.login(username="root2", password="secret123")
        # Le superadmin choisit "Boutique F" comme entreprise courante (session)
        self.client.post(reverse('choisir_entreprise'), data={'entreprise_id': self.entreprise.id})

        etape1 = self.client.post(reverse("importEntreprise"), data={
            'etape': '1', 'fichier': self._fichier_export(), 'entreprise_id': autre_entreprise.id,
        })
        self.assertEqual(etape1.status_code, 200)
        rapport = etape1.context['rapport']
        self.assertTrue(any("Paracetamol" in c for c in rapport['conflits']))

        etape2 = self.client.post(reverse("importEntreprise"), data={
            'etape': '2', 'token': etape1.context['token'], 'entreprise_id': autre_entreprise.id,
            'mapping_1': 'creer',
        })
        self.assertEqual(etape2.status_code, 200)

        # Le produit deja existant pour "Boutique G" doit avoir ete reutilise,
        # jamais duplique
        self.assertEqual(Produit.objects.filter(entreprise=autre_entreprise, libelle="Paracetamol").count(), 1)

    def test_parcours_complet_upload_puis_confirmation(self):
        self.client.login(username="root2", password="secret123")

        etape1 = self.client.post(reverse("importEntreprise"), data={
            'etape': '1', 'fichier': self._fichier_export(), 'entreprise_id': self.entreprise.id,
        })
        self.assertEqual(etape1.status_code, 200)
        self.assertContains(etape1, "ancien_vendeur")
        token = etape1.context['token']

        etape2 = self.client.post(reverse("importEntreprise"), data={
            'etape': '2', 'token': token, 'entreprise_id': self.entreprise.id,
            'mapping_1': 'creer',
        })
        self.assertEqual(etape2.status_code, 200)
        self.assertContains(etape2, "Import terminé")

        self.assertTrue(Produit.objects.filter(entreprise=self.entreprise, libelle="Paracetamol").exists())
        self.assertTrue(ImportJournal.objects.filter(entreprise=self.entreprise).exists())


class ResolutionUtilisateurDeEntrepriseTests(TestCase):
    """utilisateur(s)_de_entreprise est le seul point de resolution d'un
    agent pour les listes deroulantes/filtres "Utilisateur" des pages de
    recherche et statistiques : ne doit jamais exposer un utilisateur d'une
    autre entreprise, ni un compte portail client (cree uniquement pour
    qu'un client passe commande a distance, ce n'est pas un agent)."""

    def setUp(self):
        self.entreprise_a = Entreprise.objects.create(nom="Boutique H", ville="Faranah")
        self.entreprise_b = Entreprise.objects.create(nom="Boutique I", ville="Gueckedou")
        User = get_user_model()
        self.vendeur_a = User.objects.create_user(username="vendeur_a", password="x", entreprise=self.entreprise_a)
        self.vendeur_b = User.objects.create_user(username="vendeur_b", password="x", entreprise=self.entreprise_b)

    def test_utilisateur_de_entreprise_refuse_un_id_dune_autre_entreprise(self):
        request = type('R', (), {'entreprise': self.entreprise_a})()
        self.assertIsNone(utilisateur_de_entreprise(request, self.vendeur_b.id))
        self.assertEqual(utilisateur_de_entreprise(request, self.vendeur_a.id), self.vendeur_a)

    def test_utilisateur_de_entreprise_sans_entreprise_resolue_renvoie_none(self):
        request = type('R', (), {'entreprise': None})()
        self.assertIsNone(utilisateur_de_entreprise(request, self.vendeur_a.id))

    def test_utilisateur_de_entreprise_id_invalide_renvoie_none(self):
        request = type('R', (), {'entreprise': self.entreprise_a})()
        self.assertIsNone(utilisateur_de_entreprise(request, "n'importe quoi"))
        self.assertIsNone(utilisateur_de_entreprise(request, None))

    def test_utilisateurs_de_entreprise_exclut_les_autres_entreprises(self):
        request = type('R', (), {'entreprise': self.entreprise_a})()
        noms = set(utilisateurs_de_entreprise(request).values_list('username', flat=True))
        self.assertIn('vendeur_a', noms)
        self.assertNotIn('vendeur_b', noms)

    def test_utilisateurs_de_entreprise_inclut_les_entreprises_additionnelles(self):
        self.vendeur_b.entreprises_additionnelles.add(self.entreprise_a)
        request = type('R', (), {'entreprise': self.entreprise_a})()
        noms = set(utilisateurs_de_entreprise(request).values_list('username', flat=True))
        self.assertIn('vendeur_b', noms)

    def test_utilisateurs_de_entreprise_exclut_les_comptes_portail_client(self):
        compte_portail = get_user_model().objects.create_user(
            username="client_portail_a", password="x", entreprise=self.entreprise_a,
        )
        Client.objects.create(
            entreprise=self.entreprise_a, nom="Client Avec Compte Portail",
            pourcentage=0, detteMaximale=0, user=compte_portail,
        )
        request = type('R', (), {'entreprise': self.entreprise_a})()
        noms = set(utilisateurs_de_entreprise(request).values_list('username', flat=True))
        self.assertIn('vendeur_a', noms)
        self.assertNotIn('client_portail_a', noms)

    def test_utilisateur_de_entreprise_refuse_un_compte_portail_client(self):
        compte_portail = get_user_model().objects.create_user(
            username="client_portail_b", password="x", entreprise=self.entreprise_a,
        )
        Client.objects.create(
            entreprise=self.entreprise_a, nom="Client Avec Compte Portail 2",
            pourcentage=0, detteMaximale=0, user=compte_portail,
        )
        request = type('R', (), {'entreprise': self.entreprise_a})()
        self.assertIsNone(utilisateur_de_entreprise(request, compte_portail.id))


class RechercheVenteTenantScopingTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.entreprise_a = Entreprise.objects.create(nom="Boutique C", ville="Labe")
        self.entreprise_b = Entreprise.objects.create(nom="Boutique D", ville="Mamou")
        self.vendeur_a = User.objects.create_user(username="vendeur_c", password="secret123", entreprise=self.entreprise_a)
        self.vendeur_b = User.objects.create_user(username="vendeur_d", password="secret123", entreprise=self.entreprise_b)
        self.vendeur_a.user_permissions.add(*self._permissions())
        self.client.login(username="vendeur_c", password="secret123")

    @staticmethod
    def _permissions():
        from django.contrib.auth.models import Permission
        return Permission.objects.filter(codename__in=["view_commande", "view_versementgerant"])

    def test_recherche_vente_refuse_un_utilisateur_dune_autre_entreprise(self):
        response = self.client.post(reverse('rechercheVente'), data={
            'idUser': self.vendeur_b.id, 'dateDebut': '', 'dateFin': '',
        })
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['error'], "Utilisateur introuvable")

    def test_recherche_vente_accepte_un_utilisateur_de_la_meme_entreprise(self):
        response = self.client.post(reverse('rechercheVente'), data={
            'idUser': self.vendeur_a.id, 'dateDebut': '', 'dateFin': '',
        })
        self.assertEqual(response.status_code, 200)

    def test_dropdown_produit_vendu_nexpose_pas_les_utilisateurs_dune_autre_entreprise(self):
        response = self.client.get(reverse('commerce_produitVendu'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{self.vendeur_a.id}"')
        self.assertNotContains(response, f'value="{self.vendeur_b.id}"')

    def test_recherche_versementGerant_refuse_un_utilisateur_dune_autre_entreprise(self):
        response = self.client.post(reverse('commerce_rechercheVersementGerant'), data={
            'idGerant': self.vendeur_b.id, 'dateDebut': '2026-01-01', 'dateFin': '2026-12-31',
        })
        self.assertEqual(response.status_code, 404)


class SyncVentesTenantScopingTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.entreprise_a = Entreprise.objects.create(nom="Boutique E", ville="Boke")
        self.entreprise_b = Entreprise.objects.create(nom="Boutique F", ville="Kindia")
        self.vendeur_a = User.objects.create_user(username="vendeur_e", password="secret123", entreprise=self.entreprise_a)
        self.vendeur_b = User.objects.create_user(username="vendeur_f", password="secret123", entreprise=self.entreprise_b)
        from .models import Categorie, Produit
        self.categorie = Categorie.objects.create(entreprise=self.entreprise_a, nom="Cat")
        self.produit = Produit.objects.create(
            entreprise=self.entreprise_a, categorie=self.categorie, libelle="Produit E",
            quantite=10, prixAchat=100, prixEnGros=150, prixDetail=200,
        )

    def _payload(self, user_id):
        return {
            "id_local": "sync-1", "user": user_id,
            "lignes": [{"produit_id": self.produit.id, "quantite": 1, "prix": 200}],
            "montant": 200, "remise": 0, "date": "2026-08-17",
            "typeVente": "detail", "typePayement": "Espece",
        }

    def test_sync_ventes_refuse_dattribuer_la_vente_a_un_utilisateur_dune_autre_entreprise(self):
        self.client.login(username="vendeur_e", password="secret123")
        response = self.client.post(
            reverse("sync_ventes"), data=json.dumps(self._payload(self.vendeur_b.id)), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])

        from .models import Commande
        self.assertFalse(Commande.objects.filter(client_uid="sync-1").exists())

    def test_sync_ventes_fonctionne_pour_un_utilisateur_de_la_meme_entreprise(self):
        self.client.login(username="vendeur_e", password="secret123")
        response = self.client.post(
            reverse("sync_ventes"), data=json.dumps(self._payload(self.vendeur_a.id)), content_type="application/json"
        )
        self.assertEqual(response.status_code, 200, response.content)

        from .models import Commande
        commande = Commande.objects.get(client_uid="sync-1")
        self.assertEqual(commande.user, self.vendeur_a)
        self.assertEqual(commande.entreprise, self.entreprise_a)



class SynchronisationHorsLigneGlobaleTests(TestCase):
    """La synchronisation (ventes + réceptions) doit démarrer dès qu'une
    page s'affiche après connexion, pas seulement quand l'utilisateur ouvre
    la page de vente ou de réception. offline-core.js doit donc être chargé
    sur toute page qui étend starter-page.html, y compris celles qui
    redéfinissent le bloc js (ex. reception2.html)."""

    def setUp(self):
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Sync", ville="Conakry")
        self.user = User.objects.create_user(username="gerant_sync", password="secret123", entreprise=self.entreprise)
        groupe_admin, _ = Group.objects.get_or_create(name="Administrateur")
        self.user.groups.add(groupe_admin)
        self.user.user_permissions.add(*Permission.objects.filter(
            codename__in=["add_livraison", "add_livraisonproduit"]
        ))
        self.client.login(username="gerant_sync", password="secret123")

    def test_offline_core_charge_sur_le_dashboard(self):
        response = self.client.get(reverse('commerce_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "js/offline-core.js")
        self.assertContains(response, "window.CSRF_TOKEN")

    def test_offline_core_charge_sur_reception_malgre_le_bloc_js_redefini(self):
        response = self.client.get(reverse('commerce_reception'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "js/offline-core.js")
        self.assertContains(response, 'id="etatSynchroReception"')

    def test_page_vente_conserve_son_propre_declencheur(self):
        response = self.client.get(reverse('commerce_vente'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "js/offline-core.js")
        self.assertContains(response, 'id="etatSynchro"')


class SyncLivraisonsOfflineTests(TestCase):
    """api_sync_livraisons doit etre idempotent comme sync_ventes (cf. id_local/
    client_uid) : un rejeu du meme id_local (timeout cote offline-core.js alors
    que le premier envoi avait en realite reussi cote serveur) ne doit ni
    recreer la livraison, ni redoubler l'entree de stock du produit."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique Test", ville="Conakry")
        User = get_user_model()
        self.user = User.objects.create_user(
            username="gestionnaire", password="secret123", entreprise=self.entreprise
        )
        self.user.user_permissions.add(*Permission.objects.filter(
            codename__in=["add_livraison", "add_livraisonproduit"]
        ))
        self.client.login(username="gestionnaire", password="secret123")

        self.fournisseur = Fournisseur.objects.create(
            entreprise=self.entreprise, nom="Fournisseur Test", adresse="Conakry", telephone="620000000"
        )
        self.categorie = Categorie.objects.create(entreprise=self.entreprise, nom="Divers")
        self.produit = Produit.objects.create(
            entreprise=self.entreprise, categorie=self.categorie, libelle="Riz",
            quantite=10, quantiteTotal=10, prixAchat=1000, prixEnGros=1200, prixDetail=1500,
        )

    def _payload(self):
        return {
            "id_local": "liv-local-1",
            "fournisseur": self.fournisseur.id,
            "lignes": [{
                "produit_id": self.produit.id, "quantite": 5, "prix": 1100,
                "prixEnGros": 1300, "prixDetail": 1600,
            }],
            "montant": 5500,
            "date": "2026-08-17",
            "typePayement": "Espece",
        }

    def test_sync_cree_la_livraison_et_met_a_jour_le_stock(self):
        response = self.client.post(
            reverse("api_sync_livraisons"), data=json.dumps(self._payload()), content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Livraison.objects.filter(client_uid="liv-local-1").count(), 1)
        self.produit.refresh_from_db()
        self.assertEqual(self.produit.quantite, 15)
        self.assertEqual(self.produit.quantiteTotal, 15)

    def test_rejouer_le_meme_id_local_ne_double_pas_le_stock(self):
        payload = self._payload()
        for _ in range(2):
            response = self.client.post(
                reverse("api_sync_livraisons"), data=json.dumps(payload), content_type="application/json",
            )
            self.assertEqual(response.status_code, 200, response.content)

        self.assertEqual(Livraison.objects.filter(client_uid="liv-local-1").count(), 1)
        self.produit.refresh_from_db()
        self.assertEqual(self.produit.quantite, 15)
        self.assertEqual(self.produit.quantiteTotal, 15)


class AccesReceptionGestionnaireTests(TestCase):
    """@user_passes_test(est_administrateur, est_gestionnaire) etait invalide :
    le 2e argument positionnel de user_passes_test est login_url, pas un second
    test - ca ne faisait donc passer que les Administrateur, et un Gestionnaire
    refuse declenchait un NoReverseMatch nonsense (resolve_url(est_gestionnaire))
    au lieu d'un redirect propre, soit une erreur 500 en pratique. Un
    utilisateur du groupe Gestionnaire (role courant pour la reception au
    quotidien) doit pouvoir acceder aux pages de reception."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique Test", ville="Conakry")
        User = get_user_model()
        self.gestionnaire = User.objects.create_user(
            username="gestionnaire", password="secret123", entreprise=self.entreprise
        )
        groupe_gestionnaire, _ = Group.objects.get_or_create(name="Gestionnaire")
        self.gestionnaire.groups.add(groupe_gestionnaire)
        self.gestionnaire.user_permissions.add(*Permission.objects.filter(
            codename__in=["add_livraison", "add_livraisonproduit"]
        ))
        self.client.login(username="gestionnaire", password="secret123")

    def test_page_reception_accessible_a_un_gestionnaire(self):
        response = self.client.get(reverse("commerce_reception"))
        self.assertEqual(response.status_code, 200)

    def test_api_reception_accessible_a_un_gestionnaire(self):
        response = self.client.get(reverse("api_reception"))
        self.assertEqual(response.status_code, 200)


class SyncLivraisonsLigneInvalideTests(TestCase):
    """Le prix d'achat d'une ligne de reception peut legitimement etre a 0
    (echantillon gratuit, don...) : api_sync_livraisons doit la traiter
    normalement (creer la LivraisonProduit et incrementer le stock), et ne
    doit rejeter une livraison que si AUCUNE de ses lignes n'a pu etre
    traitee (produit introuvable, quantite invalide...), plutot que de
    repondre un succes trompeur pour une facture vide."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique Test", ville="Conakry")
        User = get_user_model()
        self.user = User.objects.create_user(
            username="gestionnaire", password="secret123", entreprise=self.entreprise
        )
        self.user.user_permissions.add(*Permission.objects.filter(
            codename__in=["add_livraison", "add_livraisonproduit"]
        ))
        self.client.login(username="gestionnaire", password="secret123")

        self.fournisseur = Fournisseur.objects.create(
            entreprise=self.entreprise, nom="Fournisseur Test", adresse="Conakry", telephone="620000000"
        )
        self.categorie = Categorie.objects.create(entreprise=self.entreprise, nom="Divers")
        self.produit = Produit.objects.create(
            entreprise=self.entreprise, categorie=self.categorie, libelle="Riz",
            quantite=10, quantiteTotal=10, prixAchat=1000, prixEnGros=1200, prixDetail=1500,
        )

    def test_prix_a_zero_est_accepte_et_met_a_jour_le_stock(self):
        payload = {
            "id_local": "liv-prix-zero",
            "fournisseur": self.fournisseur.id,
            "lignes": [{
                "produit_id": self.produit.id, "quantite": 5, "prix": 0,
                "prixEnGros": 0, "prixDetail": 0,
            }],
            "montant": 0,
            "date": "2026-08-17",
            "typePayement": "Espece",
        }
        response = self.client.post(
            reverse("api_sync_livraisons"), data=json.dumps(payload), content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["success"])

        self.assertEqual(Livraison.objects.filter(client_uid="liv-prix-zero").count(), 1)
        self.assertEqual(LivraisonProduit.objects.filter(produit=self.produit, prix=0).count(), 1)
        self.produit.refresh_from_db()
        self.assertEqual(self.produit.quantite, 15)
        self.assertEqual(self.produit.quantiteTotal, 15)
        self.assertEqual(self.produit.prixAchat, 0)

    def test_aucune_ligne_valide_est_refusee_sans_toucher_au_stock(self):
        payload = {
            "id_local": "liv-produit-introuvable",
            "fournisseur": self.fournisseur.id,
            "lignes": [{
                "produit_id": self.produit.id + 999, "quantite": 5, "prix": 1000,
                "prixEnGros": 0, "prixDetail": 0,
            }],
            "montant": 5000,
            "date": "2026-08-17",
            "typePayement": "Espece",
        }
        response = self.client.post(
            reverse("api_sync_livraisons"), data=json.dumps(payload), content_type="application/json",
        )
        self.assertEqual(response.status_code, 500)
        self.assertFalse(response.json()["success"])

        # Ni la facture ni la mise a jour de stock ne doivent avoir ete
        # enregistrees (transaction annulee dans son ensemble).
        self.assertFalse(Livraison.objects.filter(client_uid="liv-produit-introuvable").exists())
        self.produit.refresh_from_db()
        self.assertEqual(self.produit.quantite, 10)
        self.assertEqual(self.produit.quantiteTotal, 10)


class AnnulationDetteClientTests(TestCase):
    """Un administrateur peut annuler une partie de la dette totale d'un
    client, jamais plus que ce que le client doit. L'annulation réduit le
    solde partout (détail, liste, portail) sans être comptée comme argent
    reçu dans le bilan de caisse."""

    def setUp(self):
        from .models import PretClient, VersementClient
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Annulation", ville="Conakry")
        self.admin = User.objects.create_user(username="admin_annul", password="secret123", entreprise=self.entreprise)
        groupe_admin, _ = Group.objects.get_or_create(name="Administrateur")
        self.admin.groups.add(groupe_admin)
        self.admin.user_permissions.add(*Permission.objects.filter(codename__in=["view_client"]))
        self.vendeur = User.objects.create_user(username="vendeur_annul", password="secret123", entreprise=self.entreprise)
        self.compte_portail = User.objects.create_user(username="portail_annul", password="secret123", entreprise=self.entreprise)
        self.fiche = Client.objects.create(
            entreprise=self.entreprise, nom="Client Endetté", pourcentage=0, detteMaximale=0,
            user=self.compte_portail,
        )
        PretClient.objects.create(entreprise=self.entreprise, client=self.fiche, montant=100000, user=self.admin)
        VersementClient.objects.create(entreprise=self.entreprise, client=self.fiche, montant=30000, user=self.admin)
        self.client.login(username="admin_annul", password="secret123")

    def _annuler(self, montant, motif="Geste commercial"):
        return self.client.post(reverse('commerce_annulerDetteClient', args=[self.fiche.id]), data={
            'montant': montant, 'date': '2026-09-29', 'motif': motif,
        })

    def test_administrateur_annule_une_partie_de_la_dette(self):
        from .models import AnnulationDetteClient
        from .views import totaux_dette_client
        response = self._annuler(20000)
        self.assertRedirects(response, reverse('commerce_detailClient', args=[self.fiche.id]), fetch_redirect_response=False)
        self.assertEqual(AnnulationDetteClient.objects.get().montant, 20000)
        self.assertEqual(totaux_dette_client(self.fiche)['solde'], 50000)

    def test_on_ne_peut_pas_annuler_plus_que_la_dette(self):
        from .models import AnnulationDetteClient
        self._annuler(70001)
        self.assertFalse(AnnulationDetteClient.objects.exists())
        self._annuler(70000)
        self.assertEqual(AnnulationDetteClient.objects.count(), 1)
        self._annuler(1)
        self.assertEqual(AnnulationDetteClient.objects.count(), 1)

    def test_motif_obligatoire_et_montant_positif(self):
        from .models import AnnulationDetteClient
        self._annuler(1000, motif="  ")
        self._annuler(0)
        self._annuler(-500)
        self.assertFalse(AnnulationDetteClient.objects.exists())

    def test_non_administrateur_refuse(self):
        from .models import AnnulationDetteClient
        self.client.login(username="vendeur_annul", password="secret123")
        response = self._annuler(1000)
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Accès refusé", status_code=403)
        self.assertFalse(AnnulationDetteClient.objects.exists())

    def test_solde_affiche_dans_detail_liste_et_reste(self):
        self._annuler(20000)
        detail = self.client.get(reverse('commerce_detailClient', args=[self.fiche.id]))
        self.assertContains(detail, "Geste commercial")
        self.assertEqual(detail.context['solde'], "50 000")
        liste = self.client.post(reverse('commerce_rechercheClient'), data={'idClient': self.fiche.id})
        self.assertEqual(liste.json()['clients'][0]['balance'], 50000)
        reste = self.client.get(reverse('get_reste_client', args=[self.fiche.id]))
        self.assertEqual(reste.json()['balance'], 50000)

    def test_portail_client_voit_le_solde_apres_annulation(self):
        self._annuler(20000)
        self.client.login(username="portail_annul", password="secret123")
        response = self.client.get(reverse('portail_accueil'))
        self.assertEqual(response.context['solde'], 50000)

    def test_bilan_caisse_ignore_les_annulations(self):
        from .views import _calculer_totaux_bilan
        avant = _calculer_totaux_bilan({})
        self._annuler(20000)
        self.assertEqual(_calculer_totaux_bilan({}), avant)

    def test_suppression_retablit_la_dette(self):
        from .models import AnnulationDetteClient
        from .views import totaux_dette_client
        self._annuler(20000)
        annulation = AnnulationDetteClient.objects.get()
        self.client.post(reverse('commerce_supAnnulationDetteClient', args=[annulation.id]))
        self.assertFalse(AnnulationDetteClient.objects.exists())
        self.assertEqual(totaux_dette_client(self.fiche)['solde'], 70000)


class PeremptionProduitsTests(TestCase):
    """Sépare les produits périmés (date dépassée) de ceux en voie de
    péremption (périment dans le délai réglé par l'administrateur)."""

    def setUp(self):
        from datetime import timedelta
        from django.utils.timezone import localdate
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Peremption", ville="Conakry")
        self.admin = User.objects.create_user(username="admin_per", password="secret123", entreprise=self.entreprise)
        groupe_admin, _ = Group.objects.get_or_create(name="Administrateur")
        self.admin.groups.add(groupe_admin)
        self.admin.user_permissions.add(*Permission.objects.filter(codename__in=["view_produit"]))
        self.vendeur = User.objects.create_user(username="vendeur_per", password="secret123", entreprise=self.entreprise)
        jour = localdate()

        def produit(libelle, jours):
            return Produit.objects.create(
                entreprise=self.entreprise, libelle=libelle, quantite=5, prixAchat=1, prixEnGros=1,
                prixDetail=1, datePeremption=jour + timedelta(days=jours),
            )
        self.perime = produit("Déjà périmé", -1)
        self.aujourdhui = produit("Périme aujourd'hui", 0)
        self.dans_2_mois = produit("Dans 2 mois", 60)
        self.dans_5_mois = produit("Dans 5 mois", 150)
        self.client.login(username="admin_per", password="secret123")

    def _libelles(self, etat):
        response = self.client.get(reverse('commerce_produitPerime'), {'etat': etat})
        self.assertEqual(response.status_code, 200)
        return {p.libelle for p in response.context['listes']}

    def test_perimes_et_en_voie_sont_separes(self):
        self.assertEqual(self._libelles('perime'), {"Déjà périmé"})
        self.assertEqual(self._libelles('proche'), {"Périme aujourd'hui", "Dans 2 mois"})

    def test_administrateur_regle_le_delai(self):
        self.client.post(reverse('commerce_parametrePeremption'), {'delai': 6})
        self.entreprise.refresh_from_db()
        self.assertEqual(self.entreprise.delai_alerte_peremption_mois, 6)
        self.assertIn("Dans 5 mois", self._libelles('proche'))

    def test_delai_invalide_refuse(self):
        for valeur in (0, 61, 'abc'):
            self.client.post(reverse('commerce_parametrePeremption'), {'delai': valeur})
        self.entreprise.refresh_from_db()
        self.assertEqual(self.entreprise.delai_alerte_peremption_mois, 3)

    def test_non_administrateur_ne_peut_pas_regler(self):
        self.client.login(username="vendeur_per", password="secret123")
        self.client.post(reverse('commerce_parametrePeremption'), {'delai': 12})
        self.entreprise.refresh_from_db()
        self.assertEqual(self.entreprise.delai_alerte_peremption_mois, 3)

    def test_tableau_de_bord_compte_les_deux(self):
        response = self.client.get(reverse('commerce_dashboard'))
        self.assertEqual(response.context['produits_perimes'], 1)
        self.assertEqual(response.context['produits_proches'], 2)

    def test_pdf_en_voie_de_peremption(self):
        response = self.client.post(reverse('commerce_etatProduitPerime'), {'etat': 'proche'})
        self.assertEqual(response.status_code, 200)

    def test_produit_non_perissable_exclu_partout(self):
        Produit.objects.filter(pk__in=[self.perime.pk, self.dans_2_mois.pk]).update(perissable=False)
        self.assertEqual(self._libelles('perime'), set())
        self.assertEqual(self._libelles('proche'), {"Périme aujourd'hui"})
        response = self.client.get(reverse('commerce_dashboard'))
        self.assertEqual(response.context['produits_perimes'], 0)
        self.assertEqual(response.context['produits_proches'], 1)

    def test_marquer_ne_perime_pas_depuis_la_liste(self):
        self.admin.user_permissions.add(*Permission.objects.filter(codename="change_produit"))
        response = self.client.post(reverse('commerce_produitNonPerissable', args=[self.perime.id]), {'etat': 'perime'})
        self.assertEqual(response.status_code, 302)
        self.perime.refresh_from_db()
        self.assertFalse(self.perime.perissable)
        self.assertEqual(self._libelles('perime'), set())

    def test_marquer_ne_perime_pas_exige_la_permission(self):
        self.client.post(reverse('commerce_produitNonPerissable', args=[self.perime.id]))
        self.perime.refresh_from_db()
        self.assertTrue(self.perime.perissable)

    def test_ajouter_mois_fin_de_mois(self):
        from datetime import date
        from .views import _ajouter_mois
        self.assertEqual(_ajouter_mois(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(_ajouter_mois(date(2026, 11, 15), 3), date(2027, 2, 15))


class PaginationChoixTests(TestCase):
    """L'utilisateur choisit 30, 50, 100 lignes ou « tous » sur les listes
    paginées ; le choix est retenu dans la session."""

    PAGES = [
        'commerce_fournisseur', 'commerce_categorie', 'commerce_produit', 'commerce_produitPerime',
        'commerce_produitEnRupture', 'commerce_depense', 'commerce_categorieDepense',
        'commerce_decaissement', 'commerce_categorieDecaissement', 'commerce_versementClient',
        'commerce_versementGerant', 'commerce_pretClient', 'commerce_versementFournisseur',
        'commerce_detteFournisseur', 'commerce_client', 'commerce_societe',
        'demandes_commande_liste', 'demandes_commande_historique',
    ]

    def setUp(self):
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Pagination", ville="Conakry")
        self.admin = User.objects.create_user(username="admin_pag", password="secret123", entreprise=self.entreprise)
        groupe_admin, _ = Group.objects.get_or_create(name="Administrateur")
        self.admin.groups.add(groupe_admin)
        self.admin.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        Categorie.objects.bulk_create([
            Categorie(entreprise=self.entreprise, nom=f"Categorie {i:03d}") for i in range(120)
        ])
        self.client.login(username="admin_pag", password="secret123")

    def _page(self, **params):
        return self.client.get(reverse('commerce_categorie'), params).context['listes']

    def test_30_lignes_par_defaut(self):
        page = self._page()
        self.assertEqual(len(page.object_list), 30)
        self.assertEqual(page.paginator.num_pages, 4)

    def test_choix_50_100_et_tous(self):
        self.assertEqual(len(self._page(par_page=50).object_list), 50)
        self.assertEqual(len(self._page(par_page=100).object_list), 100)
        page = self._page(par_page='tous')
        self.assertEqual(len(page.object_list), 120)
        self.assertEqual(page.paginator.num_pages, 1)

    def test_choix_retenu_et_valeur_invalide_ignoree(self):
        self._page(par_page=100)
        self.assertEqual(len(self._page().object_list), 100)
        self.assertEqual(len(self._page(par_page=7).object_list), 100)

    def test_liens_gardent_les_autres_parametres(self):
        response = self.client.get(reverse('commerce_produitPerime'), {'etat': 'proche', 'par_page': 50})
        self.assertEqual(response.context['listes'].querystring, 'etat=proche')

    def test_toutes_les_pages_listes_affichent_le_choix(self):
        for nom in self.PAGES:
            with self.subTest(page=nom):
                response = self.client.get(reverse(nom), {'par_page': 50})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'name="par_page"')


class ReceptionDatePeremptionTests(SyncLivraisonsOfflineTests):
    """À la réception, la date de péremption du produit est proposée au
    format du champ (MM/AA) et mise à jour comme les prix si elle change."""

    def setUp(self):
        super().setUp()
        from datetime import date
        self.produit.datePeremption = date(2027, 3, 15)
        self.produit.save()

    def _envoyer(self, peremption, id_local):
        payload = self._payload()
        payload["id_local"] = id_local
        payload["lignes"][0]["peremption"] = peremption
        response = self.client.post(
            reverse("api_sync_livraisons"), data=json.dumps(payload), content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.produit.refresh_from_db()

    def test_api_reception_fournit_la_date_et_perissable(self):
        groupe, _ = Group.objects.get_or_create(name="Gestionnaire")
        self.user.groups.add(groupe)
        produit = next(p for p in self.client.get(reverse("api_reception")).json()["produits"] if p["id"] == self.produit.id)
        self.assertEqual(produit["datePeremption"], "2027-03-15")
        self.assertTrue(produit["perissable"])

    def test_meme_mois_garde_la_date_exacte(self):
        from datetime import date
        self._envoyer("03/27", "liv-per-1")
        self.assertEqual(self.produit.datePeremption, date(2027, 3, 15))

    def test_nouvelle_date_met_a_jour_le_produit(self):
        from datetime import date
        self._envoyer("08/28", "liv-per-2")
        self.assertEqual(self.produit.datePeremption, date(2028, 8, 1))

    def test_produit_non_perissable_sans_date(self):
        from datetime import date
        self.produit.perissable = False
        self.produit.save()
        self._envoyer("", "liv-per-3")
        self.assertEqual(self.produit.quantite, 15)
        self.assertEqual(self.produit.datePeremption, date(2027, 3, 15))


class SauvegardeBaseCompleteTests(TestCase):
    """Paramétrage > Sauvegarde : export et restauration de TOUTE la base
    (toutes les entreprises, comptes compris), super-administrateur seul."""

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        reglage = override_settings(IMPORT_TEMP_DIR=self.dossier + "/tmp", SAUVEGARDE_DIR=self.dossier + "/sauvegardes")
        reglage.enable()
        self.addCleanup(reglage.disable)

        User = get_user_model()
        self.entreprise_a = Entreprise.objects.create(nom="Boutique A1", ville="Conakry")
        self.entreprise_b = Entreprise.objects.create(nom="Boutique B1", ville="Kindia")
        self.root = User.objects.create_superuser(username="root_sauv", password="secret123")
        self.vendeur = User.objects.create_user(username="vendeur_sauv", password="motdepasse1", entreprise=self.entreprise_b)
        groupe, _ = Group.objects.get_or_create(name="Administrateur")
        groupe.permissions.add(Permission.objects.get(codename="view_produit"))
        self.vendeur.groups.add(groupe)
        self.produit_a = Produit.objects.create(entreprise=self.entreprise_a, libelle="Sucre", quantite=7, prixAchat=1, prixEnGros=1, prixDetail=1)
        self.produit_b = Produit.objects.create(entreprise=self.entreprise_b, libelle="Huile", quantite=4, prixAchat=1, prixEnGros=1, prixDetail=1)
        self.client.login(username="root_sauv", password="secret123")
        self.client.post(reverse('choisir_entreprise'), data={'entreprise_id': self.entreprise_a.id})

    def _exporter(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        response = self.client.post(reverse('sauvegardeExporter'))
        self.assertEqual(response.status_code, 200)
        contenu = b"".join(response.streaming_content)
        return SimpleUploadedFile("sauvegarde.json.gz", contenu, content_type="application/gzip")

    def _restaurer(self, fichier, confirmation="RESTAURER"):
        etape1 = self.client.post(reverse('sauvegardeImporter'), data={'etape': '1', 'fichier': fichier})
        self.assertEqual(etape1.status_code, 200, etape1.content[:500])
        return self.client.post(reverse('sauvegardeImporter'), data={
            'etape': '2', 'token': etape1.context['token'], 'confirmation': confirmation,
        }, follow=True)

    def test_export_contient_toutes_les_entreprises(self):
        import gzip
        donnees = json.loads(gzip.decompress(self._exporter().read()))
        self.assertEqual(donnees['format'], "wcs-saas-sauvegarde")
        libelles = {o['fields']['libelle'] for o in donnees['objets'] if o['model'].lower() == 'commercialsoft.produit'}
        self.assertEqual(libelles, {"Sucre", "Huile"})
        self.assertTrue(any(o['model'] == 'accounts.customuser' and o['fields']['username'] == 'vendeur_sauv' for o in donnees['objets']))
        self.assertFalse(any(o['model'] in ('auth.permission', 'sessions.session', 'contenttypes.contenttype') for o in donnees['objets']))

    def test_restauration_remet_la_base_dans_letat_sauvegarde(self):
        entreprises_avant = set(Entreprise.objects.values_list('nom', flat=True))
        fichier = self._exporter()
        # Modifications après la sauvegarde
        Produit.all_objects.filter(pk=self.produit_b.pk).delete()
        Produit.objects.create(entreprise=self.entreprise_a, libelle="Ajout après", quantite=1, prixAchat=1, prixEnGros=1, prixDetail=1)
        self.vendeur.set_password("autre")
        self.vendeur.save()
        Entreprise.objects.create(nom="Boutique C1", ville="Labe")

        response = self._restaurer(fichier)
        self.assertContains(response, "Base restaurée")

        self.assertEqual(set(Produit.all_objects.values_list('libelle', flat=True)), {"Sucre", "Huile"})
        self.assertEqual(set(Entreprise.objects.values_list('nom', flat=True)), entreprises_avant)
        self.assertNotIn("Boutique C1", entreprises_avant)
        vendeur = get_user_model().objects.get(username="vendeur_sauv")
        self.assertTrue(vendeur.check_password("motdepasse1"))
        self.assertTrue(vendeur.groups.filter(name="Administrateur", permissions__codename="view_produit").exists())
        import os
        self.assertEqual(len(os.listdir(self.dossier + "/sauvegardes")), 1)

    def test_mauvaise_confirmation_ne_touche_a_rien(self):
        fichier = self._exporter()
        Produit.all_objects.filter(pk=self.produit_b.pk).delete()
        self._restaurer(fichier, confirmation="oui")
        self.assertFalse(Produit.all_objects.filter(libelle="Huile").exists())

    def test_fichier_invalide_refuse(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        fichier = SimpleUploadedFile("x.json", json.dumps(_paquet_export_exemple()).encode(), content_type="application/json")
        response = self.client.post(reverse('sauvegardeImporter'), data={'etape': '1', 'fichier': fichier}, follow=True)
        self.assertContains(response, "pas une sauvegarde de la base SaaS")

    def test_sauvegarde_dune_version_plus_recente_refusee(self):
        import gzip
        from django.core.files.uploadedfile import SimpleUploadedFile
        donnees = json.loads(gzip.decompress(self._exporter().read()))
        donnees['migrations'].append(["CommercialSoft", "9999_future"])
        fichier = SimpleUploadedFile("s.json.gz", gzip.compress(json.dumps(donnees).encode()))
        response = self._restaurer(fichier)
        self.assertContains(response, "version plus récente")
        self.assertTrue(Produit.all_objects.filter(libelle="Huile").exists())

    def test_echec_de_chargement_annule_tout(self):
        from unittest import mock
        fichier = self._exporter()
        Produit.objects.create(entreprise=self.entreprise_a, libelle="Gardé", quantite=1, prixAchat=1, prixEnGros=1, prixDetail=1)
        with mock.patch("CommercialSoft.sauvegarde.call_command", side_effect=RuntimeError("panne")):
            response = self._restaurer(fichier)
        self.assertContains(response, "la base n&#x27;a pas été modifiée")
        self.assertTrue(Produit.all_objects.filter(libelle="Gardé").exists())

    def test_reserve_au_super_administrateur(self):
        self.client.login(username="vendeur_sauv", password="motdepasse1")
        self.assertEqual(self.client.get(reverse('sauvegarde')).status_code, 403)
        self.assertEqual(self.client.post(reverse('sauvegardeExporter')).status_code, 403)
        self.assertEqual(self.client.post(reverse('remiseZeroStock'), {'confirmation': 'ZERO'}).status_code, 403)
        self.produit_b.refresh_from_db()
        self.assertEqual(self.produit_b.quantite, 4)

    def test_remise_a_zero_du_stock_de_lentreprise_courante_seulement(self):
        self.assertEqual(self.client.get(reverse('remiseZeroStock')).status_code, 200)
        self.client.post(reverse('remiseZeroStock'), {'confirmation': 'ZERO'})
        self.produit_a.refresh_from_db()
        self.produit_b.refresh_from_db()
        self.assertEqual(self.produit_a.quantite, 0)
        self.assertEqual(self.produit_b.quantite, 4)

    def test_remise_a_zero_exige_la_confirmation(self):
        self.client.post(reverse('remiseZeroStock'), {'confirmation': 'zero?'})
        self.produit_a.refresh_from_db()
        self.assertEqual(self.produit_a.quantite, 7)


class VersementGerantCommentaireTests(TestCase):
    def setUp(self):
        from django.test import override_settings
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique VG", ville="Conakry")
        self.admin = User.objects.create_user(username="admin_vg", password="secret123", entreprise=self.entreprise)
        groupe, _ = Group.objects.get_or_create(name="Administrateur")
        self.admin.groups.add(groupe)
        self.admin.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="admin_vg", password="secret123")

    def test_commentaire_enregistre_affiche_et_dans_la_recherche(self):
        from .models import VersementGerant
        self.client.post(reverse('commerce_versementGerant'), {
            'user': self.admin.id, 'montant': 50000, 'date': '2026-10-28', 'commentaire': "Dépôt <banque> BICIGUI",
        })
        versement = VersementGerant.objects.get()
        self.assertEqual(versement.commentaire, "Dépôt <banque> BICIGUI")
        page = self.client.get(reverse('commerce_versementGerant'))
        self.assertContains(page, "Dépôt &lt;banque&gt; BICIGUI")
        recherche = self.client.post(reverse('commerce_rechercheVersementGerant'), {
            'idGerant': '0', 'dateDebut': '2026-10-01', 'dateFin': '2026-10-31',
        })
        self.assertEqual(recherche.json()['patients'][0]['commentaire'], "Dépôt <banque> BICIGUI")
        pdf = self.client.post(reverse('commerce_etatVersementGerant'), {
            'idGerant': '0', 'dateDebut': '2026-10-01', 'dateFin': '2026-10-31',
        })
        self.assertEqual(pdf.status_code, 200)

    def test_commentaire_facultatif(self):
        from .models import VersementGerant
        self.client.post(reverse('commerce_versementGerant'), {
            'user': self.admin.id, 'montant': 1000, 'date': '2026-10-28',
        })
        self.assertIsNone(VersementGerant.objects.get().commentaire)


class VersementGerantAgentParEntrepriseTests(VersementGerantCommentaireTests):
    """La liste « Agent » ne propose que les comptes de l'entreprise courante."""

    def setUp(self):
        super().setUp()
        User = get_user_model()
        autre = Entreprise.objects.create(nom="Autre Boutique VG", ville="Kindia")
        self.agent_autre = User.objects.create_user(username="agent_autre_vg", password="x", entreprise=autre)
        self.agent_ici = User.objects.create_user(username="agent_ici_vg", password="x", entreprise=self.entreprise)

    def test_listes_deroulantes_filtrees(self):
        from .models import VersementGerant
        versement = VersementGerant.objects.create(entreprise=self.entreprise, user=self.agent_ici, montant=1)
        for url in (reverse('commerce_versementGerant'), reverse('commerce_listeVersementGerant'),
                    reverse('commerce_modVersementGerant', args=[versement.id])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f'value="{self.agent_ici.id}"')
                self.assertNotContains(response, f'value="{self.agent_autre.id}"')

    def test_agent_dune_autre_entreprise_refuse(self):
        from .models import VersementGerant
        self.client.post(reverse('commerce_versementGerant'), {
            'user': self.agent_autre.id, 'montant': 1000, 'date': '2026-10-29',
        })
        self.assertFalse(VersementGerant.objects.exists())


class QuantiteMaxVenteTests(TestCase):
    """Quantité maximale d'un produit par vente : au-delà, la vente est
    refusée avec un message listant les produits et leur maximum."""

    def setUp(self):
        from .models import Commande
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique QMax", ville="Conakry")
        self.user = User.objects.create_user(username="vendeur_qmax", password="secret123", entreprise=self.entreprise)
        groupe, _ = Group.objects.get_or_create(name="Administrateur")
        self.user.groups.add(groupe)
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.riz = Produit.objects.create(entreprise=self.entreprise, libelle="Riz", quantite=100, prixAchat=1, prixEnGros=1, prixDetail=1, quantiteMaxVente=10)
        self.huile = Produit.objects.create(entreprise=self.entreprise, libelle="Huile", quantite=100, prixAchat=1, prixEnGros=1, prixDetail=1)
        self.client.login(username="vendeur_qmax", password="secret123")
        self.Commande = Commande

    def _sync(self, lignes, id_local):
        return self.client.post(reverse("sync_ventes"), data=json.dumps({
            "id_local": id_local, "user": self.user.id, "typePayement": "Espece", "typeVente": "detail",
            "montant": 1, "remise": 0, "date": "2026-11-08", "lignes": lignes,
        }), content_type="application/json")

    def test_reglage_depuis_le_menu(self):
        url = reverse('produitQuantiteMax', args=[self.huile.id])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {'quantiteMaxVente': '5', 'next': '/commerce/produitDisponible'})
        self.huile.refresh_from_db()
        self.assertEqual(self.huile.quantiteMaxVente, 5)
        self.client.post(url, {'quantiteMaxVente': ''})
        self.huile.refresh_from_db()
        self.assertIsNone(self.huile.quantiteMaxVente)
        self.client.post(url, {'quantiteMaxVente': '0'})
        self.huile.refresh_from_db()
        self.assertIsNone(self.huile.quantiteMaxVente)

    def test_option_dans_le_menu_de_la_liste(self):
        response = self.client.get(reverse('commerce_produit'))
        self.assertContains(response, reverse('produitQuantiteMax', args=[self.riz.id]))
        self.assertContains(response, "Quantité max. par vente (10)")

    def test_vente_au_maximum_acceptee(self):
        response = self._sync([{"produit_id": self.riz.id, "quantite": 10, "prix": 1}], "qmax-1")
        self.assertTrue(response.json()["success"], response.content)
        self.riz.refresh_from_db()
        self.assertEqual(self.riz.quantite, 90)

    def test_vente_au_dela_refusee_avec_le_maximum_dans_le_message(self):
        response = self._sync([
            {"produit_id": self.riz.id, "quantite": 11, "prix": 1},
            {"produit_id": self.huile.id, "quantite": 50, "prix": 1},
        ], "qmax-2")
        self.assertEqual(response.status_code, 400)
        message = response.json()["message"]
        self.assertIn("Riz (max 10, demandé 11)", message)
        self.assertNotIn("Huile", message)
        self.assertFalse(self.Commande.objects.filter(client_uid="qmax-2").exists())
        self.riz.refresh_from_db()
        self.assertEqual(self.riz.quantite, 100)

    def test_lignes_du_meme_produit_additionnees(self):
        response = self._sync([
            {"produit_id": self.riz.id, "quantite": 6, "prix": 1},
            {"produit_id": self.riz.id, "quantite": 6, "prix": 1},
        ], "qmax-3")
        self.assertEqual(response.status_code, 400)
        self.assertIn("demandé 12", response.json()["message"])

    def test_modification_dune_vente_refusee_au_dela(self):
        commande = self.Commande.objects.create(entreprise=self.entreprise, user=self.user, montant=1, montantAchat=1)
        response = self.client.post(reverse('commerce_modVente', args=[commande.id]), {
            'jsonDataInput': json.dumps([{"produit_id": self.riz.id, "quantite": 15, "prix": 1}]),
            'date': '2026-11-08', 'typeVente': 'detail', 'typePayement': 'Espece',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("Riz (max 10, demandé 15)", response.json()["message"])

    def test_api_produits_fournit_le_maximum(self):
        produits = self.client.get(reverse("api_produits")).json()["produits"]
        self.assertEqual(next(p for p in produits if p["id"] == self.riz.id)["quantiteMaxVente"], 10)


class TableauDeBordClientsAvecDetteTests(TestCase):
    """« Dette clients » de l'accueil : nombre de clients dont le solde
    (prêts − paiements − annulations) est strictement positif."""

    def setUp(self):
        from .models import AnnulationDetteClient, PretClient, VersementClient
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Accueil", ville="Conakry")
        autre = Entreprise.objects.create(nom="Autre Accueil", ville="Kindia")
        self.user = User.objects.create_user(username="admin_accueil", password="secret123", entreprise=self.entreprise)
        self.client.login(username="admin_accueil", password="secret123")

        def client(nom, entreprise=self.entreprise):
            return Client.objects.create(entreprise=entreprise, nom=nom, pourcentage=0, detteMaximale=0)

        def pret(c, montant, nb=1):
            for _ in range(nb):
                PretClient.objects.create(entreprise=c.entreprise, client=c, montant=montant, user=self.user)

        doit = client("Doit encore")
        pret(doit, 1000, nb=3)                      # 3 prêts, 1 seul client
        VersementClient.objects.create(entreprise=self.entreprise, client=doit, montant=500, user=self.user)
        rembourse = client("Remboursé")
        pret(rembourse, 1000)
        VersementClient.objects.create(entreprise=self.entreprise, client=rembourse, montant=1000, user=self.user)
        annule = client("Annulé")
        pret(annule, 1000)
        AnnulationDetteClient.objects.create(entreprise=self.entreprise, client=annule, montant=1000, motif="x", user=self.user)
        client("Sans prêt")
        pret(client("Autre entreprise", autre), 1000)

    def test_compte_les_clients_qui_doivent_encore(self):
        response = self.client.get(reverse('commerce_dashboard'))
        self.assertEqual(response.context['total_dettes'], 1)
        self.assertContains(response, "Dette clients")


class MouvementsProduitTests(TestCase):
    """Situation vente > ⚙ > Détail : entrées (réceptions) et sorties
    (ventes) d'un produit, filtrables par période."""

    def setUp(self):
        from datetime import date
        from .models import Commande
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Mouv", ville="Conakry")
        self.user = User.objects.create_user(username="admin_mouv", password="secret123", entreprise=self.entreprise, first_name="Awa")
        groupe, _ = Group.objects.get_or_create(name="Administrateur")
        self.user.groups.add(groupe)
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="admin_mouv", password="secret123")
        e = self.entreprise
        self.produit = Produit.objects.create(entreprise=e, libelle="Sucre", quantite=40, prixAchat=1, prixEnGros=1, prixDetail=1)
        autre = Produit.objects.create(entreprise=e, libelle="Sel", quantite=1, prixAchat=1, prixEnGros=1, prixDetail=1)
        fournisseur = Fournisseur.objects.create(entreprise=e, nom="Fournisseur Mouv", adresse="x", telephone="1")
        for jour, qte, facture in ((date(2026, 10, 5), 30, "F-001"), (date(2026, 11, 5), 20, "F-002")):
            liv = Livraison.objects.create(entreprise=e, fournisseur=fournisseur, date=jour, montant=0, numeroFacture=facture)
            LivraisonProduit.objects.create(entreprise=e, livraison=liv, produit=self.produit, quantite=qte, prix=500, prixDetail=700)
        LivraisonProduit.objects.create(entreprise=e, livraison=liv, produit=autre, quantite=99, prix=1, prixDetail=1)
        client = Client.objects.create(entreprise=e, nom="Mamadou", pourcentage=0, detteMaximale=0)
        for jour, qte in ((date(2026, 10, 10), 4), (date(2026, 11, 8), 6)):
            commande = Commande.objects.create(entreprise=e, user=self.user, client=client, montant=0, montantAchat=0, typePayement="Pret")
            CommandeProduit.objects.create(entreprise=e, commande=commande, produit=self.produit, quantite=qte, prix=700, date=jour)

    def test_menu_detail_dans_situation_vente(self):
        response = self.client.get(reverse('situationVente'))
        self.assertContains(response, "fa-cogs")
        self.assertContains(response, "Détail")
        self.assertContains(response, reverse('mouvementsProduit', args=[0]))

    def test_detail_entrees_et_sorties(self):
        response = self.client.get(reverse('mouvementsProduit', args=[self.produit.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_qte_entree'], 50)
        self.assertEqual(response.context['total_qte_sortie'], 10)
        self.assertEqual(response.context['total_montant_sortie'], "7 000")
        self.assertContains(response, "F-001")
        self.assertContains(response, "Fournisseur Mouv")
        self.assertContains(response, "Mamadou")
        self.assertContains(response, "Awa")

    def test_filtre_par_periode(self):
        response = self.client.get(reverse('mouvementsProduit', args=[self.produit.id]),
                                   {'date_debut': '2026-11-01', 'date_fin': '2026-11-30'})
        self.assertEqual(response.context['total_qte_entree'], 20)
        self.assertEqual(response.context['total_qte_sortie'], 6)
        self.assertNotContains(response, "F-001")

    def test_produit_dune_autre_entreprise_introuvable(self):
        autre_entreprise = Entreprise.objects.create(nom="Autre Mouv", ville="Kindia")
        etranger = Produit.objects.create(entreprise=autre_entreprise, libelle="X", quantite=1, prixAchat=1, prixEnGros=1, prixDetail=1)
        self.assertEqual(self.client.get(reverse('mouvementsProduit', args=[etranger.id])).status_code, 404)


class DetailFournisseurFiltreDatesTests(TestCase):
    """Détail de la situation fournisseur : dettes et paiements filtrés par
    période ; sans date, tout est affiché."""

    def setUp(self):
        from datetime import date
        from .models import DetteFournisseur, VersementFournisseur
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Four", ville="Conakry")
        user = User.objects.create_user(username="admin_four", password="secret123", entreprise=self.entreprise)
        user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="admin_four", password="secret123")
        e = self.entreprise
        self.fournisseur = Fournisseur.objects.create(entreprise=e, nom="Fournisseur Det", adresse="x", telephone="1")
        liv = Livraison.objects.create(entreprise=e, fournisseur=self.fournisseur, montant=0, numeroFacture="FAC-77")
        DetteFournisseur.objects.create(entreprise=e, fournisseur=self.fournisseur, montant=1000, date=date(2026, 10, 1), facture=liv)
        DetteFournisseur.objects.create(entreprise=e, fournisseur=self.fournisseur, montant=3000, date=date(2026, 11, 1))
        VersementFournisseur.objects.create(entreprise=e, fournisseur=self.fournisseur, montant=500, date=date(2026, 10, 15))
        VersementFournisseur.objects.create(entreprise=e, fournisseur=self.fournisseur, montant=2000, date=date(2026, 11, 15))

    def _get(self, **params):
        return self.client.get(reverse('commerce_detailFournisseur', args=[self.fournisseur.id]), params)

    def test_sans_date_tout_est_affiche(self):
        response = self._get()
        self.assertEqual(response.context['total_dette'], "4 000")
        self.assertEqual(response.context['total_payement'], "2 500")
        self.assertEqual(response.context['solde'], "1 500")
        self.assertContains(response, "FAC-77")

    def test_filtre_par_periode(self):
        response = self._get(date_debut='2026-11-01', date_fin='2026-11-30')
        self.assertEqual(response.context['total_dette'], "3 000")
        self.assertEqual(response.context['total_payement'], "2 000")
        self.assertEqual(len(response.context['dettes']), 1)
        self.assertEqual(len(response.context['payements']), 1)

    def test_paiements_affiches_meme_sans_dette_sur_la_periode(self):
        response = self._get(date_debut='2026-10-10', date_fin='2026-10-20')
        self.assertEqual(len(response.context['dettes']), 0)
        self.assertEqual(response.context['total_payement'], "500")
        self.assertContains(response, "Aucune ligne disponible")


class CoherenceDettesClientsCaisseSituationTests(TestCase):
    """Le total des dettes clients doit être le même dans la caisse et dans
    la situation des clients, même après la suppression d'un client (ses
    paiements étaient effacés mais ses prêts gardés sans client, ce qui
    gonflait la caisse)."""

    def setUp(self):
        from .models import PretClient, VersementClient
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Coherence", ville="Conakry")
        self.user = User.objects.create_user(username="admin_coh", password="secret123", entreprise=self.entreprise)
        groupe, _ = Group.objects.get_or_create(name="Administrateur")
        self.user.groups.add(groupe)
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="admin_coh", password="secret123")
        e = self.entreprise
        self.supprime = Client.objects.create(entreprise=e, nom="Ancien client", pourcentage=0, detteMaximale=0)
        PretClient.objects.create(entreprise=e, client=self.supprime, montant=1000000, user=self.user)
        VersementClient.objects.create(entreprise=e, client=self.supprime, montant=900000, user=self.user)
        self.actuel = Client.objects.create(entreprise=e, nom="Client actuel", pourcentage=0, detteMaximale=0)
        PretClient.objects.create(entreprise=e, client=self.actuel, montant=500000, user=self.user)
        # Suppression « à l'ancienne » (avant le blocage) : prêt gardé sans client, paiement effacé
        self.supprime.delete()

    def test_caisse_et_situation_identiques(self):
        caisse = self.client.get(reverse('caisse'))
        situation = self.client.post(reverse('commerce_rechercheClient'), {'idClient': '0'}).json()
        self.assertEqual(caisse.context['dette_client'], "500 000")
        self.assertEqual(situation['total_balance'], 500000)
        self.assertEqual(sum(c['balance'] for c in situation['clients']), 500000)

    def test_caisse_signale_les_prets_sans_client(self):
        caisse = self.client.get(reverse('caisse'))
        self.assertEqual(caisse.context['prets_orphelins_nombre'], 1)
        self.assertContains(caisse, "1 prêt(s) sans client (1 000 000 GNF)")

    def test_suppression_refusee_si_solde_non_nul(self):
        response = self.client.get(reverse('commerce_supClient', args=[self.actuel.id]), follow=True)
        self.assertTrue(Client.objects.filter(pk=self.actuel.pk).exists())
        self.assertContains(response, "son solde est de 500 000 GNF")

    def test_suppression_refusee_si_client_a_trop_paye(self):
        from .models import VersementClient
        VersementClient.objects.create(entreprise=self.entreprise, client=self.actuel, montant=600000, user=self.user)
        self.client.get(reverse('commerce_supClient', args=[self.actuel.id]))
        self.assertTrue(Client.objects.filter(pk=self.actuel.pk).exists())

    def test_suppression_avec_solde_nul_efface_tout_lhistorique(self):
        from .models import AnnulationDetteClient, PretClient, VersementClient
        VersementClient.objects.create(entreprise=self.entreprise, client=self.actuel, montant=300000, user=self.user)
        AnnulationDetteClient.objects.create(entreprise=self.entreprise, client=self.actuel, montant=200000, motif="x", user=self.user)
        avant = self.client.get(reverse('caisse')).context['dette_client']
        self.client.get(reverse('commerce_supClient', args=[self.actuel.id]))
        self.assertFalse(Client.objects.filter(pk=self.actuel.pk).exists())
        self.assertFalse(PretClient.objects.filter(montant=500000).exists())
        self.assertFalse(VersementClient.objects.filter(montant=300000).exists())
        self.assertFalse(AnnulationDetteClient.objects.exists())
        caisse = self.client.get(reverse('caisse'))
        self.assertEqual(caisse.context['dette_client'], avant)
        self.assertEqual(caisse.context['prets_orphelins_nombre'], 1)  # seulement l'ancien prêt orphelin du setUp

    def test_suppression_dun_client_sans_historique_autorisee(self):
        vide = Client.objects.create(entreprise=self.entreprise, nom="Sans historique", pourcentage=0, detteMaximale=0)
        self.client.get(reverse('commerce_supClient', args=[vide.id]))
        self.assertFalse(Client.objects.filter(pk=vide.pk).exists())

    def test_commande_de_diagnostic(self):
        from io import StringIO
        from django.core.management import call_command
        sortie = StringIO()
        call_command('diagnostic_dettes_clients', entreprise="Boutique Coherence", details=True, stdout=sortie)
        texte = sortie.getvalue()
        self.assertIn("ancien calcul caisse : 1 500 000", texte)
        self.assertIn("situation des clients : 500 000", texte)
        self.assertIn("Écart                                  : 1 000 000", texte)
        self.assertIn("1 prêt(s) sans client", texte)


class CircuitArgentCaisseTests(TestCase):
    """Espèce/Banque = argent du patron = solde de départ + versements gérant
    − décaissements. Une réception en espèces et un paiement fournisseur créent
    chacun un décaissement automatique ; l'historique sans décaissement (anciennes
    réceptions importées) ne compte pas. Payer un fournisseur ne change pas le Solde PDG."""

    def setUp(self):
        from .models import Categorie_Decaissement, Decaissement, VersementGerant
        from . import decaissements_auto
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Circuit", ville="Conakry")
        self.user = User.objects.create_user(username="patron_circuit", password="secret123", entreprise=self.entreprise)
        groupe, _ = Group.objects.get_or_create(name="Administrateur")
        self.user.groups.add(groupe)
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="patron_circuit", password="secret123")
        e = self.entreprise
        self.fournisseur = Fournisseur.objects.create(entreprise=e, nom="Fournisseur Circuit", adresse="x", telephone="1")
        VersementGerant.objects.create(entreprise=e, user=self.user, montant=1000000)
        self.reception = Livraison.objects.create(entreprise=e, fournisseur=self.fournisseur, montant=400000, typePayement="Espece")
        decaissements_auto.pour_livraison(self.reception, self.user)
        categorie = Categorie_Decaissement.objects.create(entreprise=e, nom="Loyer")
        Decaissement.objects.create(entreprise=e, motif="Loyer", montant=50000, categorie=categorie, user=self.user)

    def _caisse(self):
        return self.client.get(reverse('caisse')).context

    def _payer_fournisseur(self, montant):
        from django.utils import timezone as tz
        return self.client.post(reverse('commerce_versementFournisseur'), {
            'fournisseur': self.fournisseur.id, 'montant': montant, 'date': tz.localdate().isoformat(),
            'typePayement': 'Espece', 'confirmer_malgre_solde': '1'})

    def _superadmin(self):
        superadmin = get_user_model().objects.create_superuser(username="super_circuit", password="secret123")
        self.client.force_login(superadmin)
        session = self.client.session
        session['entreprise_id'] = self.entreprise.id  # le super-administrateur choisit l'entreprise
        session.save()
        return superadmin

    def _decaissement_reception(self):
        from .models import Decaissement
        return Decaissement.objects.get(livraison=self.reception)

    def test_reception_en_especes_cree_un_decaissement(self):
        d = self._decaissement_reception()
        self.assertTrue(d.automatique)
        self.assertEqual(d.montant, 400000)
        self.assertEqual(self._caisse()['banque'], "550 000")  # 1 000 000 − 400 000 − 50 000

    def test_paiement_fournisseur_cree_un_decaissement(self):
        from .models import Decaissement
        self._payer_fournisseur(200000)
        self.assertEqual(Decaissement.objects.filter(versement_fournisseur__isnull=False).get().montant, 200000)
        self.assertEqual(self._caisse()['banque'], "350 000")

    def test_payer_un_fournisseur_ne_change_pas_le_solde_pdg(self):
        from .models import DetteFournisseur
        DetteFournisseur.objects.create(entreprise=self.entreprise, fournisseur=self.fournisseur, montant=300000)
        avant = self._caisse()['solde_pdg']
        self._payer_fournisseur(300000)
        apres = self._caisse()
        self.assertEqual(apres['solde_pdg'], avant)
        self.assertEqual(apres['solde_fournisseur'], "0")

    def test_achat_a_credit_ne_touche_pas_largent_du_patron(self):
        from . import decaissements_auto
        avant = self._caisse()['banque']
        liv = Livraison.objects.create(entreprise=self.entreprise, fournisseur=self.fournisseur, montant=500000, typePayement="Pret")
        self.assertIsNone(decaissements_auto.pour_livraison(liv, self.user))
        self.assertEqual(self._caisse()['banque'], avant)

    def test_historique_sans_decaissement_non_compte(self):
        import datetime
        Livraison.objects.create(entreprise=self.entreprise, fournisseur=self.fournisseur, montant=900000000,
                                 typePayement="Espece", date=datetime.date(2020, 1, 1), client_uid="apphar-liv:1")
        self.assertEqual(self._caisse()['banque'], "550 000")

    def test_detail_du_calcul_affiche(self):
        self.assertContains(self.client.get(reverse('caisse')), "dont réceptions 400 000")

    def test_decaissement_automatique_protege_par_defaut(self):
        d = self._decaissement_reception()
        self.client.get(reverse('commerce_supDecaissement', args=[d.id]))
        self.assertTrue(type(d).objects.filter(pk=d.pk).exists())  # administrateur : refusé par défaut
        self._superadmin()
        self.client.get(reverse('commerce_supDecaissement', args=[d.id]))
        self.assertFalse(type(d).objects.filter(pk=d.pk).exists())
        self.client.force_login(self.user)
        self.assertEqual(self._caisse()['banque'], "950 000")  # la réception ne compte plus

    def test_reglages_du_super_administrateur(self):
        r = self.client.post(reverse('parametreTresorerie'), {'solde_depart': '5', 'modif_decaissement_auto': 'administrateur'})
        self.assertEqual(r.status_code, 403)  # administrateur : refusé
        self.assertNotContains(self.client.get(reverse('caisse')), "Argent du patron au départ")
        self._superadmin()
        self.client.post(reverse('parametreTresorerie'), {'solde_depart': '250000', 'modif_decaissement_auto': 'administrateur'})
        self.entreprise.refresh_from_db()
        self.assertEqual((self.entreprise.solde_depart_tresorerie, self.entreprise.modif_decaissement_auto), (250000, 'administrateur'))
        self.client.force_login(self.user)
        self.assertEqual(self._caisse()['banque'], "800 000")  # 250 000 + 550 000
        d = self._decaissement_reception()
        self.client.get(reverse('commerce_supDecaissement', args=[d.id]))
        self.assertFalse(type(d).objects.filter(pk=d.pk).exists())  # administrateur autorisé par le réglage

    def test_supprimer_la_reception_au_choix_avec_son_decaissement(self):
        from .models import Decaissement
        url = reverse('commerce_receptionDelete', args=[self.reception.id])
        self.assertContains(self.client.get(url), "Supprimer aussi le décaissement lié")  # demande d'abord
        self.client.post(url, {'supprimer_decaissement_present': '1'})  # case décochée : on garde le décaissement
        self.assertFalse(Livraison.objects.filter(pk=self.reception.pk).exists())
        self.assertEqual(Decaissement.objects.filter(automatique=True).count(), 1)
        autre = Livraison.objects.create(entreprise=self.entreprise, fournisseur=self.fournisseur, montant=7000, typePayement="Espece")
        __import__('CommercialSoft.decaissements_auto', fromlist=['x']).pour_livraison(autre, self.user)
        self.client.post(reverse('commerce_receptionDelete', args=[autre.id]),
                         {'supprimer_decaissement_present': '1', 'supprimer_decaissement': 'on'})
        self.assertFalse(Decaissement.objects.filter(livraison=autre).exists())
        self.assertEqual(Decaissement.objects.filter(automatique=True).count(), 1)

    def test_modifier_le_paiement_met_a_jour_le_decaissement_au_choix(self):
        from django.utils import timezone as tz
        from .models import Decaissement, VersementFournisseur
        self._payer_fournisseur(200000)
        v = VersementFournisseur.objects.get()
        url = reverse('commerce_modVersementFournisseur', args=[v.id])
        donnees = {'fournisseur': self.fournisseur.id, 'montant': 250000, 'date': tz.localdate().isoformat(), 'typePayement': 'Espece'}
        self.assertContains(self.client.get(url), "Mettre à jour aussi le décaissement lié")
        self.client.post(url, {**donnees, 'maj_decaissement_present': '1', 'maj_decaissement': 'on'})
        self.assertEqual(Decaissement.objects.get(versement_fournisseur=v).montant, 250000)
        self.client.post(url, {**donnees, 'montant': 300000, 'maj_decaissement_present': '1'})  # case décochée
        self.assertEqual(Decaissement.objects.get(versement_fournisseur=v).montant, 250000)

    def test_modifier_une_ligne_met_a_jour_le_decaissement_au_choix(self):
        produit = Produit.objects.create(entreprise=self.entreprise, libelle="Riz", quantite=0, prixAchat=1, prixEnGros=1, prixDetail=1)
        ligne = LivraisonProduit.objects.create(entreprise=self.entreprise, livraison=self.reception, produit=produit,
                                                quantite=10, prix=40000, prixDetail=50000)
        self.client.post(reverse('commerce_modReception', args=[ligne.id]), {
            'produit': produit.id, 'quantite': 8, 'prix': 40000, 'prixEnGros': 0, 'prixDetail': 50000,
            'maj_decaissement_present': '1', 'maj_decaissement': 'on'})
        self.assertEqual(self._decaissement_reception().montant, 320000)


class ControleCaissierVersementGerantTests(TestCase):
    """Liste des versements gérant : à verser (calcul du Bilan) / versé /
    manque, pour l'agent et la période choisis."""

    def setUp(self):
        from django.utils import timezone as tz
        from .models import Categorie_Depense, Commande, Depense, PretClient, VersementClient, VersementGerant
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Controle", ville="Conakry")
        e = self.entreprise
        self.patron = User.objects.create_user(username="patron_ctrl", password="secret123", entreprise=e)
        self.patron.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.caissier = User.objects.create_user(username="caissier_ctrl", password="x", entreprise=e)
        autre = User.objects.create_user(username="autre_ctrl", password="x", entreprise=e)
        self.client.login(username="patron_ctrl", password="secret123")
        jour = tz.make_aware(tz.datetime(2026, 11, 20, 10, 0))
        client = Client.objects.create(entreprise=e, nom="Client Ctrl", pourcentage=0, detteMaximale=0)
        # Caissier : vente comptant 300 000, vente à crédit 200 000 (dont 50 000 payés), paiement client 100 000,
        # dépense 20 000 → à verser = 300 000 + 50 000 + 100 000 − 20 000 = 430 000
        Commande.objects.create(entreprise=e, user=self.caissier, montant=300000, montantAchat=0, date=jour)
        credit = Commande.objects.create(entreprise=e, user=self.caissier, montant=200000, montantAchat=0, date=jour, typePayement="Pret", client=client)
        PretClient.objects.create(entreprise=e, client=client, montant=150000, user=self.caissier, commande=credit, date=jour.date())
        VersementClient.objects.create(entreprise=e, client=client, montant=50000, user=self.caissier, date=jour.date())
        VersementClient.objects.create(entreprise=e, client=client, montant=100000, user=self.caissier, date=jour.date())
        categorie = Categorie_Depense.objects.create(entreprise=e, nom="Divers")
        Depense.objects.create(entreprise=e, intitule="Eau", quantite=1, prix=20000, categorie=categorie, user=self.caissier, date=jour.date())
        VersementGerant.objects.create(entreprise=e, user=self.caissier, montant=400000, date=jour.date())
        # Un autre agent ne doit pas être compté quand on filtre le caissier
        Commande.objects.create(entreprise=e, user=autre, montant=999000, montantAchat=0, date=jour)

    def _recherche(self, agent):
        return self.client.post(reverse('commerce_rechercheVersementGerant'), {
            'idGerant': agent, 'dateDebut': '2026-11-20', 'dateFin': '2026-11-20',
        }).json()

    def test_a_verser_verse_et_manque_du_caissier(self):
        donnees = self._recherche(self.caissier.id)
        self.assertEqual(donnees['a_verser'], 430000)
        self.assertEqual(donnees['verse'], 400000)
        self.assertEqual(donnees['manque'], 30000)

    def test_tous_les_agents(self):
        donnees = self._recherche('0')
        self.assertEqual(donnees['a_verser'], 430000 + 999000)
        self.assertEqual(donnees['verse'], 400000)


class BilanAvanceVenteCreditTests(ControleCaissierVersementGerantTests):
    """Bilan : l'avance payée lors d'une vente à crédit ne doit être comptée
    qu'une fois dans la caisse (elle l'était deux fois)."""

    def test_caisse_du_bilan(self):
        response = self.client.post(reverse('rechercheBilan'), {
            'idUser': self.caissier.id, 'dateDebut': '2026-11-20', 'dateFin': '2026-11-20',
        })
        self.assertEqual(response.json()['caisse'], 430000)


class AvertissementPaiementFournisseurTests(CircuitArgentCaisseTests):
    """Paiement fournisseur supérieur à l'argent du patron : avertissement
    avant enregistrement, puis enregistrement possible quand même."""
    # Argent du patron dans le setUp parent : 1 000 000 − 400 000 − 50 000 = 550 000

    def _payer(self, montant, **extra):
        return self.client.post(reverse('commerce_versementFournisseur'), {
            'fournisseur': self.fournisseur.id, 'montant': montant,
            'date': __import__('django.utils.timezone', fromlist=['localdate']).localdate().isoformat(),
            'typePayement': 'Espece', **extra,
        })

    def test_paiement_couvert_enregistre_sans_avertissement(self):
        from .models import VersementFournisseur
        response = self._payer(500000)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(VersementFournisseur.objects.count(), 1)

    def test_paiement_non_couvert_avertit_sans_enregistrer(self):
        from .models import VersementFournisseur
        response = self._payer(800000)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(VersementFournisseur.objects.exists())
        self.assertContains(response, "n'est que de <strong>550 000 GNF</strong>")
        self.assertContains(response, "<strong>-250 000 GNF</strong>")
        self.assertContains(response, "Enregistrer quand même")

    def test_confirmation_enregistre_quand_meme(self):
        from .models import VersementFournisseur
        response = self._payer(800000, confirmer_malgre_solde='1')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(VersementFournisseur.objects.get().montant, 800000)
        self.assertEqual(self._caisse()['banque'], "-250 000")

class ImportLegacyApharTests(TestCase):
    """Import d'une base de l'ancienne application C# (dump « apphar »).
    Dump fictif reprenant les variantes rencontrées chez un client : casse des
    colonnes différente (`Matricule`, `commentaire`), quantité totale entrée
    négative, même libellé pour deux produits différents."""

    DUMP = """
INSERT INTO `utilisateur` (`CODEU`, `NOMPRENOMU`, `LOGIN`, `PWD`, `Activer`, `type`, `Id_entreprise`, `SALAIRE`) VALUES
(1, 'Vendeur Test', 'vendeur_legacy', 'x', 'Oui', 'Administrateur', 1, 0);
INSERT INTO `societe` (`NUMERO`, `NOM`, `ADRESSE`) VALUES (1, 'Societe A', 'Conakry');
INSERT INTO `client` (`CodeCl`, `Nom`, `Sexe`, `Tel`, `Adresse`, `Email`, `Societe`, `Matricule`, `Pourcentage`, `detteMaximal`) VALUES
(1, 'Client Legacy', 'F', 620000000, 'Kaloum', '', 1, 'M-01', 0, 0);
INSERT INTO `typemed` (`CODET`, `NOMT`) VALUES (1, 'Comprime');
INSERT INTO `produit` (`CODEP`, `CODET`, `LIBP`, `QTEP`, `PRXGP`, `PRXDP`, `DATEENGP`, `DATEPERP`, `OBS`, `Seuil`, `PRXACHAT`, `QteTotalEntrer`) VALUES
('P1', 1, 'PARACETAMOL', 10, 900, 1000, '2025-01-01', '2027-01-01', '', 0, 500, -3),
('P2', 1, 'PATTE', 5, 900, 1000, '2025-01-01', '2027-01-01', '', 0, 500, 5),
('P3', 1, 'PATTE', 4, 900, 1000, '2025-01-01', '2027-01-01', '', 0, 500, 4);
INSERT INTO `vente` (`CODEV`, `CODEPHAR`, `CODEU`, `REMISEV`, `MONTANTV`, `DATEV`, `TypeV`, `CodeCl`, `MontantAchat`, `typePayement`, `NomClient`) VALUES
(1, 1, 1, 0, 3000, '2025-06-01', 'Detail', 1, 1500, 'Pret', 'Client Legacy');
INSERT INTO `consommer` (`CODEP`, `CODEV`, `QTEV`, `DATEV`, `prixVente`, `QteNonPayer`) VALUES
('P3', 1, 3, '2025-06-01', 1000, 0);
INSERT INTO `pret` (`CODEPR`, `CODEU`, `NUMCLI`, `MTNTPR`, `DATEPR`, `DATEECH`, `PAYER`, `NumVente`, `NOMCLI`, `numService`, `commentaire`) VALUES
(1, 1, 1, '3000', '2025-06-01', '2025-07-01', 'Non', 1, 'Client Legacy', 0, 'a payer fin juin');
"""

    def setUp(self):
        import os
        import tempfile
        self.entreprise = Entreprise.objects.create(nom="Boutique Legacy", ville="Conakry")
        fd, self.chemin = tempfile.mkstemp(suffix=".sql")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(self.DUMP)
        self.addCleanup(os.remove, self.chemin)

    def _importer(self, **options):
        from io import StringIO
        from django.core.management import call_command
        sortie = StringIO()
        call_command('import_legacy_apphar', self.chemin, entreprise="Boutique Legacy", stdout=sortie, **options)
        return sortie.getvalue()

    def test_colonnes_avec_une_autre_casse(self):
        from .models import PretClient
        self._importer()
        self.assertEqual(Client.all_objects.get(entreprise=self.entreprise).matricule, "M-01")
        self.assertEqual(PretClient.all_objects.get(entreprise=self.entreprise).commentaire, "a payer fin juin")

    def test_quantite_totale_negative_ramenee_a_zero(self):
        sortie = self._importer()
        produit = Produit.all_objects.get(entreprise=self.entreprise, libelle="PARACETAMOL")
        self.assertEqual(produit.quantiteTotal, 0)
        self.assertEqual(produit.quantite, 10)
        self.assertIn("quantité totale entrée négative", sortie)

    def test_meme_libelle_deux_produits_differents_gardes_separes(self):
        sortie = self._importer()
        patte = Produit.all_objects.get(entreprise=self.entreprise, libelle="PATTE")
        patte2 = Produit.all_objects.get(entreprise=self.entreprise, libelle="PATTE (2)")
        self.assertEqual((patte.codebare, patte.quantite), ("P2", 5))
        self.assertEqual((patte2.codebare, patte2.quantite), ("P3", 4))
        # La vente du produit P3 est bien rattachée au second produit
        self.assertEqual(CommandeProduit.all_objects.get(entreprise=self.entreprise).produit, patte2)
        self.assertIn("PATTE (2)", sortie)

    def test_ancienne_version_sans_dette_maximale_ni_pourcentage(self):
        # Anciennes versions de l'application C# : table client sans ces colonnes
        ancien = self.DUMP.replace(
            "INSERT INTO `client` (`CodeCl`, `Nom`, `Sexe`, `Tel`, `Adresse`, `Email`, `Societe`, `Matricule`, `Pourcentage`, `detteMaximal`) VALUES\n"
            "(1, 'Client Legacy', 'F', 620000000, 'Kaloum', '', 1, 'M-01', 0, 0);",
            "INSERT INTO `client` (`CodeCl`, `Nom`, `Sexe`, `Tel`, `Adresse`) VALUES\n(1, 'Client Legacy', 'F', 620000000, 'Kaloum');")
        self.assertNotEqual(ancien, self.DUMP)
        with open(self.chemin, "w", encoding="utf-8") as f:
            f.write(ancien)
        self._importer()
        client = Client.all_objects.get(nom="Client Legacy")
        self.assertEqual((client.detteMaximale, client.pourcentage, client.matricule), (0, 0, None))

    def test_libelles_differant_par_accent_ou_majuscule(self):
        # MySQL tient « PÄTE » et « pate » pour le même libellé (unicité) : 1062 Duplicate entry
        produits = ("INSERT INTO `produit` (`CODEP`, `CODET`, `LIBP`, `QTEP`, `PRXGP`, `PRXDP`, `DATEENGP`, `DATEPERP`, "
                    "`OBS`, `Seuil`, `PRXACHAT`, `QteTotalEntrer`) VALUES\n"
                    "('P7', 1, 'PATE TRIPLE ACTION', 1, 900, 1000, '2025-01-01', '2027-01-01', '', 0, 500, 1),\n"
                    "('P8', 1, 'PÄTE TRIPLE ACTION', 2, 900, 1000, '2025-01-01', '2027-01-01', '', 0, 500, 2),\n"
                    "('P7', 1, 'Pâte triple action ', 3, 900, 1000, '2025-01-01', '2027-01-01', '', 0, 500, 3);\n")
        with open(self.chemin, "w", encoding="utf-8") as f:
            f.write(self.DUMP + produits)
        sortie = self._importer()
        libelles = sorted(Produit.all_objects.filter(libelle__icontains="TRIPLE").values_list("libelle", "codebare"))
        self.assertEqual(libelles, [("PATE TRIPLE ACTION", "P7"), ("PÄTE TRIPLE ACTION (2)", "P8")])
        self.assertIn("PÄTE TRIPLE ACTION (2)", sortie)

    def test_ventes_et_lignes_negatives_ecartees(self):
        # MySQL refusait tout l'import : « 1264 Out of range value for column 'montant' »
        supplement = (
            "INSERT INTO `vente` (`CODEV`, `CODEPHAR`, `CODEU`, `REMISEV`, `MONTANTV`, `DATEV`, `TypeV`, `CodeCl`, "
            "`MontantAchat`, `typePayement`, `NomClient`) VALUES\n"
            "(2, 1, 1, 0, -500, '2025-06-02', 'Detail', 1, -250, 'Espece', 'Client Legacy');\n"
            "INSERT INTO `consommer` (`CODEP`, `CODEV`, `QTEV`, `DATEV`, `prixVente`, `QteNonPayer`) VALUES\n"
            "('P1', 2, 1, '2025-06-02', 500, 0),\n"
            "('P1', 1, -1, '2025-06-01', 1000, 0);\n")
        with open(self.chemin, "w", encoding="utf-8") as f:
            f.write(self.DUMP + supplement)
        sortie = self._importer()
        self.assertEqual(Commande.all_objects.filter(client_uid__startswith="apphar:").count(), 1)
        self.assertEqual(CommandeProduit.all_objects.count(), 1)
        self.assertIn("1 vente(s) à montant négatif", sortie)
        self.assertIn("#2 (-500 GNF", sortie)
        self.assertIn("1 ligne(s) de vente à quantité ou prix négatif", sortie)

    def test_dry_run_necrit_rien(self):
        self._importer(dry_run=True)
        self.assertFalse(Produit.all_objects.filter(entreprise=self.entreprise).exists())


class ImportAncienneApplicationPageTests(TestCase):
    """Paramétrage > Importer depuis l'ancienne application (C#) : essai à
    blanc puis import réel, depuis l'application (super-administrateur)."""

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, ignore_errors=True)
        reglage = override_settings(IMPORT_TEMP_DIR=dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.dossier = dossier
        User = get_user_model()
        self.cible = Entreprise.objects.create(nom="Boutique Legacy", ville="Conakry")
        self.courante = Entreprise.objects.create(nom="Boutique Courante", ville="Kindia")
        Produit.objects.create(entreprise=self.courante, libelle="PARACETAMOL", quantite=1, prixAchat=1, prixEnGros=1, prixDetail=1)
        User.objects.create_superuser(username="root_legacy", password="secret123")
        self.client.login(username="root_legacy", password="secret123")
        # Le super-administrateur navigue une AUTRE entreprise que la cible
        self.client.post(reverse('choisir_entreprise'), data={'entreprise_id': self.courante.id})
        self.url = reverse('importAncienneApplication')

    def _fichier(self, encodage="utf-8"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile("apphar.sql", ImportLegacyApharTests.DUMP.encode(encodage), content_type="application/sql")

    def _essai(self, **extra):
        return self.client.post(self.url, {'etape': '1', 'fichier': self._fichier(), 'entreprise_id': self.cible.id, **extra})

    def test_page_reservee_au_super_administrateur(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        User = get_user_model()
        User.objects.create_user(username="simple_legacy", password="x", entreprise=self.courante)
        self.client.login(username="simple_legacy", password="x")
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_essai_a_blanc_puis_import_reel(self):
        import os
        essai = self._essai()
        self.assertEqual(essai.status_code, 200)
        self.assertContains(essai, "DRY RUN")
        self.assertContains(essai, "Lancer l'import réel")
        self.assertFalse(Produit.all_objects.filter(entreprise=self.cible).exists())

        fin = self.client.post(self.url, {
            'etape': '2', 'token': essai.context['token'], 'nom_fichier': 'apphar.sql', 'entreprise_id': self.cible.id,
        })
        self.assertContains(fin, "Import terminé")
        self.assertContains(fin, "vendeur_legacy : ")  # mot de passe temporaire affiché
        # Le produit PARACETAMOL de l'entreprise courante n'a pas été réutilisé : créé dans la cible
        self.assertTrue(Produit.all_objects.filter(entreprise=self.cible, libelle="PARACETAMOL").exists())
        self.assertEqual(Produit.all_objects.filter(entreprise=self.courante).count(), 1)
        self.assertEqual(CommandeProduit.all_objects.filter(entreprise=self.cible).count(), 1)
        self.assertEqual(os.listdir(self.dossier), [])

    def test_identifiant_deja_utilise_puis_partage(self):
        User = get_user_model()
        User.objects.create_user(username="vendeur_legacy", password="x", entreprise=self.courante)
        essai = self._essai()
        self.assertContains(essai, "existe deja")
        self.assertNotContains(essai, "Lancer l'import réel")
        nouvel_essai = self.client.post(self.url, {
            'etape': '1', 'token': essai.context['token'], 'nom_fichier': 'apphar.sql',
            'entreprise_id': self.cible.id, 'partages': 'vendeur_legacy',
        })
        self.assertContains(nouvel_essai, "DRY RUN")
        self.assertContains(nouvel_essai, "acces supplementaire")

    def test_fichier_latin1_accepte(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        contenu = ImportLegacyApharTests.DUMP.replace("Kaloum", "Kaloum Entrée").encode("latin-1")
        essai = self.client.post(self.url, {
            'etape': '1', 'fichier': SimpleUploadedFile("apphar.sql", contenu), 'entreprise_id': self.cible.id,
        })
        self.assertContains(essai, "DRY RUN")

    def test_entreprise_avec_des_ventes_bloquee(self):
        from .models import Commande
        Commande.all_objects.create(entreprise=self.cible, user=get_user_model().objects.get(username="root_legacy"), montant=1, montantAchat=1)
        essai = self._essai()
        self.assertContains(essai, "a déjà des ventes")
        self.assertNotContains(essai, "Lancer l'import réel")


class ExportImportTableTests(TestCase):
    """Paramétrage > Exporter / importer une table : copie d'une table d'une
    entreprise vers une autre (super-administrateur)."""

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        from django.utils import timezone as tz
        from .models import Commande
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, ignore_errors=True)
        reglage = override_settings(IMPORT_TEMP_DIR=dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        User = get_user_model()
        self.source = Entreprise.objects.create(nom="Source Table", ville="Conakry")
        self.cible = Entreprise.objects.create(nom="Cible Table", ville="Kindia")
        self.root = User.objects.create_superuser(username="root_table", password="secret123")
        self.vendeur_source = User.objects.create_user(username="vendeur_source", password="x", entreprise=self.source)
        self.vendeur_cible = User.objects.create_user(username="vendeur_cible", password="x", entreprise=self.cible)
        s = self.source
        cat = Categorie.objects.create(entreprise=s, nom="Antibiotiques")
        self.produit = Produit.objects.create(entreprise=s, libelle="Amoxicilline", categorie=cat, quantite=12, prixAchat=1500, prixEnGros=1800, prixDetail=2000)
        client = Client.objects.create(entreprise=s, nom="Clinique Kaloum", pourcentage=0, detteMaximale=0)
        self.vente = Commande.objects.create(entreprise=s, user=self.vendeur_source, client=client, montant=4000, montantAchat=3000,
                                             date=tz.make_aware(tz.datetime(2026, 12, 1, 9, 30)))
        CommandeProduit.objects.create(entreprise=s, commande=self.vente, produit=self.produit, quantite=2, prix=2000)
        self.client.login(username="root_table", password="secret123")
        self.url = reverse('exportImportTable')

    def _choisir(self, entreprise):
        self.client.post(reverse('choisir_entreprise'), data={'entreprise_id': entreprise.id})

    def _exporter(self, table):
        from django.core.files.uploadedfile import SimpleUploadedFile
        response = self.client.post(self.url, {'action': 'exporter', 'table': table})
        self.assertEqual(response.status_code, 200)
        return SimpleUploadedFile(f"{table}.xlsx", response.content)

    def _importer(self, fichier, remplacement=None):
        essai = self.client.post(self.url, {'action': 'essai', 'fichier': fichier, 'utilisateur_remplacement': remplacement or ''})
        self.assertEqual(essai.status_code, 200)
        rapport = essai.context['rapport']
        if rapport['erreurs']:
            return essai
        return self.client.post(self.url, {'action': 'confirmer', 'token': essai.context['token'], 'utilisateur_remplacement': remplacement or ''})

    def _copier(self, tables, remplacement=None):
        """Exporte depuis la source puis importe dans la cible, table par table."""
        resultats = {}
        for table in tables:
            self._choisir(self.source)
            fichier = self._exporter(table)
            self._choisir(self.cible)
            resultats[table] = self._importer(fichier, remplacement)
        return resultats

    def test_reserve_au_super_administrateur(self):
        self._choisir(self.source)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.client.login(username="vendeur_source", password="x")
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_copie_complete_avec_liens(self):
        from .models import Commande
        resultats = self._copier(['categorie', 'produit', 'client', 'commande', 'commandeproduit'], remplacement=self.vendeur_cible.pk)
        for table, response in resultats.items():
            self.assertContains(response, "Import terminé", msg_prefix=table)
        produit = Produit.all_objects.get(entreprise=self.cible, libelle="Amoxicilline")
        self.assertEqual((produit.categorie.entreprise, produit.categorie.nom, produit.quantite), (self.cible, "Antibiotiques", 12))
        vente = Commande.all_objects.get(entreprise=self.cible)
        self.assertEqual((vente.montant, vente.client.nom, vente.client.entreprise), (4000, "Clinique Kaloum", self.cible))
        self.assertEqual(vente.user, self.vendeur_cible)  # vendeur source sans accès -> remplaçant
        self.assertEqual(vente.date, self.vente.date)
        ligne = CommandeProduit.all_objects.get(entreprise=self.cible)
        self.assertEqual((ligne.commande, ligne.produit, ligne.quantite), (vente, produit, 2))
        self.assertContains(resultats['commande'], "vendeur_source")

    def test_nouvel_import_met_a_jour_sans_dupliquer(self):
        from .models import Commande
        self._copier(['categorie', 'produit', 'client', 'commande'], remplacement=self.vendeur_cible.pk)
        Commande.all_objects.filter(pk=self.vente.pk).update(montant=9999)
        Produit.all_objects.filter(pk=self.produit.pk).update(prixDetail=2500)
        resultats = self._copier(['produit', 'commande'], remplacement=self.vendeur_cible.pk)
        self.assertEqual(resultats['commande'].context['rapport']['mis_a_jour'], 1)
        self.assertEqual(Commande.all_objects.filter(entreprise=self.cible).count(), 1)
        self.assertEqual(Commande.all_objects.get(entreprise=self.cible).montant, 9999)
        self.assertEqual(Produit.all_objects.get(entreprise=self.cible).prixDetail, 2500)

    def test_table_liee_manquante_bloque_tout(self):
        resultats = self._copier(['produit'])  # catégorie pas encore importée
        reponse = resultats['produit']
        self.assertContains(reponse, "introuvable")
        self.assertNotContains(reponse, "Lancer l'import réel")
        self.assertFalse(Produit.all_objects.filter(entreprise=self.cible).exists())

    def test_essai_a_blanc_necrit_rien(self):
        self._choisir(self.source)
        fichier = self._exporter('categorie')
        self._choisir(self.cible)
        essai = self.client.post(self.url, {'action': 'essai', 'fichier': fichier})
        self.assertEqual(essai.context['rapport']['crees'], 1)
        self.assertFalse(Categorie.all_objects.filter(entreprise=self.cible).exists())

    def test_reimport_dans_la_meme_entreprise_met_a_jour(self):
        self._choisir(self.source)
        fichier = self._exporter('produit')
        Produit.all_objects.filter(pk=self.produit.pk).update(prixDetail=1)
        self._importer(fichier)
        self.produit.refresh_from_db()
        self.assertEqual(self.produit.prixDetail, 2000)
        self.assertEqual(Produit.all_objects.filter(entreprise=self.source).count(), 1)

    def test_fichier_invalide(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self._choisir(self.cible)
        response = self.client.post(self.url, {'action': 'essai', 'fichier': SimpleUploadedFile("x.xlsx", b"pas un excel")}, follow=True)
        self.assertContains(response, "Fichier illisible")

    def test_toutes_les_tables_sexportent_et_se_reimportent(self):
        from .export_table import TABLES
        self._choisir(self.source)
        for cle, libelle, modele in TABLES:
            with self.subTest(table=cle):
                fichier = self._exporter(cle)
                essai = self.client.post(self.url, {'action': 'essai', 'fichier': fichier,
                                                    'utilisateur_remplacement': self.vendeur_source.pk})
                self.assertEqual(essai.status_code, 200)
                self.assertEqual(essai.context['rapport']['erreurs'], [])

    def test_base_pas_a_jour_message_unique(self):
        from unittest import mock
        self._choisir(self.source)
        fichier = self._exporter('categorie')
        with mock.patch("django.db.backends.base.introspection.BaseDatabaseIntrospection.table_names", return_value=[]):
            response = self.client.post(self.url, {'action': 'essai', 'fichier': fichier}, follow=True)
        self.assertContains(response, "python manage.py migrate")
        self.assertNotContains(response, "Ligne ")


class ProgressionImportsTests(TestCase):
    """Fenêtre de progression : chaque import/export publie son avancement,
    lisible par /commerce/progression/<jeton>/ pendant et après le traitement."""

    JETON = "0123456789abcdef0123456789abcdef"

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, ignore_errors=True)
        reglage = override_settings(IMPORT_TEMP_DIR=dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Progression", ville="Conakry")
        self.cible = Entreprise.objects.create(nom="Boutique Legacy", ville="Conakry")
        Categorie.objects.create(entreprise=self.entreprise, nom="Divers")
        User.objects.create_superuser(username="root_prog", password="secret123")
        self.client.login(username="root_prog", password="secret123")
        self.client.post(reverse('choisir_entreprise'), data={'entreprise_id': self.entreprise.id})

    def _etat(self):
        return self.client.get(reverse('progressionTache', args=[self.JETON])).json()

    def test_module_publie_les_etapes(self):
        from .progression import Progression, lire
        suivi = Progression(self.JETON)
        list(suivi.suivre(range(5), "Produits"))
        etat = lire(self.JETON)
        self.assertEqual((etat['etape'], etat['fait'], etat['total'], etat['etat']), ("Produits", 5, 5, "en_cours"))
        suivi.terminer()
        self.assertEqual(lire(self.JETON)['etat'], "termine")

    def test_jeton_invalide_ignore(self):
        from .progression import Progression, chemin
        self.assertIsNone(chemin("../../etc/passwd"))
        Progression("../../x").etape("rien")  # ne fait rien, ne lève pas
        self.assertEqual(self.client.get(reverse('progressionTache', args=["inconnu"])).json(), {'etat': 'inconnu'})

    def test_export_de_table_publie_sa_progression(self):
        self.client.post(reverse('exportImportTable'), {'action': 'exporter', 'table': 'categorie', 'progression': self.JETON})
        self.assertEqual(self._etat()['etat'], "termine")

    def test_import_ancienne_application_publie_sa_progression(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        fichier = SimpleUploadedFile("apphar.sql", ImportLegacyApharTests.DUMP.encode())
        self.client.post(reverse('importAncienneApplication'), {
            'etape': '1', 'fichier': fichier, 'entreprise_id': self.cible.id, 'progression': self.JETON,
        })
        self.assertEqual(self._etat()['etat'], "termine")

    def test_fenetre_presente_et_formulaires_marques(self):
        page = self.client.get(reverse('exportImportTable'))
        self.assertContains(page, 'id="wcsProgression"')
        self.assertContains(page, "data-progression data-telechargement")
        self.assertContains(self.client.get(reverse('sauvegarde')), "data-progression")


class ImportApharSecuriteDoublonTests(ImportAncienneApplicationPageTests):
    """Un import long ne doit jamais pouvoir être enregistré deux fois
    (import relancé alors que le premier tournait encore sur le serveur)."""

    def _essai_et_jeton(self):
        essai = self._essai()
        return essai.context['token']

    def _import_reel(self, jeton):
        return self.client.post(self.url, {'etape': '2', 'token': jeton, 'nom_fichier': 'apphar.sql',
                                           'entreprise_id': self.cible.id}, follow=True)

    def test_ventes_et_receptions_reperees_par_leur_numero_dorigine(self):
        from .models import Commande
        self._import_reel(self._essai_et_jeton())
        self.assertEqual(list(Commande.all_objects.filter(entreprise=self.cible).values_list('client_uid', flat=True)), ["apphar:1"])

    def test_import_deja_en_cours_refuse(self):
        import os
        jeton = self._essai_et_jeton()
        open(os.path.join(self.dossier, f"wcs_verrou_import_{self.cible.pk}"), "w").close()
        reponse = self._import_reel(jeton)
        self.assertContains(reponse, "est déjà en cours")
        self.assertFalse(Produit.all_objects.filter(entreprise=self.cible).exists())

    def test_relance_apres_un_import_reussi(self):
        from .models import Commande
        jeton = self._essai_et_jeton()
        self._import_reel(jeton)
        reponse = self._import_reel(jeton)  # même formulaire renvoyé
        self.assertContains(reponse, "a peut-être déjà été effectué")
        self.assertEqual(Commande.all_objects.filter(entreprise=self.cible).count(), 1)

    def test_second_import_du_meme_fichier_refuse(self):
        from .models import Commande
        self._import_reel(self._essai_et_jeton())
        reponse = self._import_reel(self._essai_et_jeton())
        self.assertContains(reponse, "a deja des ventes")
        self.assertEqual(Commande.all_objects.filter(entreprise=self.cible).count(), 1)


class SyncVenteRefusJournaliseTests(QuantiteMaxVenteTests):
    def test_raison_du_refus_dans_le_journal(self):
        with self.assertLogs('CommercialSoft.ventes', level='WARNING') as journal:
            self._sync([{"produit_id": self.riz.id, "quantite": 11, "prix": 1}], "qmax-log")
        self.assertIn("Riz (max 10, demandé 11)", "\n".join(journal.output))


class DiagnosticImportApharTests(ImportLegacyApharTests):
    def _diagnostic(self):
        from io import StringIO
        from django.core.management import call_command
        sortie = StringIO()
        call_command('diagnostic_import_apphar', self.chemin, entreprise="Boutique Legacy", stdout=sortie)
        return sortie.getvalue()

    def test_import_unique(self):
        self._importer()
        self.assertIn("Pas d'import en double", self._diagnostic())

    def test_import_en_double_detecte(self):
        from .models import Commande, CommandeProduit
        self._importer()
        # Simule l'ancienne situation : un second passage (avant les repères d'origine)
        for commande in list(Commande.all_objects.filter(entreprise=self.entreprise)):
            lignes = list(CommandeProduit.all_objects.filter(commande=commande))
            commande.pk = None
            commande.client_uid = None
            commande.save()
            for ligne in lignes:
                ligne.pk = None
                ligne.commande = commande
                ligne.save()
        sortie = self._diagnostic()
        self.assertIn("import en double probable", sortie)
        self.assertIn("deux fois", sortie)


class PdfInventaireGrosVolumeTests(TestCase):
    """Impression de l'inventaire : la liste est découpée en petits tableaux
    (un seul tableau de milliers de lignes faisait échouer l'impression)."""

    def setUp(self):
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Inventaire", ville="Conakry")
        user = User.objects.create_user(username="admin_inv", password="secret123", entreprise=self.entreprise)
        user.user_permissions.add(*Permission.objects.filter(codename="view_produit"))
        Produit.objects.bulk_create([
            Produit(entreprise=self.entreprise, libelle=f"Produit {i:04d}", quantite=i, prixAchat=1, prixEnGros=1, prixDetail=1)
            for i in range(120)
        ])
        self.client.login(username="admin_inv", password="secret123")

    def test_pdf_genere_en_plusieurs_tableaux(self):
        import time
        from .views import LIGNES_PAR_BLOC_PDF
        debut = time.time()
        response = self.client.post(reverse('etatInventaire'), {'idCategorie': '0', 'produitId': '0'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertEqual(len(response.context['blocs']), -(-120 // LIGNES_PAR_BLOC_PDF))
        self.assertLess(time.time() - debut, 30)


class SyncVenteProduitIntrouvableTests(QuantiteMaxVenteTests):
    """Vente synchronisée avec un produit inconnu dans l'entreprise : refus
    clair (raison dans le journal), plus d'erreur ; vente d'une autre
    entreprise mise en attente."""

    def _envoyer(self, **extra):
        donnees = {"id_local": "inconnu-1", "user": self.user.id, "typePayement": "Espece", "typeVente": "detail",
                   "montant": 1, "remise": 0, "date": "2026-12-05",
                   "lignes": [{"produit_id": 999999, "nom": "Produit supprimé", "quantite": 1, "prix": 1}]}
        donnees.update(extra)
        return self.client.post(reverse("sync_ventes"), data=json.dumps(donnees), content_type="application/json")

    def test_produit_introuvable_refus_clair(self):
        with self.assertLogs('CommercialSoft.ventes', level='WARNING') as journal:
            response = self._envoyer()
        self.assertEqual(response.status_code, 400)
        self.assertIn("Produit supprimé (n° 999999)", response.json()["message"])
        self.assertNotIn("traceback", response.json())
        self.assertNotIn("Traceback", "\n".join(journal.output))
        self.assertFalse(self.Commande.objects.filter(client_uid="inconnu-1").exists())

    def test_vente_dune_autre_entreprise_mise_en_attente(self):
        response = self._envoyer(entreprise=self.entreprise.pk + 1000)
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["attente"])

    def test_vente_de_la_bonne_entreprise_acceptee(self):
        response = self._envoyer(entreprise=self.entreprise.pk,
                                 lignes=[{"produit_id": self.huile.id, "nom": "Huile", "quantite": 1, "prix": 1}])
        self.assertTrue(response.json()["success"], response.content)

    def test_client_du_pret_introuvable(self):
        response = self._envoyer(typePayement="Pret", client=999999,
                                 lignes=[{"produit_id": self.huile.id, "nom": "Huile", "quantite": 1, "prix": 1}])
        self.assertEqual(response.status_code, 400)
        self.assertIn("Client du prêt introuvable", response.json()["message"])


class InventaireComptageTests(TestCase):
    """Inventaire saisi comme une réception, depuis plusieurs postes/comptes :
    stock théorique figé à la création, réel = somme des comptages (0 si non
    compté), écart en montant au prix choisi, clôture = stock remplacé."""

    def setUp(self):
        from .models import Inventaire  # noqa: F401
        User = get_user_model()
        self.entreprise = Entreprise.objects.create(nom="Boutique Inventaire", ville="Conakry")
        self.autre = Entreprise.objects.create(nom="Autre Inventaire", ville="Kindia")
        self.admin = User.objects.create_user(username="admin_inv", password="secret123", entreprise=self.entreprise)
        self.admin.groups.add(Group.objects.get_or_create(name="Administrateur")[0])
        self.vendeur = User.objects.create_user(username="vendeur_inv", password="secret123", entreprise=self.entreprise)
        self.vendeur.groups.add(Group.objects.get_or_create(name="Utilisateur")[0])
        cat = Categorie.objects.create(entreprise=self.entreprise, nom="Divers")
        def produit(libelle, qte, pa, pd):
            return Produit.objects.create(entreprise=self.entreprise, categorie=cat, libelle=libelle, quantite=qte,
                                          prixAchat=pa, prixEnGros=pa, prixDetail=pd)
        self.riz = produit("Riz", 10, 1000, 1500)
        self.huile = produit("Huile", 5, 2000, 2500)
        self.sucre = produit("Sucre", 4, 500, 700)
        Produit.objects.create(entreprise=self.autre, libelle="Riz", quantite=99, prixAchat=1, prixEnGros=1, prixDetail=1)

    def _creer(self):
        from .models import Inventaire
        self.client.login(username="admin_inv", password="secret123")
        self.client.post(reverse("inventairesListe"), {"libelle": "Fin d'année", "date": "2026-12-05"})
        return Inventaire.all_objects.get(entreprise=self.entreprise)

    def _feuille(self, inventaire, lignes, id_local):
        return self.client.post(reverse("api_sync_inventaire"), content_type="application/json", data=json.dumps({
            "id_local": id_local, "inventaire": inventaire.id, "date": "2026-12-05",
            "lignes": [{"produit_id": p.id, "quantite": q} for p, q in lignes],
        }))

    def test_creation_fige_le_stock_theorique_de_l_entreprise(self):
        from .models import InventaireStock
        inv = self._creer()
        stocks = InventaireStock.all_objects.filter(inventaire=inv)
        self.assertEqual(stocks.count(), 3)
        self.assertEqual(stocks.get(produit=self.riz).quantite_theorique, 10)
        # Une vente après la création ne change pas le théorique
        Produit.all_objects.filter(pk=self.riz.pk).update(quantite=8)
        self.assertEqual(stocks.get(produit=self.riz).quantite_theorique, 10)

    def test_un_seul_inventaire_ouvert(self):
        from .models import Inventaire
        self._creer()
        self.client.post(reverse("inventairesListe"), {"libelle": "Deuxième"})
        self.assertEqual(Inventaire.all_objects.filter(entreprise=self.entreprise).count(), 1)

    def test_plusieurs_postes_rapport_et_cloture(self):
        from .models import Inventaire
        inv = self._creer()
        # Poste 1 (administrateur) et poste 2 (simple utilisateur) comptent le riz chacun dans un rayon
        self.assertEqual(self._feuille(inv, [(self.riz, 6), (self.huile, 5)], "poste1-a").status_code, 200)
        self.client.login(username="vendeur_inv", password="secret123")
        self.assertEqual(self._feuille(inv, [(self.riz, 3)], "poste2-a").status_code, 200)
        # Rejeu du même envoi : pas compté deux fois
        self.assertEqual(self._feuille(inv, [(self.riz, 3)], "poste2-a").status_code, 200)

        self.client.login(username="admin_inv", password="secret123")
        rapport = self.client.get(reverse("inventaireRapport", args=[inv.id]))
        totaux = rapport.context["totaux"]
        # Théorique (prix d'achat) : 10*1000 + 5*2000 + 4*500 = 22 000
        # Réel : riz 9*1000 + huile 5*2000 + sucre non compté 0 = 19 000
        self.assertEqual(totaux["theorique"], 22000)
        self.assertEqual(totaux["reel"], 19000)
        self.assertEqual(totaux["ecart"], -3000)
        self.assertEqual(totaux["nb_non_comptes"], 1)
        detail = self.client.get(reverse("inventaireRapport", args=[inv.id]), {"prix": "detail"}).context["totaux"]
        self.assertEqual(detail["theorique"], 10 * 1500 + 5 * 2500 + 4 * 700)

        self.client.post(reverse("inventaireCloturer", args=[inv.id]), {"non_comptes": "zero"})
        for p, attendu in ((self.riz, 9), (self.huile, 5), (self.sucre, 0)):
            p.refresh_from_db()
            self.assertEqual(p.quantite, attendu, p.libelle)
        inv.refresh_from_db()
        self.assertEqual(inv.statut, Inventaire.CLOTURE)
        # Feuille arrivée après la clôture : refusée définitivement, stock inchangé
        refus = self._feuille(inv, [(self.riz, 50)], "poste3-tard")
        self.assertEqual(refus.status_code, 409)
        self.assertTrue(refus.json()["definitif"])
        self.riz.refresh_from_db()
        self.assertEqual(self.riz.quantite, 9)
        # Le rapport après clôture reste celui de la clôture
        self.assertEqual(self.client.get(reverse("inventaireRapport", args=[inv.id])).context["totaux"]["reel"], 19000)

    def test_produit_d_une_autre_entreprise_ignore(self):
        from .models import InventaireLigne
        inv = self._creer()
        etranger = Produit.all_objects.get(entreprise=self.autre)
        self._feuille(inv, [(self.riz, 2), (etranger, 7)], "poste1-b")
        self.assertEqual(list(InventaireLigne.all_objects.values_list("produit_id", flat=True)), [self.riz.id])

    def test_simple_utilisateur_ne_voit_pas_le_rapport(self):
        inv = self._creer()
        self.client.login(username="vendeur_inv", password="secret123")
        self.assertEqual(self.client.get(reverse("inventaireSaisie")).status_code, 200)
        self.assertNotEqual(self.client.get(reverse("inventaireRapport", args=[inv.id])).status_code, 200)
        self.assertNotEqual(self.client.post(reverse("inventaireCloturer", args=[inv.id]), {"non_comptes": "zero"}).status_code, 200)
        self.riz.refresh_from_db()
        self.assertEqual(self.riz.quantite, 10)

    def test_peremption_facultative_reportee_a_la_cloture(self):
        import datetime
        inv = self._creer()
        self.huile.perissable = False
        self.huile.save()
        r = self.client.post(reverse("api_sync_inventaire"), content_type="application/json", data=json.dumps({
            "id_local": "per-1", "inventaire": inv.id, "lignes": [
                {"produit_id": self.riz.id, "quantite": 4, "peremption": "09/28"},
                {"produit_id": self.riz.id, "quantite": 2, "peremption": "03/27"},   # la plus proche est gardée
                {"produit_id": self.sucre.id, "quantite": 4},                        # pas de date : inchangée
                {"produit_id": self.huile.id, "quantite": 5, "peremption": "01/30"},  # ne périme pas : ignorée
            ]}))
        self.assertEqual(r.status_code, 200, r.content)
        self.sucre.refresh_from_db()
        self.huile.refresh_from_db()
        avant_sucre, avant_huile = self.sucre.datePeremption, self.huile.datePeremption
        self.client.post(reverse("inventaireCloturer", args=[inv.id]), {"non_comptes": "zero"})
        for p in (self.riz, self.sucre, self.huile):
            p.refresh_from_db()
        self.assertEqual(self.riz.quantite, 6)
        self.assertEqual(self.riz.datePeremption, datetime.date(2027, 3, 1))
        self.assertEqual(self.sucre.datePeremption, avant_sucre)
        self.assertEqual(self.huile.datePeremption, avant_huile)

    def test_impression_feuille_de_comptage(self):
        inv = self._creer()
        r = self.client.get(reverse("inventaireFeuillePdf", args=[inv.id]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")

    def test_api_repond_en_json_si_session_expiree(self):
        inv = self._creer()
        self.client.logout()
        r = self._feuille(inv, [(self.riz, 1)], "sans-session")
        self.assertEqual(r.status_code, 401)
        self.assertIn("reconnectez", r.json()["error"])

    def test_page_de_saisie_synchronise_sans_offline_core(self):
        self._creer()
        html = self.client.get(reverse("inventaireSaisie")).content.decode()
        self.assertIn("synchroInventaire", html)
        self.assertIn(reverse("api_sync_inventaire"), html)
        self.assertNotIn('src="/static/js/offline-core.js', html)

    def _cloturer_avec(self, **donnees):
        inv = self._creer()
        self._feuille(inv, [(self.riz, 7)], "nc-" + str(donnees))
        reponse = self.client.post(reverse("inventaireCloturer", args=[inv.id]), donnees)
        for p in (self.riz, self.huile, self.sucre):
            p.refresh_from_db()
        inv.refresh_from_db()
        return inv, reponse

    def test_cloture_sans_choix_pour_les_non_comptes_refusee(self):
        from .models import Inventaire
        inv, _ = self._cloturer_avec()
        self.assertEqual(inv.statut, Inventaire.OUVERT)
        self.assertEqual((self.riz.quantite, self.huile.quantite), (10, 5))

    def test_cloture_non_comptes_au_stock_theorique(self):
        inv, _ = self._cloturer_avec(non_comptes="theorique")
        self.assertEqual((self.riz.quantite, self.huile.quantite, self.sucre.quantite), (7, 5, 4))
        totaux = self.client.get(reverse("inventaireRapport", args=[inv.id])).context["totaux"]
        self.assertEqual(totaux["ecart"], (7 - 10) * 1000)  # seul le riz a un écart

    def test_cloture_non_comptes_a_une_valeur(self):
        inv, _ = self._cloturer_avec(non_comptes="valeur", valeur_non_comptes="2")
        self.assertEqual((self.riz.quantite, self.huile.quantite, self.sucre.quantite), (7, 2, 2))
        self.assertEqual((inv.non_comptes, inv.valeur_non_comptes), ("valeur", 2))

    def test_cloture_valeur_manquante_refusee(self):
        from .models import Inventaire
        inv, _ = self._cloturer_avec(non_comptes="valeur", valeur_non_comptes="")
        self.assertEqual(inv.statut, Inventaire.OUVERT)


class DetailReceptionPeremptionTests(TestCase):
    """Ajout d'un produit dans le détail d'une réception : la péremption est
    saisie en MM/AA (refusée avant par le DateField, la ligne n'était pas enregistrée)."""

    def setUp(self):
        import datetime
        self.date = datetime.date
        self.entreprise = Entreprise.objects.create(nom="Boutique Détail", ville="Conakry")
        user = get_user_model().objects.create_user(username="gest_detail", password="secret123", entreprise=self.entreprise)
        user.groups.add(Group.objects.get_or_create(name="Gestionnaire")[0])
        user.user_permissions.add(*Permission.objects.filter(codename__in=["view_livraison", "view_livraisonproduit"]))
        self.client.login(username="gest_detail", password="secret123")
        f = Fournisseur.objects.create(entreprise=self.entreprise, nom="F", adresse="x", telephone="620000000")
        self.livraison = Livraison.objects.create(entreprise=self.entreprise, fournisseur=f, montant=0)
        self.produit = Produit.objects.create(entreprise=self.entreprise, libelle="Amox", quantite=1,
                                              prixAchat=1, prixEnGros=1, prixDetail=1)

    def test_ajout_avec_peremption_mm_aa(self):
        self.client.post(reverse("commerce_detailReception", args=[self.livraison.pk]), {
            "produit": self.produit.pk, "quantite": 2, "prix": 4000, "prixEnGros": 0, "prixDetail": 4500, "peremption": "03/27",
        })
        ligne = LivraisonProduit.all_objects.get(livraison=self.livraison)
        self.assertEqual(ligne.peremption, self.date(2027, 3, 1))


class SyncVenteEnvoiSimultaneTests(TestCase):
    """Deux envois simultanés de la même vente (deux onglets) : le second
    bute sur la contrainte unique client_uid ; il doit répondre « déjà
    synchronisée » et non « Bad Request »."""

    def test_doublon_simultane_repond_succes(self):
        from unittest import mock
        from django.db import IntegrityError as _IE
        entreprise = Entreprise.objects.create(nom="Boutique Doublon", ville="Conakry")
        user = get_user_model().objects.create_user(username="vendeur_doublon", password="secret123", entreprise=entreprise)
        self.client.login(username="vendeur_doublon", password="secret123")
        produit = Produit.objects.create(entreprise=entreprise, libelle="Riz", quantite=10, prixAchat=1, prixEnGros=1, prixDetail=2)
        Commande.all_objects.create(entreprise=entreprise, user=user, montant=2, remise=0, typeVente="Detail",
                                    typePayement="Espece", montantAchat=1, client_uid="double-1")
        vente = {"id_local": "double-1", "montant": 2, "remise": 0, "typeVente": "Detail", "typePayement": "Espece",
                 "date": "2026-12-05", "lignes": [{"produit_id": produit.id, "quantite": 1, "prix": 2}]}
        # L'autre envoi n'était pas encore visible au contrôle anti-doublon : la création bute sur la contrainte
        with mock.patch("CommercialSoft.views.Commande.objects.filter") as filtre:
            filtre.return_value.exists.side_effect = [False, True]
            with mock.patch("CommercialSoft.views.Commande.objects.create", side_effect=_IE("Duplicate entry")):
                r = self.client.post(reverse("sync_ventes"), data=json.dumps(vente), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["success"])



class AccesRefuseTests(TestCase):
    """Page non permise : message « Accès refusé » au lieu d'un renvoi vers la
    connexion, d'un « 403 Forbidden » ou d'une erreur serveur."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique Accès", ville="Conakry")
        user = get_user_model().objects.create_user(username="caissier_acces", password="secret123", entreprise=self.entreprise)
        user.groups.add(Group.objects.get_or_create(name="Utilisateur")[0])

    def test_page_reservee_affiche_acces_refuse(self):
        self.client.login(username="caissier_acces", password="secret123")
        r = self.client.get(reverse("inventairesListe"))
        self.assertContains(r, "Accès refusé", status_code=403)
        self.assertContains(r, "caissier_acces", status_code=403)

    def test_page_superadmin_affiche_acces_refuse(self):
        self.client.login(username="caissier_acces", password="secret123")
        self.assertContains(self.client.get(reverse("sauvegarde")), "Accès refusé", status_code=403)

    def test_api_repond_en_json(self):
        self.client.login(username="caissier_acces", password="secret123")
        r = self.client.post(reverse("api_sync_livraisons"), data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.assertIn("droit", r.json()["error"])

    def test_non_connecte_va_toujours_a_la_connexion(self):
        r = self.client.get(reverse("inventairesListe"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/accounts/login/", r["Location"])

    def test_page_introuvable(self):
        self.client.login(username="caissier_acces", password="secret123")
        self.assertContains(self.client.get("/commerce/cette-page-nexiste-pas/"), "Page introuvable", status_code=404)


class ReceptionParProduitTotalTests(TestCase):
    def test_total_montant_et_quantite(self):
        entreprise = Entreprise.objects.create(nom="Boutique Total", ville="Conakry")
        user = get_user_model().objects.create_user(username="gest_total", password="secret123", entreprise=entreprise)
        user.groups.add(Group.objects.get_or_create(name="Gestionnaire")[0])
        self.client.login(username="gest_total", password="secret123")
        f = Fournisseur.objects.create(entreprise=entreprise, nom="F", adresse="x", telephone="620000000")
        p = Produit.objects.create(entreprise=entreprise, libelle="Riz", quantite=1, prixAchat=1, prixEnGros=1, prixDetail=1)
        liv = Livraison.objects.create(entreprise=entreprise, fournisseur=f, montant=0, date="2026-12-09")
        LivraisonProduit.objects.create(entreprise=entreprise, livraison=liv, produit=p, quantite=3, prix=1000, prixDetail=1)
        LivraisonProduit.objects.create(entreprise=entreprise, livraison=liv, produit=p, quantite=2, prix=500, prixDetail=1)
        r = self.client.post(reverse("rechercheReceptionParProduit"), {"dateDebut": "2026-12-01", "dateFin": "2026-12-31"})
        self.assertEqual((r.json()["total_montant"], r.json()["total_quantite"]), (4000, 5))


class ApporteursTests(TestCase):
    """Apporteur choisi à la vente (sync hors ligne) et situation « qui envoie le plus »."""

    def setUp(self):
        from .models import Apporteur
        self.entreprise = Entreprise.objects.create(nom="Pharmacie Apport", ville="Conakry")
        autre = Entreprise.objects.create(nom="Autre Apport", ville="Kindia")
        self.admin = get_user_model().objects.create_user(username="admin_apport", password="secret123", entreprise=self.entreprise)
        self.admin.groups.add(Group.objects.get_or_create(name="Administrateur")[0])
        self.client.login(username="admin_apport", password="secret123")
        self.produit = Produit.objects.create(entreprise=self.entreprise, libelle="Amox", quantite=50,
                                              prixAchat=100, prixEnGros=150, prixDetail=200)
        self.dr_a = Apporteur.objects.create(entreprise=self.entreprise, nom="Dr A")
        self.dr_b = Apporteur.objects.create(entreprise=self.entreprise, nom="Dr B")
        self.etranger = Apporteur.objects.create(entreprise=autre, nom="Dr Ailleurs")

    def _vendre(self, id_local, apporteur, quantite):
        from django.utils import timezone as tz
        r = self.client.post(reverse("sync_ventes"), content_type="application/json", data=json.dumps({
            "id_local": id_local, "montant": 200 * quantite, "remise": 0, "typeVente": "detail",
            "typePayement": "Espece", "date": tz.localdate().isoformat(), "apporteur": apporteur,
            "lignes": [{"produit_id": self.produit.id, "quantite": quantite, "prix": 200}],
        }))
        self.assertEqual(r.status_code, 200, r.content)
        return Commande.all_objects.get(client_uid=id_local)

    def test_vente_avec_apporteur_et_situation(self):
        self.assertEqual(self._vendre("a1", self.dr_a.id, 1).apporteur, self.dr_a)
        self._vendre("b1", self.dr_b.id, 3)
        self._vendre("b2", self.dr_b.id, 2)
        self.assertIsNone(self._vendre("x1", self.etranger.id, 1).apporteur)  # autre entreprise : ignoré
        self.assertIsNone(self._vendre("n1", None, 1).apporteur)
        liste = self.client.get(reverse("apporteurs")).context["apporteurs"]
        self.assertEqual([(a.nom, a.nb_ventes, a.montant) for a in liste[:2]], [("Dr B", 2, 1000), ("Dr A", 1, 200)])
        self.assertNotIn("Dr Ailleurs", [a.nom for a in liste])

    def test_detail_apporteur_donne_le_pdf_de_chaque_vente(self):
        from django.contrib.auth.models import Permission
        self.admin.user_permissions.add(Permission.objects.get(codename="view_commande"))
        vente = self._vendre("b1", self.dr_b.id, 3)
        r = self.client.get(reverse("apporteurDetail", args=[self.dr_b.id]))
        self.assertContains(r, reverse("pdf_facture_proforma_2", args=[vente.id]))
        pdf = self.client.get(reverse("pdf_facture_proforma_2", args=[vente.id]))
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")

    def test_api_produits_donne_les_apporteurs_actifs(self):
        self.dr_b.actif = False
        self.dr_b.save()
        noms = [a["nom"] for a in self.client.get(reverse("api_produits")).json()["apporteurs"]]
        self.assertEqual(noms, ["Dr A"])

    def test_supprimer_apporteur_avec_ventes_le_desactive(self):
        self._vendre("a1", self.dr_a.id, 1)
        self.client.post(reverse("apporteurSupprimer", args=[self.dr_a.id]))
        self.dr_a.refresh_from_db()
        self.assertFalse(self.dr_a.actif)


class ImportReceptionTests(TestCase):
    """Import Excel / CSV dans la réception : quantités du fichier, prix et péremption de la base."""

    def setUp(self):
        import datetime
        self.entreprise = Entreprise.objects.create(nom="Pharma Import", ville="Conakry")
        user = get_user_model().objects.create_user(username="gest_import", password="secret123", entreprise=self.entreprise)
        user.groups.add(Group.objects.get_or_create(name="Gestionnaire")[0])
        self.client.login(username="gest_import", password="secret123")
        self.amox = Produit.objects.create(entreprise=self.entreprise, libelle="Amoxicilline 1g", codebare="3400001",
                                           quantite=5, prixAchat=4000, prixEnGros=4200, prixDetail=4500,
                                           datePeremption=datetime.date(2027, 3, 15))
        self.coton = Produit.objects.create(entreprise=self.entreprise, libelle="Coton", quantite=5, perissable=False,
                                            prixAchat=1000, prixEnGros=1100, prixDetail=1500)

    def _importer(self, nom, contenu):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return self.client.post(reverse("api_import_reception"), {"fichier": SimpleUploadedFile(nom, contenu)}).json()

    def test_csv_avec_code_barres_et_inconnu(self):
        csv_ = "Désignation;Code-barres;Qté\nPeu importe;3400001;12\ncoton;;4\nProduit absent;;7\nCoton;;\n".encode("utf-8")
        out = self._importer("facture.csv", csv_)
        self.assertTrue(out["success"], out)
        amox = next(l for l in out["lignes"] if l["produit_id"] == self.amox.id)
        self.assertEqual((amox["quantite"], amox["prix"], amox["prixDetail"], amox["peremption"]), (12, 4000, 4500, "03/27"))
        coton = next(l for l in out["lignes"] if l["produit_id"] == self.coton.id)
        self.assertEqual((coton["quantite"], coton["peremption"]), (4, ""))
        self.assertEqual(out["inconnus"], [{"nom": "Produit absent", "code": "", "quantite": 7}])
        self.assertEqual(out["ignores"], 1)

    def test_modele_excel_puis_import(self):
        import io
        from openpyxl import load_workbook
        r = self.client.get(reverse("modeleImportReception"))
        classeur = load_workbook(io.BytesIO(r.content))
        feuille = classeur.active
        self.assertEqual([c.value for c in feuille[1]], ["Produit", "Code-barres", "Quantité"])
        feuille["C2"] = 3  # Amoxicilline (1re ligne, ordre alphabétique)
        tampon = io.BytesIO()
        classeur.save(tampon)
        out = self._importer("reception.xlsx", tampon.getvalue())
        self.assertEqual([(l["nom"], l["quantite"]) for l in out["lignes"]], [("Amoxicilline 1g", 3)])

    def test_liste_des_introuvables_en_excel(self):
        import io
        from openpyxl import load_workbook
        lignes = [{"nom": "Produit absent", "code": "", "quantite": 7}, {"nom": "999", "code": "999", "quantite": 2}]
        r = self.client.post(reverse("inconnusImportExcel"), {"lignes": json.dumps(lignes)})
        self.assertEqual(r.status_code, 200)
        feuille = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([[c.value for c in ligne] for ligne in feuille.iter_rows()],
                         [["Produit", "Code-barres", "Quantité"], ["Produit absent", None, 7], [None, "999", 2]])

    def test_fichier_sans_colonnes(self):
        out = self._importer("x.csv", b"a;b\n1;2\n")
        self.assertFalse(out["success"])
        self.assertIn("Quantité", out["error"])


class VisionneusePdfTests(TestCase):
    def test_visionneuse_chargee_sur_les_pages(self):
        entreprise = Entreprise.objects.create(nom="Boutique Pdf", ville="Conakry")
        user = get_user_model().objects.create_user(username="admin_pdf", password="secret123", entreprise=entreprise)
        user.groups.add(Group.objects.get_or_create(name="Administrateur")[0])
        self.client.login(username="admin_pdf", password="secret123")
        self.assertContains(self.client.get(reverse("commerce_dashboard")), "window.afficherPdf")


class ArgentPatronApiTests(TestCase):
    def test_argent_disponible(self):
        from .models import VersementGerant
        entreprise = Entreprise.objects.create(nom="Boutique Patron", ville="Conakry")
        user = get_user_model().objects.create_user(username="admin_patron", password="secret123", entreprise=entreprise)
        user.groups.add(Group.objects.get_or_create(name="Administrateur")[0])
        self.client.login(username="admin_patron", password="secret123")
        VersementGerant.objects.create(entreprise=entreprise, montant=50000, user=user)
        f = Fournisseur.objects.create(entreprise=entreprise, nom="F", adresse="x", telephone="620000000")
        from . import decaissements_auto
        decaissements_auto.pour_livraison(
            Livraison.objects.create(entreprise=entreprise, fournisseur=f, montant=20000, typePayement="Espece"), user)
        decaissements_auto.pour_livraison(
            Livraison.objects.create(entreprise=entreprise, fournisseur=f, montant=99999, typePayement="Pret"), user)
        url = reverse("api_argent_patron")
        self.assertTrue(self.client.get(url, {"montant": 30000}).json()["suffisant"])
        reponse = self.client.get(url, {"montant": 30001}).json()
        self.assertFalse(reponse["suffisant"])
        self.assertNotIn("disponible", reponse)  # l'argent du patron n'est pas communiqué


class SyncLivraisonEnLotsTests(TestCase):
    """api_sync_livraisons enregistre en lots : même résultat que ligne par ligne,
    y compris un produit présent sur plusieurs lignes."""

    def test_plusieurs_lignes_meme_produit_categorie_peremption(self):
        import datetime
        entreprise = Entreprise.objects.create(nom="Boutique Lots", ville="Conakry")
        user = get_user_model().objects.create_user(username="gest_lots", password="secret123", entreprise=entreprise)
        user.user_permissions.add(*Permission.objects.filter(codename__in=["add_livraison", "add_livraisonproduit"]))
        self.client.login(username="gest_lots", password="secret123")
        f = Fournisseur.objects.create(entreprise=entreprise, nom="F", adresse="x", telephone="620000000")
        cat = Categorie.objects.create(entreprise=entreprise, nom="Antibiotiques")
        riz = Produit.objects.create(entreprise=entreprise, libelle="Riz", quantite=10, quantiteTotal=10, prixAchat=1,
                                     prixEnGros=1, prixDetail=1, datePeremption=datetime.date(2027, 3, 15))
        huile = Produit.objects.create(entreprise=entreprise, libelle="Huile", quantite=0, quantiteTotal=0, prixAchat=1,
                                       prixEnGros=1, prixDetail=1)
        r = self.client.post(reverse("api_sync_livraisons"), content_type="application/json", data=json.dumps({
            "id_local": "lots-1", "fournisseur": f.id, "montant": 0, "date": "2026-12-10", "typePayement": "Pret",
            "lignes": [
                {"produit_id": riz.id, "quantite": 5, "prix": 1000, "prixDetail": 1500, "peremption": "03/27"},
                {"produit_id": riz.id, "quantite": 2, "prix": 1100, "prixDetail": 1600, "prixEnGros": 1300},
                {"produit_id": huile.id, "quantite": 4, "prix": 2000, "prixDetail": 2500, "categorie": cat.id, "peremption": "11/28"},
                {"produit_id": 999999, "quantite": 1, "prix": 1},
            ],
        }))
        self.assertEqual(r.status_code, 200, r.content)
        riz.refresh_from_db(); huile.refresh_from_db()
        self.assertEqual((riz.quantite, riz.quantiteTotal, riz.prixAchat, riz.prixDetail, riz.prixEnGros), (17, 17, 1100, 1600, 1300))
        self.assertEqual(riz.datePeremption, datetime.date(2027, 3, 15))  # même mois : jour exact gardé
        self.assertEqual((huile.quantite, huile.categorie_id, huile.datePeremption), (4, cat.id, datetime.date(2028, 11, 1)))
        self.assertEqual(LivraisonProduit.all_objects.filter(livraison__client_uid="lots-1").count(), 3)


class FactureExcelVersReceptionTests(TestCase):
    """Facture d'une entreprise exportée en Excel puis importée dans la réception
    d'une autre entreprise cliente qui utilise aussi l'application."""

    def test_export_puis_import_chez_le_client(self):
        import datetime
        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import load_workbook
        import io
        User = get_user_model()
        grossiste = Entreprise.objects.create(nom="Grossiste", ville="Conakry")
        pharmacie = Entreprise.objects.create(nom="Pharmacie cliente", ville="Kindia")
        vendeur = User.objects.create_user(username="vendeur_gros", password="secret123", entreprise=grossiste)
        vendeur.user_permissions.add(*Permission.objects.filter(codename="view_commande"))
        acheteur = User.objects.create_user(username="gest_pharma", password="secret123", entreprise=pharmacie)
        acheteur.groups.add(Group.objects.get_or_create(name="Gestionnaire")[0])
        # Chez le grossiste
        amox = Produit.objects.create(entreprise=grossiste, libelle="Amoxicilline 1g", codebare="3400001", quantite=99,
                                      prixAchat=3000, prixEnGros=3500, prixDetail=4000, datePeremption=datetime.date(2028, 5, 20))
        smecta = Produit.objects.create(entreprise=grossiste, libelle="Smecta", quantite=99, prixAchat=1, prixEnGros=1, prixDetail=1)
        vente = Commande.all_objects.create(entreprise=grossiste, user=vendeur, montant=0, remise=500, montantAchat=0)
        CommandeProduit.all_objects.create(entreprise=grossiste, commande=vente, produit=amox, quantite=10, prix=3500)
        CommandeProduit.all_objects.create(entreprise=grossiste, commande=vente, produit=smecta, quantite=4, prix=900)
        self.client.login(username="vendeur_gros", password="secret123")
        fichier = self.client.get(reverse("factureExcel", args=[vente.id]))
        self.assertEqual(fichier.status_code, 200)
        lignes = [[c.value for c in r] for r in load_workbook(io.BytesIO(fichier.content)).active.iter_rows()]
        self.assertIn(["Amoxicilline 1g", "3400001", 10, 3500, "05/28", 35000], lignes)
        # Chez la pharmacie cliente : même code-barres, autre nom ; pas de Smecta
        Produit.objects.create(entreprise=pharmacie, libelle="AMOXICILLINE 1 G", codebare="3400001", quantite=0,
                               prixAchat=1, prixEnGros=1, prixDetail=5000, datePeremption=datetime.date(2026, 1, 1))
        self.client.login(username="gest_pharma", password="secret123")
        out = self.client.post(reverse("api_import_reception"),
                               {"fichier": SimpleUploadedFile("facture.xlsx", fichier.content)}).json()
        self.assertTrue(out["success"], out)
        self.assertEqual(len(out["lignes"]), 1)
        l = out["lignes"][0]
        self.assertEqual((l["nom"], l["quantite"], l["prix"], l["peremption"], l["prixDetail"]),
                         ("AMOXICILLINE 1 G", 10, 3500, "05/28", 5000))
        self.assertEqual([i["nom"] for i in out["inconnus"]], ["Smecta"])
        self.assertEqual(out["ignores"], 0)  # lignes de total ignorées sans être signalées

    def test_autre_entreprise_ne_peut_pas_exporter(self):
        grossiste = Entreprise.objects.create(nom="Grossiste 2", ville="Conakry")
        autre = Entreprise.objects.create(nom="Autre 2", ville="Kindia")
        vendeur = get_user_model().objects.create_user(username="v2", password="secret123", entreprise=grossiste)
        curieux = get_user_model().objects.create_user(username="c2", password="secret123", entreprise=autre)
        curieux.user_permissions.add(*Permission.objects.filter(codename="view_commande"))
        vente = Commande.all_objects.create(entreprise=grossiste, user=vendeur, montant=0, montantAchat=0)
        self.client.login(username="c2", password="secret123")
        self.assertEqual(self.client.get(reverse("factureExcel", args=[vente.id])).status_code, 404)


class SyncReceptionDecaissementTests(TestCase):
    """Réception synchronisée : décaissement automatique si payée en espèces, aucun si à dette."""

    def test_especes_et_dette(self):
        from .models import Decaissement
        entreprise = Entreprise.objects.create(nom="Boutique Sync Déc", ville="Conakry")
        user = get_user_model().objects.create_user(username="gest_sd", password="secret123", entreprise=entreprise)
        user.user_permissions.add(*Permission.objects.filter(codename__in=["add_livraison", "add_livraisonproduit"]))
        self.client.login(username="gest_sd", password="secret123")
        f = Fournisseur.objects.create(entreprise=entreprise, nom="Laborex", adresse="x", telephone="620000000")
        p = Produit.objects.create(entreprise=entreprise, libelle="Riz", quantite=0, prixAchat=1, prixEnGros=1, prixDetail=1)
        for uid, paiement in (("sd-esp", "Espece"), ("sd-det", "Pret")):
            r = self.client.post(reverse("api_sync_livraisons"), content_type="application/json", data=json.dumps({
                "id_local": uid, "fournisseur": f.id, "montant": 5000, "date": "2026-12-10", "typePayement": paiement,
                "numeroFacture": "F-12", "lignes": [{"produit_id": p.id, "quantite": 5, "prix": 1000, "prixDetail": 1500}]}))
            self.assertEqual(r.status_code, 200, r.content)
        d = Decaissement.all_objects.get(entreprise=entreprise)
        self.assertEqual((d.montant, d.livraison.client_uid, d.automatique), (5000, "sd-esp", True))
        self.assertIn("Laborex", d.motif)
        self.assertIn("F-12", d.motif)


class AjoutRapideTests(TestCase):
    """Bouton « + » des listes déroulantes : création dans une fenêtre, sans recharger la page."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique Ajout", ville="Conakry")
        self.user = get_user_model().objects.create_user(username="gest_ajout", password="secret123", entreprise=self.entreprise)
        self.user.groups.add(Group.objects.get_or_create(name="Gestionnaire")[0])
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="gest_ajout", password="secret123")

    def test_bouton_affiche_a_cote_de_la_liste(self):
        from .forms import DepenseForm
        html = self.client.get(reverse("ajoutRapide", args=["fournisseur"]))  # charge le tenant courant
        self.assertEqual(html.status_code, 200)
        rendu = str(DepenseForm()["categorie"])
        self.assertIn('class="champ-ajout"', rendu)
        self.assertIn('data-ajout="categorie_depense"', rendu)
        self.assertIn('data-modele-ajout="categorie_depense"', rendu)

    def test_creer_un_fournisseur(self):
        url = reverse("ajoutRapide", args=["fournisseur"])
        formulaire = self.client.get(url).json()
        self.assertEqual(formulaire["titre"], "Nouveau fournisseur")
        self.assertIn('name="ajout-nom"', formulaire["html"])
        out = self.client.post(url, {"ajout-nom": "Laborex", "ajout-adresse": "Kaloum", "ajout-telephone": "620000000"}).json()
        self.assertTrue(out["success"], out)
        f = Fournisseur.all_objects.get(pk=out["id"])
        self.assertEqual((f.nom, f.entreprise_id, out["libelle"]), ("Laborex", self.entreprise.id, "Laborex"))

    def test_erreurs_et_doublon(self):
        url = reverse("ajoutRapide", args=["categorie"])
        vide = self.client.post(url, {"ajout-nom": ""}).json()
        self.assertFalse(vide["success"])
        self.assertIn("ar-erreur", vide["html"])
        self.assertTrue(self.client.post(url, {"ajout-nom": "Antibiotiques"}).json()["success"])
        doublon = self.client.post(url, {"ajout-nom": "Antibiotiques"}).json()
        self.assertFalse(doublon["success"])
        self.assertIn("existe déjà", doublon["html"])

    def test_pas_de_plus_imbrique_dans_la_fenetre(self):
        html = self.client.get(reverse("ajoutRapide", args=["produit"])).json()["html"]
        self.assertIn('name="ajout-categorie"', html)
        self.assertNotIn("btn-ajout-rapide", html)
        self.assertNotIn('id="idDatePeremption"', html)  # identifiants de la page non repris

    def test_droits(self):
        caissier = get_user_model().objects.create_user(username="caissier_ajout", password="secret123", entreprise=self.entreprise)
        caissier.groups.add(Group.objects.get_or_create(name="Utilisateur")[0])
        self.client.login(username="caissier_ajout", password="secret123")
        r = self.client.post(reverse("ajoutRapide", args=["fournisseur"]), {"ajout-nom": "X"})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Fournisseur.all_objects.filter(nom="X").exists())
        self.assertEqual(self.client.get(reverse("ajoutRapide", args=["inconnu"])).status_code, 404)


class VenteCreditAvanceFactureTests(TestCase):
    """Vente à crédit avec avance : les factures (ticket et A4) montrent l'avance et le reste."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique Avance", ville="Conakry")
        self.user = get_user_model().objects.create_user(username="vendeur_avance", password="secret123", entreprise=self.entreprise)
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="vendeur_avance", password="secret123")
        self.cli = Client.objects.create(entreprise=self.entreprise, nom="Mariama", pourcentage=0, detteMaximale=0)
        self.produit = Produit.objects.create(entreprise=self.entreprise, libelle="Riz", quantite=50,
                                              prixAchat=100, prixEnGros=150, prixDetail=200)
        r = self.client.post(reverse("sync_ventes"), content_type="application/json", data=json.dumps({
            "id_local": "avance-1", "montant": 2000, "remise": 0, "typeVente": "detail", "typePayement": "Pret",
            "client": self.cli.id, "montantVerse": 500, "dateEcheance": "2026-12-31", "date": "2026-12-12",
            "lignes": [{"produit_id": self.produit.id, "quantite": 10, "prix": 200}]}))
        self.assertEqual(r.status_code, 200, r.content)
        self.vente = Commande.all_objects.get(client_uid="avance-1")

    def test_situation_credit(self):
        from .views import situation_credit_vente
        self.assertEqual(situation_credit_vente(self.vente), (True, 500, 1500))

    def test_ticket_et_facture_a4(self):
        from unittest import mock
        from . import views
        rendus = {}
        def capture(nom, contexte, *args):
            rendus[nom] = contexte
            from django.http import HttpResponse
            return HttpResponse(b"%PDF", content_type="application/pdf")
        with mock.patch.object(views, "generate_pdf_response_vrais", side_effect=capture):
            self.client.get(reverse("pdf_facture_proforma_2", args=[self.vente.id]))
        a4 = rendus["CommercialSoft/pdfFactureProforma.html"]
        self.assertEqual((a4["est_pret"], a4["montant_verse"], a4["montant_restant"]), (True, "500", "1 500"))
        from django.template.loader import render_to_string
        html = render_to_string("CommercialSoft/recuVente.html", {
            "listes": [], "est_pret": True, "montant_verse": "500", "montant_restant": "1.500"})
        self.assertNotIn("Reste", html)  # pas de lignes : rien affiché
        r = self.client.post(reverse("recu_offline"), {"jsonData": json.dumps({
            "lignes": [{"nom": "Riz", "quantite": 10, "prix": 200}], "typePayement": "Pret", "montantVerse": 500,
            "nomClientSimple": "Mariama", "telClient": "620"})})
        self.assertEqual(r["Content-Type"], "application/pdf")


class FactureClientSaisiTests(TestCase):
    """Facture d'une vente : client de la vente si elle en a un ; sinon nom / téléphone saisis à l'impression."""

    def setUp(self):
        self.entreprise = Entreprise.objects.create(nom="Boutique Facture", ville="Conakry")
        self.user = get_user_model().objects.create_user(username="vendeur_fact", password="secret123", entreprise=self.entreprise)
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="vendeur_fact", password="secret123")
        self.vente = Commande.all_objects.create(entreprise=self.entreprise, user=self.user, montant=1000, montantAchat=0)

    def _contexte(self, nom_url, **params):
        from unittest import mock
        from . import views
        rendus = {}
        def capture_a4(gabarit, contexte, *a):
            rendus['ctx'] = contexte
            from django.http import HttpResponse
            return HttpResponse(b"%PDF", content_type="application/pdf")
        def capture_ticket(gabarit, contexte, nom):
            rendus['ctx'] = contexte
            from django.http import HttpResponse
            return HttpResponse(b"%PDF", content_type="application/pdf")
        with mock.patch.object(views, "generate_pdf_response_vrais", side_effect=capture_a4), \
             mock.patch.object(views, "reponse_pdf_en_memoire", side_effect=capture_ticket):
            self.client.get(reverse(nom_url, args=[self.vente.id]), params)
        return rendus['ctx']

    def test_nom_et_telephone_saisis(self):
        a4 = self._contexte("pdf_facture_proforma_2", nom="Fatou Camara", tel="622334455")
        self.assertEqual((a4["client"], a4["numero_client"]), ("Fatou Camara", "622334455"))
        ticket = self._contexte("commerce_recu", nom="Fatou Camara", tel="622334455")
        self.assertEqual(ticket["client_libre"], "Fatou Camara (622334455)")

    def test_client_de_la_vente_prioritaire(self):
        c = Client.objects.create(entreprise=self.entreprise, nom="Mariama", telephone="620", pourcentage=0, detteMaximale=0)
        self.vente.client = c
        self.vente.save()
        a4 = self._contexte("pdf_facture_proforma_2", nom="Autre", tel="1")
        self.assertEqual((a4["client"], a4["numero_client"]), ("Mariama", "620"))
        self.assertEqual(self._contexte("commerce_recu", nom="Autre")["client_libre"], "")


class RecuVersementTests(TestCase):
    """Reçu de versement client : PDF (visionneuse avec Imprimer et WhatsApp)."""

    def setUp(self):
        from .models import PretClient, VersementClient
        self.entreprise = Entreprise.objects.create(nom="Pharma Recu", ville="Conakry")
        user = get_user_model().objects.create_user(username="caisse_recu", password="secret123", entreprise=self.entreprise)
        user.user_permissions.add(*Permission.objects.filter(codename__in=["view_versementclient", "add_versementclient"]))
        self.client.login(username="caisse_recu", password="secret123")
        cli = Client.objects.create(entreprise=self.entreprise, nom="Mariama Bah", telephone="620112233",
                                    pourcentage=0, detteMaximale=0)
        PretClient.objects.create(entreprise=self.entreprise, client=cli, montant=50000, user=user)
        self.versement = VersementClient.objects.create(entreprise=self.entreprise, client=cli, montant=20000, user=user)

    def test_recu_versement_est_un_pdf(self):
        r = self.client.get(reverse("imprimer_recu_versement", args=[self.versement.id]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_liste_des_versements_propose_le_recu(self):
        r = self.client.get(reverse("commerce_versementClient"))
        self.assertContains(r, reverse("imprimer_recu_versement", args=[self.versement.id]))


class ReceptionEspecesProvenanceTests(TestCase):
    """Réception en espèces : part caisse du jour (gérants) → dépense liée,
    part Espèce/Banque (argent du patron) → décaissement lié ; partage possible."""

    def setUp(self):
        from .models import Decaissement, Depense
        self.Decaissement, self.Depense = Decaissement, Depense
        self.entreprise = Entreprise.objects.create(nom="Boutique Provenance", ville="Conakry")
        self.user = get_user_model().objects.create_user(username="gest_prov", password="secret123", entreprise=self.entreprise)
        self.user.groups.add(Group.objects.get_or_create(name="Gestionnaire")[0])
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label="CommercialSoft"))
        self.client.login(username="gest_prov", password="secret123")
        self.f = Fournisseur.objects.create(entreprise=self.entreprise, nom="F", adresse="x", telephone="620000000")
        self.p = Produit.objects.create(entreprise=self.entreprise, libelle="Riz", quantite=0, quantiteTotal=0,
                                        prixAchat=1, prixEnGros=1, prixDetail=1)

    def _recevoir(self, id_local, montant_caisse, quantite=10, prix=1000):
        from django.utils import timezone as tz
        r = self.client.post(reverse("api_sync_livraisons"), content_type="application/json", data=json.dumps({
            "id_local": id_local, "fournisseur": self.f.id, "montant": quantite * prix, "typePayement": "Espece",
            "date": tz.localdate().isoformat(), "montantCaisse": montant_caisse,
            "lignes": [{"produit_id": self.p.id, "quantite": quantite, "prix": prix, "prixDetail": prix}],
        }))
        self.assertEqual(r.status_code, 200, r.content)
        return Livraison.all_objects.get(client_uid=id_local)

    def _parts(self, liv):
        from . import decaissements_auto
        return decaissements_auto.montants_lies(liv)

    def test_tout_espece_banque_par_defaut(self):
        liv = self._recevoir("p1", None)
        self.assertEqual(self._parts(liv), (0, 10000))
        self.assertFalse(self.Depense.all_objects.filter(livraison=liv).exists())

    def test_tout_caisse_du_jour(self):
        liv = self._recevoir("p2", 10000)
        self.assertEqual(self._parts(liv), (10000, 0))
        self.assertFalse(self.Decaissement.all_objects.filter(livraison=liv).exists())
        dep = self.Depense.all_objects.get(livraison=liv)
        self.assertEqual((dep.user, dep.categorie.nom), (self.user, "Achat fournisseur (réception)"))
        # la dépense diminue la caisse du jour du gérant
        from .views import _calculer_totaux_bilan
        self.assertEqual(_calculer_totaux_bilan({"user": self.user})["totalDepense"], 10000)

    def test_partage_et_part_caisse_bornee(self):
        liv = self._recevoir("p3", 4000)
        self.assertEqual(self._parts(liv), (4000, 6000))
        trop = self._recevoir("p4", 999999)
        self.assertEqual(self._parts(trop), (10000, 0))

    def test_modification_du_total_garde_la_part_caisse(self):
        from . import decaissements_auto as dauto
        liv = self._recevoir("p5", 4000)
        dauto.mettre_a_jour_livraison(liv, 15000)
        self.assertEqual(self._parts(liv), (4000, 11000))
        dauto.mettre_a_jour_livraison(liv, 3000)  # plus petit que la part caisse
        self.assertEqual(self._parts(liv), (3000, 0))
        liv2 = self._recevoir("p6", 10000)  # tout en caisse puis total augmenté : le surplus va en décaissement
        dauto.mettre_a_jour_livraison(liv2, 12000)
        self.assertEqual(self._parts(liv2), (10000, 2000))

    def test_suppression_reception_supprime_depense_et_decaissement(self):
        liv = self._recevoir("p7", 4000)
        page = self.client.get(reverse("commerce_receptionDelete", args=[liv.id]))
        self.assertContains(page, "dépense caisse du jour liée")
        self.client.post(reverse("commerce_receptionDelete", args=[liv.id]),
                         {"supprimer_decaissement_present": "1", "supprimer_decaissement": "on"})
        self.assertFalse(Livraison.all_objects.filter(pk=liv.pk).exists())
        self.assertFalse(self.Depense.all_objects.filter(intitule__contains=f"n° {liv.pk} ").exists())
        self.assertEqual(self.Decaissement.all_objects.filter(motif__contains=f"n° {liv.pk} ").count(), 0)
