from django.contrib import admin
from django.urls import path, include
from . import views
from . import views_inventaire
from . import views_apporteurs
from . import views_reception_import
from . import views_ajout_rapide


urlpatterns=[
    path('accounts/', include(('accounts.urls', 'accounts'), namespace='accounts')),
    path('register/', include(('accounts.urls', 'register'), namespace='accounts')),

    path('dashboard/', views.dashboard, name="commerce_dashboard"),
    path('fournisseur/', views.fournisseur_list_create,name="commerce_fournisseur"),    
    path('fournisseur/modification/<int:pk>/', views.fournisseur_edit,name="commerce_fournisseurEdit"),
    path('fournisseur/suppression/<int:pk>/', views.fournisseur_delete,name="commerce_fournisseurDelete"),
    path('commerce/fournisseur/liste', views.situation_fournisseur,name="commerce_situationFournisseur"),
    path('commerce/fournisseur/recherche', views.recherche_fournisseur,name="commerce_rechercheFournisseur"),
    path('commerce/fournisseur/situation/etat', views.pdf_etat_situation_fournisseur,name="commerce_etatSituationFournisseur"),
    #-------------------Categories-------------------------
    path('categorie/', views.categorie_list_create,name="commerce_categorie"),    
    path('categorie/modification/<int:pk>/', views.categorie_edit,name="commerce_categorieEdit"),
    path('categorie/suppression/<int:pk>/', views.categorie_delete,name="commerce_categorieDelete"),
    #-------------------Produits-------------------------
    path('produit/', views.produit_list_create,name="commerce_produit"),    
    path('produit/modification/<int:pk>/', views.produit_edit,name="commerce_produitEdit"),
    path('produit/quantite-max/<int:pk>/', views.produit_quantite_max,name="produitQuantiteMax"),
    path('modifier-produit-ajax/',views.modifierProduitAjax,name='modifierProduitAjax'),
    path('produit/modifiction/prix/', views.modifierPrixProduit,name="commerce_modificationPrixProduit"),
    path('produit/suppression/<int:pk>/', views.produit_delete,name="commerce_produitDelete"),
    path('get-produit-details/', views.get_produit_details, name='get_produit_details'),
    path('produitDisponible', views.produit_list,name="produitDisponible"),
    path('produit/recherche', views.recherche_produit,name="rechercheProduit"),
    path('produit/pdf/produitDisponible', views.pdf_Produit_disponible,name="pdfProduitDisponible"),
    path('produit/pdf/produitLivrer', views.pdf_Produit_livrer,name="pdfProduitLivrer"),
    path('produitLivrer', views.produit_livrer,name="produitLivrer"),
    path('produit/rechercheLivrer', views.recherche_produit_livrer,name="rechercheProduitLivrer"),
    path('produit/perime', views.produit_perime,name="commerce_produitPerime"),    
    path('produits/perime/etat', views.pdf_etat_produit_perime,name="commerce_etatProduitPerime"),
    path('produits/perime/non-perissable/<int:pk>/', views.produit_non_perissable,name="commerce_produitNonPerissable"),
    path('produits/perime/parametre', views.parametre_peremption,name="commerce_parametrePeremption"),
    path('produit/rupture', views.produit_rupture,name="commerce_produitEnRupture"),    
    path('produits/rupture/etat', views.pdf_etat_produit_rupture,name="commerce_etatProduitEnRupture"),
    #-------------------Reception-------------------------
    path('reception/', views.reception_create,name="commerce_reception"),    
    path('reception/detail/<int:pk>/', views.detail_reception,name="commerce_detailReception"),
    path('reception/modification/<int:pk>/', views.reception_edit,name="commerce_modReception"),
    path('reception/suppression/<int:pk>/', views.reception_delete,name="commerce_receptionDelete"),
    path('reception/supLivraisonProduit/<int:pk>/', views.produit_livrer_delete,name="commerce_deleteReception"),
    #-------------------Vente-------------------------
    path('vente/', views.vente_creates,name="commerce_vente"),    
    path('vente/modification/<int:pk>/', views.produit_edit,name="commerce_venteEdit"),
    path('vente/suppression/<int:pk>/', views.vente_delete,name="commerce_venteDelete"),
    path('vente/commande/modification/<int:pk>/', views.modifier_commande,name="commerce_modVente"),
    path('vente/commande/suppression/', views.commandeP_delete,name="commerce_commandePDelete"),
    path('vente/recu/<int:pk>/', views.recu,name="commerce_recu"),
    path("recu-offline/", views.recu_offline, name="recu_offline"),
    path('vente/produitVendu', views.produit_vendu, name="commerce_produitVendu"),
    path('vente/recherche/vente', views.recherche_vente,name="rechercheVente"),
    path('vente/produitParVente', views.produit_par_vente, name="produitParVente"),
    path('vente/situation', views.situation_vente,name="situationVente"),
    path('vente/situation/produit/<int:pk>/', views.mouvements_produit,name="mouvementsProduit"),
    path('vente/recherche/situation', views.recherche_situation_vente,name="rechercheSituationVente"),
    path('vente/situation/etat', views.pdf_etat_situation_vente,name="pdfSituationVente"),
    path('vente/detail/vente', views.detail_vente,name="detailVente"),
    path('vente/recherche/detail/vente', views.recherche_detail_vente,name="rechercheDetailVente"),
    path('vente/client', views.vente_par_client, name="commerce_venteParClient"),
    path('vente/recherche/vente/client', views.recherche_vente_client,name="rechercheVenteClient"),
    path('vente/recherche/vente/payement', views.recherche_vente_payement,name="rechercheVentePayement"),
    path('vente/payement', views.vente_par_payement, name="commerce_venteParPayement"),
    path('vente/recherche/vente/categorie', views.recherche_vente_categorie,name="rechercheVenteCategorie"),
    path('vente/categorie', views.vente_par_categorie, name="commerce_venteParCategorie"),
    path('vente/recherche/vente/type', views.recherche_vente_type,name="rechercheVenteType"),
    path('vente/type', views.vente_par_type, name="commerce_venteParType"),
    path('vente/pourcentage', views.vente_par_pourcentage, name="commerce_venteParPourcentage"),
    path('vente/client-special', views.client_special_recherche, name="commerce_clientSpecial"),
    path('vente/recherche/client-special', views.recherche_client_special, name="rechercheClientSpecial"),
    path('vente/detail/client-special', views.detail_client_special, name="detailClientSpecial"),
    path('vente/facture/proforma', views.pdf_facture_proforma, name="pdf_facture_proforma"),
    path('pdf/facture/<int:commande_id>/', views.pdf_facture_proforma_2, name='pdf_facture_proforma_2'),
    path('facture/<int:commande_id>/excel/', views_reception_import.facture_excel, name='factureExcel'),
    path('pdf/facture/demande/<int:demande_id>/', views.pdf_facture_proforma_demande, name='pdf_facture_proforma_demande'),
    path('commerce/detailVente/etat', views.pdf_etat_detail_vente,name="commerce_etatDetailVente"),

    #--
    path('commerce/depense', views.depense_list_create,name="commerce_depense"),
    path('commerce/depense/modification/<int:pk>/', views.depense_edit,name="commerce_modDepense"),
    path('commerce/depense/suppression/<int:pk>/', views.depense_delete,name="commerce_supDepense"),
    path('commerce/depense/liste', views.depense_list,name="commerce_listeDepense"),
    path('commerce/depense/recherche', views.recherche_depense,name="commerce_rechercheDepense"),
    path('commerce/depense/etat', views.pdf_etat_depense,name="commerce_etatDepense"),
    #--
    path('commerce/categories', views.categorie_depense_list_create,name="commerce_categorieDepense"),
    path('commerce/categorie/modification/<int:pk>/', views.categorie_depense_edit,name="commerce_modCategorieDepense"),
    path('commerce/categorie/suppression/<int:pk>/', views.categorie_depense_delete,name="commerce_supCategorieDepense"),
    
    #--
    path('commerce/decaissement', views.decaissement_list_create,name="commerce_decaissement"),
    path('commerce/decaissement/modification/<int:pk>/', views.decaissement_edit,name="commerce_modDecaissement"),
    path('commerce/decaissement/suppression/<int:pk>/', views.decaissement_delete,name="commerce_supDecaissement"),
    path('commerce/decaissement/liste', views.decaissement_list,name="commerce_listeDecaissement"),
    path('commerce/decaissement/recherche', views.recherche_decaissement,name="commerce_rechercheDecaissement"),
    #path('commerce/decaissement/etat', views.pdf_etat_decaissement,name="commerce_etatDecaissement"),
    #--
    path('commerce/categories/decaissement', views.categorie_decaissement_list_create,name="commerce_categorieDecaissement"),
    path('commerce/categorie/decaissement/modification/<int:pk>/', views.categorie_decaissement_edit,name="commerce_modCategorieDecaissement"),
    path('commerce/categorie/decaissement/suppression/<int:pk>/', views.categorie_decaissement_delete,name="commerce_supCategorieDecaissement"),
    #--
    path('commerce/versementClient', views.versementClient_list_create,name="commerce_versementClient"),
    path('commerce/versementClient/modification/<int:pk>/', views.versementClient_edit,name="commerce_modVersementClient"),
    path('commerce/versementClient/suppression/<int:pk>/', views.versementClient_delete,name="commerce_supVersementClient"),
    path('commerce/versementClient/liste', views.versementClient_list,name="commerce_listeVersementClient"),
    path('commerce/versementClient/recherche', views.recherche_versementClient,name="commerce_rechercheVersementClient"),
    path('commerce/versementClient/etat', views.pdf_etat_versementClient,name="commerce_etatVersementClient"),
    path('versement/recu/<int:versement_id>/', views.imprimer_recu_versement, name='imprimer_recu_versement'),
    path('client/situation/<int:client_id>/', views.imprimer_situation_client, name='imprimer_situation_client'),


    #-- client
    path('commerce/client', views.client_list_create,name="commerce_client"),
    path('commerce/client/modification/<int:pk>/', views.client_edit,name="commerce_modClient"),
    path('commerce/client/suppression/<int:pk>/', views.client_delete,name="commerce_supClient"),
    path('commerce/client/liste', views.client_list,name="commerce_listeClient"),
    path('commerce/client/recherche', views.recherche_client,name="commerce_rechercheClient"),
    path('commerce/client/etat', views.pdf_etat_client,name="commerce_etatClient"),
    path('commerce/client/situation/etat', views.pdf_etat_situation_client,name="commerce_etatListeClient"),
    path('commerce/client/compte/<int:pk>/', views.client_compte_creer, name='client_compte_creer'),
    path('commerce/client/api/creer/', views.api_creer_client, name='api_creer_client'),
    #-- pretClient
    path('commerce/pret/Client', views.pretClient_list_create,name="commerce_pretClient"),
    path('commerce/pret/client/modification/<int:pk>/', views.pretClient_edit,name="commerce_modPretClient"),
    path('commerce/pret/client/suppression/<int:pk>/', views.pretClient_delete,name="commerce_supPretClient"),
    path('commerce/pret/client/liste', views.pretClient_list,name="commerce_listePretClient"),
    path('commerce/pret/client/recherche', views.recherche_pretClient,name="commerce_recherchePretClient"),
    path('commerce/pret/detail/<int:pk>/', views.detail_pret_client,name="commerce_detailClient"),
    path('commerce/pret/detail/<int:pk>/annuler/', views.annuler_dette_client,name="commerce_annulerDetteClient"),
    path('commerce/pret/annulation/suppression/<int:pk>/', views.supprimer_annulation_dette_client,name="commerce_supAnnulationDetteClient"),
    path('commerce/pret/client/etat', views.pdf_etat_pretClient,name="commerce_etatPretClient"),
    path('commerce/client/reste/<int:id>/', views.get_reste_client, name='get_reste_client'),

    #-- fournisseur
    path('commerce/fournisseur', views.fournisseur_list_create,name="commerce_fournisseur"),
    path('commerce/fournisseur/modification/<int:pk>/', views.fournisseur_edit,name="commerce_modFournisseur"),
    path('commerce/fournisseur/suppression/<int:pk>/', views.fournisseur_delete,name="commerce_supFournisseur"),
    path('commerce/fournisseur/detail/<int:pk>/', views.detail_pret_fournisseur,name="commerce_detailFournisseur"),
    #-- versement fournisseur
    path('commerce/versementFournisseur', views.versementFournisseur_list_create,name="commerce_versementFournisseur"),
    path('commerce/versementFournisseur/modification/<int:pk>/', views.versementFournisseur_edit,name="commerce_modVersementFournisseur"),
    path('commerce/versementFournisseur/suppression/<int:pk>/', views.versementFournisseur_delete,name="commerce_supVersementFournisseur"),
    #path('commerce/versementFournisseur/liste', views.versementFournisseur_list,name="commerce_listeVersementFournisseur"),
    #path('commerce/versementFournisseur/recherche', views.recherche_versementFournisseur,name="commerce_rechercheVersementFournisseur"),
    #path('commerce/versementFournisseur/etat', views.pdf_etat_versementFournisseur,name="commerce_etatVersementFournisseur"),        
     #-- versement fournisseur
    path('commerce/detteFournisseur', views.detteFournisseur_list_create,name="commerce_detteFournisseur"),
    path('commerce/detteFournisseur/modification/<int:pk>/', views.detteFournisseur_edit,name="commerce_modDetteFournisseur"),
    path('commerce/detteFournisseur/suppression/<int:pk>/', views.detteFournisseur_delete,name="commerce_supDetteFournisseur"),
    #-- societe
    path('commerce/societe', views.societe_list_create,name="commerce_societe"),
    path('commerce/societe/modification/<int:pk>/', views.societe_edit,name="commerce_modSociete"),
    path('commerce/societe/suppression/<int:pk>/', views.societe_delete,name="commerce_supSociete"),
    #-- autres
    path('bilan', views.bilan,name="commerce_bilan"),
    path('bilan/recherche', views.recherche_bilan,name="rechercheBilan"),
    path('bilan/etat', views.pdf_etat_bilan,name="pdfBilan"),
    path('commerce/situation/boutique', views.situation_boutique,name="commerce_situationBoutique"),
    path('commerce/recherche/situation/boutique', views.recherche_situation_boutique,name="commerce_rechercheSituationBoutique"),
    path('commerce/situation/boutique/etat', views.pdf_etat_situation_boutique,name="commerce_etatSituationBoutique"),
    path('commerce/beneficevente', views.benefice_sur_vente,name="commerce_beneficeSurVente"),
    path('commerce/benefice/recherche', views.recherche_benefice_sur_vente,name="commerce_rechercheBeneficeSurVente"),
    path('commerce/benefice/recherche', views.recherche_pourcentage_sur_vente,name="commerce_recherchePourcentageVente"),
    #-- versement gerant
    path('commerce/versementGerant', views.versementGerant_list_create,name="commerce_versementGerant"),
    path('commerce/versementGerant/modification/<int:pk>/', views.versementGerant_edit,name="commerce_modVersementGerant"),
    path('commerce/versementGerant/suppression/<int:pk>/', views.versementGerant_delete,name="commerce_supVersementGerant"),
    path('commerce/versementGerant/liste', views.versementGerant_list,name="commerce_listeVersementGerant"),
    path('commerce/versementGerant/recherche', views.recherche_versementGerant,name="commerce_rechercheVersementGerant"),
    path('commerce/versementGerant/etat', views.pdf_etat_versementGerant,name="commerce_etatVersementGerant"),
    #-- inventaire
    path('commerce/inventaire', views.inventaire,name="inventaire"),
    path('commerce/inventaire/etat', views.pdf_inventaire,name="etatInventaire"),
    path('commerce/inventaires/', views_inventaire.inventaires_liste, name="inventairesListe"),
    path('commerce/apporteurs/', views_apporteurs.apporteurs, name="apporteurs"),
    path('commerce/ajout-rapide/<str:modele>/', views_ajout_rapide.ajout_rapide, name="ajoutRapide"),
    path('commerce/apporteurs/<int:pk>/', views_apporteurs.apporteur_detail, name="apporteurDetail"),
    path('commerce/apporteurs/<int:pk>/modifier/', views_apporteurs.apporteur_modifier, name="apporteurModifier"),
    path('commerce/apporteurs/<int:pk>/supprimer/', views_apporteurs.apporteur_supprimer, name="apporteurSupprimer"),
    path('commerce/inventaires/<int:pk>/rapport/', views_inventaire.inventaire_rapport, name="inventaireRapport"),
    path('commerce/inventaires/<int:pk>/feuille/', views_inventaire.inventaire_feuille_pdf, name="inventaireFeuillePdf"),
    path('commerce/inventaires/<int:pk>/cloturer/', views_inventaire.inventaire_cloturer, name="inventaireCloturer"),
    path('commerce/inventaires/<int:pk>/supprimer/', views_inventaire.inventaire_supprimer, name="inventaireSupprimer"),
    path('commerce/inventaires/saisie/', views_inventaire.inventaire_saisie, name="inventaireSaisie"),
    path('commerce/inventaires/saisie/<int:pk>/', views_inventaire.inventaire_saisie_detail, name="inventaireSaisieDetail"),
    path('commerce/inventaires/saisie/<int:pk>/supprimer/', views_inventaire.inventaire_saisie_supprimer, name="inventaireSaisieSupprimer"),
    path('commerce/inventaires/ligne/<int:pk>/supprimer/', views_inventaire.inventaire_ligne_supprimer, name="inventaireLigneSupprimer"),
    path('api/inventaire/', views_inventaire.api_inventaire, name="api_inventaire"),
    path('api/sync/inventaire/', views_inventaire.api_sync_inventaire, name="api_sync_inventaire"),
    path('valider-quantite/', views.valider_quantite, name='validerQuantite'),
    #-- Reception par produit
    path('commerce/reception/produit', views.reception_par_produit,name="receptionParProduit"),
    path('commerce/reception/produit/recheche', views.recherche_reception_produit, name="rechercheReceptionParProduit"),
    path('commerce/reception/produit/etat', views.pdf_etat_reception_produit, name="pdfReceptionParProduit"),
    #-- Caisse 
    path('commerce/caisse', views.caisse, name="caisse"),
    path('commerce/caisse/parametre', views.parametre_tresorerie, name="parametreTresorerie"),

    
    path('retours', views.retours, name='retours'),
    path('retours/ajouter/', views.enregistrer_retours, name='ajouter_retours'),
    path('retours/recherche', views.recherche_retours,name="rechercheRetours"),
    path('retours/delete/<int:pk>/', views.retour_delete,name="deleteRetours"),



    
    path('charge/donnee', views.import_excel_view,name="chargeDonnee"),
    path('importer/entreprise', views.import_entreprise_view, name="importEntreprise"),
    path('importer/ancienne-application', views.import_ancienne_application_view, name="importAncienneApplication"),
    path('parametre/table', views.export_import_table_view, name="exportImportTable"),
    path('progression/<str:jeton>/', views.progression_tache, name="progressionTache"),
    path('parametre/sauvegarde', views.sauvegarde_view, name="sauvegarde"),
    path('parametre/sauvegarde/exporter', views.sauvegarde_exporter, name="sauvegardeExporter"),
    path('parametre/sauvegarde/importer', views.sauvegarde_importer, name="sauvegardeImporter"),
    path('parametre/stock/remise-a-zero', views.remise_zero_stock, name="remiseZeroStock"),



    # APIs offline
    #path("api/produits-min/", views.produits_min, name="api_produits_min"),
    path("api/sync/ventes/", views.sync_ventes, name="sync_ventes"),
    #path("api/sync/livraisons/", views.sync_livraisons, name="api_sync_livraisons"),
    path("api/produits/", views.api_produits, name="api_produits"),
    path("api/demandes-commande/en-attente/", views.api_demandes_commande_en_attente, name="api_demandes_commande_en_attente"),

    path("api/reception/", views.api_reception, name="api_reception"),
    path("api/argent-patron/", views.api_argent_patron, name="api_argent_patron"),
    path("api/sync/livraisons/", views.api_sync_livraisons, name="api_sync_livraisons"),
    path("api/reception/import/", views_reception_import.api_import_reception, name="api_import_reception"),
    path("reception/modele-import/", views_reception_import.modele_import_reception, name="modeleImportReception"),
    path("reception/import/introuvables/", views_reception_import.inconnus_import_excel, name="inconnusImportExcel"),

    #-- Portail client (commandes a distance, suivi, versements, solde)
    path('portail/', views.portail_accueil, name='portail_accueil'),
    path('portail/produits/', views.portail_produits, name='portail_produits'),
    path('portail/commande/creer/', views.portail_commande_creer, name='portail_commande_creer'),
    path('portail/commandes/', views.portail_mes_commandes, name='portail_mes_commandes'),
    path('portail/commande/<int:pk>/', views.portail_commande_detail, name='portail_commande_detail'),
    path('portail/commande/<int:pk>/produit/ajouter/', views.portail_commande_ajouter_produit, name='portail_commande_ajouter_produit'),
    path('portail/commande/<int:pk>/produit/<int:ligne_id>/retirer/', views.portail_commande_retirer_produit, name='portail_commande_retirer_produit'),
    path('portail/commande/<int:pk>/facture/', views.portail_facture_pdf, name='portail_facture_pdf'),
    path('portail/versements/', views.portail_versements, name='portail_versements'),

    #-- Gestion des demandes de commande par le personnel
    path('commerce/demandes-commande', views.demandes_commande_liste, name='demandes_commande_liste'),
    path('commerce/demandes-commande/historique', views.demandes_commande_historique, name='demandes_commande_historique'),
    path('commerce/demandes-commande/<int:pk>/traiter/', views.demandes_commande_traiter, name='demandes_commande_traiter'),

]