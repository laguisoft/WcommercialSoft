"""Import d'un fichier (Excel ou CSV) dans la page de réception.

Le fichier donne les produits (nom ou code-barres) et leurs quantités. Les
prix et la date de péremption viennent de la fiche du produit en base ;
l'utilisateur les corrige dans le tableau de la réception si besoin. Rien
n'est enregistré ici : les lignes vont dans le tableau de la page, et la
réception est validée comme d'habitude.
"""
import csv
import io
import json
import unicodedata

from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_POST

from .models import Produit
from .views import est_admin_ou_gestionnaire

# En-têtes reconnues (sans accents, en minuscules, sans espaces ni tirets)
ENTETES = {
    'produit': {'produit', 'produits', 'libelle', 'designation', 'nom', 'article', 'nomproduit'},
    'code': {'code', 'codebarre', 'codebarres', 'codebare', 'cb', 'ean', 'reference', 'ref'},
    'quantite': {'quantite', 'qte', 'qt', 'quantites', 'nombre', 'nb'},
}


def _normaliser(texte):
    texte = unicodedata.normalize('NFKD', str(texte or '')).encode('ascii', 'ignore').decode()
    return ''.join(c for c in texte.lower() if c.isalnum())


def _lire_lignes(fichier):
    nom = (fichier.name or '').lower()
    if nom.endswith('.xlsx') or nom.endswith('.xlsm'):
        from openpyxl import load_workbook
        feuille = load_workbook(fichier, read_only=True, data_only=True).worksheets[0]
        return [list(r) for r in feuille.iter_rows(values_only=True)]
    if nom.endswith('.csv') or nom.endswith('.txt'):
        brut = fichier.read()
        try:
            texte = brut.decode('utf-8-sig')
        except UnicodeDecodeError:
            texte = brut.decode('latin-1')
        try:
            dialecte = csv.Sniffer().sniff(texte[:4096], delimiters=';,\t')
        except csv.Error:
            class dialecte(csv.excel):
                delimiter = ';' if texte.count(';') > texte.count(',') else ','
        return [r for r in csv.reader(io.StringIO(texte), dialecte)]
    raise ValueError("Format non pris en charge : choisissez un fichier Excel (.xlsx) ou CSV (.csv).")


def _colonnes(entete):
    cols = {}
    for i, valeur in enumerate(entete):
        cle = _normaliser(valeur)
        for nom, variantes in ENTETES.items():
            if cle in variantes and nom not in cols:
                cols[nom] = i
    return cols


def _quantite(valeur):
    if valeur is None or str(valeur).strip() == '':
        return None
    try:
        return int(float(str(valeur).replace(' ', '').replace(' ', '').replace(',', '.')))
    except ValueError:
        return None


def _mm_aa(produit):
    if not produit.perissable or not produit.datePeremption:
        return ''
    return produit.datePeremption.strftime('%m/%y')


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_POST
def api_import_reception(request):
    from .progression import Progression
    progression = Progression.depuis_requete(request, nb_etapes=2)

    def erreur(message):
        progression.echouer(message)
        return JsonResponse({'success': False, 'error': message}, status=400)

    fichier = request.FILES.get('fichier')
    if not fichier:
        return erreur("Choisissez un fichier.")
    progression.etape("Lecture du fichier")
    try:
        lignes = _lire_lignes(fichier)
    except ValueError as e:
        return erreur(str(e))
    except Exception:
        return erreur("Fichier illisible : vérifiez qu'il s'agit bien d'un fichier Excel ou CSV.")

    # Ligne d'en-tête : la première qui contient une colonne quantité
    debut, cols = None, {}
    for i, ligne in enumerate(lignes[:20]):
        cols = _colonnes(ligne)
        if 'quantite' in cols and ('produit' in cols or 'code' in cols):
            debut = i + 1
            break
    if debut is None:
        return erreur("Colonnes introuvables : le fichier doit avoir une colonne « Produit » (ou « Code-barres ») "
                      "et une colonne « Quantité » sur sa première ligne.")

    produits = list(Produit.objects.only(
        'id', 'libelle', 'codebare', 'prixAchat', 'prixEnGros', 'prixDetail', 'datePeremption', 'perissable', 'categorie'))
    par_code = {str(p.codebare).strip().lower(): p for p in produits if p.codebare}
    # Nom comparé sans accents, majuscules, espaces ni ponctuation (« Paracetamol 500 mg » = « Paracétamol 500mg »)
    par_nom = {}
    for p in produits:
        par_nom.setdefault(_normaliser(p.libelle), p)

    # Un produit présent sur plusieurs lignes du fichier : une seule ligne, quantités additionnées
    trouves, inconnus, ignores = {}, [], 0
    for ligne in progression.suivre(lignes[debut:], "Recherche des produits"):
        valeur = lambda nom: ligne[cols[nom]] if nom in cols and cols[nom] < len(ligne) else None
        nom = str(valeur('produit') or '').strip()
        code = str(valeur('code') or '').strip()
        if code.endswith('.0'):
            code = code[:-2]  # code-barres lu comme nombre par Excel
        qte = _quantite(valeur('quantite'))
        if not nom and not code:
            continue
        if qte is None or qte <= 0:
            ignores += 1
            continue
        produit = par_code.get(code.lower()) if code else None
        produit = produit or (par_nom.get(_normaliser(nom)) if nom else None)
        if produit is None:
            inconnus.append({'nom': nom or code, 'code': code, 'quantite': qte})
            continue
        if produit.id in trouves:
            trouves[produit.id]['quantite'] += qte
            continue
        trouves[produit.id] = {
            'produit_id': produit.id, 'nom': produit.libelle, 'quantite': qte,
            'prix': int(produit.prixAchat or 0), 'prixEnGros': int(produit.prixEnGros or 0),
            'prixDetail': int(produit.prixDetail or 0), 'peremption': _mm_aa(produit),
            'perissable': produit.perissable, 'categorie': produit.categorie_id or 0,
        }
    progression.terminer(f"{len(trouves)} produit(s) reconnu(s)")
    return JsonResponse({'success': True, 'lignes': list(trouves.values()), 'inconnus': inconnus, 'ignores': ignores})


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
def modele_import_reception(request):
    """Fichier Excel à remplir : tous les produits, colonne Quantité vide."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    classeur = Workbook()
    feuille = classeur.active
    feuille.title = 'Réception'
    feuille.append(['Produit', 'Code-barres', 'Quantité'])
    for cellule in feuille[1]:
        cellule.font = Font(bold=True)
    for p in Produit.objects.order_by('libelle').only('libelle', 'codebare'):
        feuille.append([p.libelle, p.codebare or '', None])
    feuille.column_dimensions['A'].width = 45
    feuille.column_dimensions['B'].width = 18
    feuille.column_dimensions['C'].width = 12
    tampon = io.BytesIO()
    classeur.save(tampon)
    reponse = HttpResponse(tampon.getvalue(),
                           content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    reponse['Content-Disposition'] = 'attachment; filename="modele_reception.xlsx"'
    return reponse


@login_required
@user_passes_test(est_admin_ou_gestionnaire)
@require_POST
def inconnus_import_excel(request):
    """Lignes du fichier importé sans produit en base, en Excel (même format que
    l'import : après création des produits, ce fichier peut être réimporté)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    try:
        lignes = json.loads(request.POST.get('lignes') or '[]')
    except ValueError:
        lignes = []
    classeur = Workbook()
    feuille = classeur.active
    feuille.title = 'Produits introuvables'
    feuille.append(['Produit', 'Code-barres', 'Quantité'])
    for cellule in feuille[1]:
        cellule.font = Font(bold=True)
    for l in lignes if isinstance(lignes, list) else []:
        if isinstance(l, dict):
            code = str(l.get('code') or '')
            nom = str(l.get('nom') or '')
            feuille.append([nom if nom != code else '', code, l.get('quantite')])
    feuille.column_dimensions['A'].width = 45
    feuille.column_dimensions['B'].width = 18
    feuille.column_dimensions['C'].width = 12
    tampon = io.BytesIO()
    classeur.save(tampon)
    reponse = HttpResponse(tampon.getvalue(),
                           content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    reponse['Content-Disposition'] = 'attachment; filename="produits_introuvables.xlsx"'
    return reponse
