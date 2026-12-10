from django import forms
from django.contrib.auth.models import User
from .models import Fournisseur, Livraison, Produit, Categorie, LivraisonProduit, Commande, CommandeProduit, Categorie_Depense, Depense, VersementClient, PretClient, Client, Societe, VersementFournisseur, DetteFournisseur, VersementGerant, Decaissement, Categorie_Decaissement, Retour
from django.contrib.auth.forms import UserCreationForm
from .models import User
from django.forms import inlineformset_factory
from django.utils import timezone


# Formulaire pour la connexion
class LoginForm(forms.Form):
    username = forms.CharField(
        widget=forms.TextInput(attrs={
            'placeholder': 'Nom d\'utilisateur',
            'class': 'form-control'
        })
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'placeholder': 'Password',
            'class': 'form-control'
        })
    )


class SelectAjout(forms.Select):
    """Liste déroulante avec un petit bouton « + » collé à droite, dans le même espace :
    il ouvre une fenêtre pour créer un nouvel élément, ajouté à la liste sans recharger
    la page (voir partials/ajout_rapide.html et views_ajout_rapide.py)."""

    def __init__(self, modele, attrs=None, choices=()):
        self.modele = modele
        attrs = dict(attrs or {})
        attrs['data-modele-ajout'] = modele
        super().__init__(attrs, choices)

    def render(self, name, value, attrs=None, renderer=None):
        from django.utils.html import format_html
        from django.utils.safestring import mark_safe
        html = super().render(name, value, attrs, renderer)
        if not self.modele or getattr(self, 'sans_bouton', False):
            return html
        return format_html(
            '<div class="champ-ajout"><div class="champ-ajout-liste">{}</div>'
            '<button type="button" class="btn btn-outline-primary btn-ajout-rapide" data-ajout="{}" '
            'title="Ajouter un nouvel élément" aria-label="Ajouter">+</button></div>',
            mark_safe(html), self.modele)


# Formulaire pour le modèle fournisseur
class FournisseurForm(forms.ModelForm):
    class Meta:
        model = Fournisseur
        fields = ['nom', 'adresse', 'telephone']
        widgets = {
            'nom': forms.TextInput(attrs={'class': 'form-control'}),
            'adresse': forms.TextInput(attrs={'class': 'form-control'}),
            'telephone': forms.TextInput(attrs={'class': 'form-control'}),
        }


# Formulaire pour le modèle categorie
class CategorieForm(forms.ModelForm):
    class Meta:
        model = Categorie
        fields = ['nom']
        widgets = {
            'nom': forms.TextInput(attrs={'class': 'form-control'}),
        }


# Formulaire pour le modèle produit
class ProduitForm(forms.ModelForm):
    categorie = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Categorie.objects.none(),
        required=False,
        widget=SelectAjout('categorie', attrs={'class': 'form-control bootstrap4'}),
    )

    class Meta:
        model = Produit
        fields = ['codebare','categorie','libelle','quantite','prixAchat','prixDetail','prixEnGros','date','datePeremption','perissable','seuil','commentaire','special']
        widgets = {
            'codebare': forms.TextInput(attrs={'class': 'form-control'}),
            'libelle': forms.TextInput(attrs={'class': 'form-control'}),
            'quantite': forms.NumberInput(attrs={'class': 'form-control'}),
            'prixAchat': forms.NumberInput(attrs={'class': 'form-control'}),
            'prixDetail': forms.NumberInput(attrs={'class': 'form-control'}),
            'prixEnGros': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDateEnregistrement'}),
            'datePeremption': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDatePeremption'}),
            'seuil': forms.NumberInput(attrs={'class': 'form-control'}),
            'commentaire': forms.TextInput(attrs={'class': 'form-control'}),
            'special': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'perissable': forms.CheckboxInput(attrs={'class': 'form-check-input', 'id': 'idPerissable'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['categorie'].queryset = Categorie.objects.all()


# Formulaire pour le modèle livraison
class LivraisonForm(forms.ModelForm):
    fournisseur = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Fournisseur.objects.none(),
        widget=SelectAjout('fournisseur', attrs={'class': 'form-control select2bs4'}),
    )

    class Meta:
        model = Livraison
        fields = ['fournisseur','date','montant','numeroFacture']
        widgets = {
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDate'}),
            'montant': forms.NumberInput(attrs={'class': 'form-control','id':'numLivraison','disabled':'true'}),
            'numeroFacture': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fournisseur'].queryset = Fournisseur.objects.all()





# Formulaire pour le modèle livraisonProduit
class LivraisonProduitForm(forms.ModelForm):
    produit = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Produit.objects.none(),
        widget=SelectAjout('produit', attrs={'class': 'form-control select2bs4', "id":"idProduit"}),
    )

    class Meta:
        model = LivraisonProduit
        fields = ['produit','quantite','prix','prixEnGros','prixDetail','peremption']
        widgets = {
            'quantite': forms.NumberInput(attrs={'class': 'form-control', 'id':"quantite"}),
            'prix': forms.NumberInput(attrs={'class': 'form-control','id':'prixAchat'}),
            'prixEnGros': forms.NumberInput(attrs={'class': 'form-control','id':'prixEnGros'}),
            'prixDetail': forms.NumberInput(attrs={'class': 'form-control','id':"prixDetail"}),
            'peremption': forms.TextInput(attrs={'class': 'form-control', 'id':'peremption','placeholder': 'MM/AA', 'maxlength': '5', 'inputmode': 'numeric','pattern': r'\d{2}/\d{2}','autocomplete': 'off'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['produit'].queryset = Produit.objects.all()
        # Le champ est saisi en MM/AA : DateField le refusait (« Saisissez une date valide »)
        self.fields['peremption'] = forms.CharField(
            required=False, widget=self._meta.widgets['peremption'], label=self.fields['peremption'].label,
        )
        if self.instance and self.instance.pk and self.instance.peremption:
            self.initial['peremption'] = self.instance.peremption.strftime('%m/%y')

    def clean_peremption(self):
        """Accepte MM/AA (saisie) ou AAAA-MM-JJ (déjà converti) ; vide = pas de date."""
        import datetime
        import re
        valeur = (self.cleaned_data.get('peremption') or '').strip()
        if not valeur:
            return None
        m = re.fullmatch(r'(\d{1,2})/(\d{2})', valeur)
        if m and 1 <= int(m.group(1)) <= 12:
            return datetime.date(2000 + int(m.group(2)), int(m.group(1)), 1)
        try:
            return datetime.date.fromisoformat(valeur)
        except ValueError:
            raise forms.ValidationError("La date de péremption doit être au format MM/AA.")



# Formulaire pour le modèle livraisonProduit
LivraisonProduitFormSet = inlineformset_factory(
    Livraison, LivraisonProduit,
    form=LivraisonProduitForm,
    extra=1, can_delete=True
)


# Formulaire pour le modèle commande
class CommandeForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # ✅ Si aucune valeur n’est fournie, on met la date du jour
        if not self.initial.get('date'):
            self.initial['date'] = timezone.now().date()

    class Meta:
        model = Commande
        fields = ['montant','remise','date','typeVente','typePayement']
        widgets = {
            'montant': forms.TextInput(attrs={'class': 'form-control','id':'netPayer',"hidden":"true",'readonly':'true'}),
            'remise': forms.NumberInput(attrs={'class': 'form-control','placeholder':'Remise','id':'remise'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idCommande'}),
            'typeVente': forms.Select(attrs={'class': 'form-control', 'id':'typeVente'}),
            'typePayement': forms.Select(attrs={'class': 'form-control','id':'typePayement'}),
        }


# Formulaire pour le modèle livraisonProduit
class CommandeProduitForm(forms.ModelForm):
    produit = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Produit.objects.none(),
        widget=SelectAjout('produit', attrs={'class': 'form-control select2bs4', "id":"idProduit"}),
    )

    class Meta:
        model = CommandeProduit
        fields = ['produit','quantite','prix']
        widgets = {
            'quantite': forms.NumberInput(attrs={'class': 'form-control', 'id':"quantite"}),
            'prix': forms.NumberInput(attrs={'class': 'form-control','id':'prixDetail'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['produit'].queryset = Produit.objects.all()



CommandeProduitFormSet = inlineformset_factory(
    Commande, CommandeProduit,
    form=CommandeProduitForm,
    extra=1, can_delete=True
)






# Formulaire pour le modèle Categorie Depense
class CategorieDepenseForm(forms.ModelForm):
    class Meta:
        model = Categorie_Depense
        fields = ['nom', 'description']
        widgets = {
            'nom': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.TextInput(attrs={'class': 'form-control'}),
        }




# Formulaire pour le modèle Depense
class DepenseForm(forms.ModelForm):
    categorie = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Categorie_Depense.objects.none(),
        widget=SelectAjout('categorie_depense', attrs={'class': 'form-control select2bs4', 'id':'idCategorie'}),
    )

    class Meta:
        model = Depense
        fields = ['intitule','quantite','prix','categorie','date']
        widgets = {
            'intitule': forms.TextInput(attrs={'class': 'form-control'}),
            'quantite': forms.NumberInput(attrs={'class': 'form-control'}),
            'prix': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDate'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['categorie'].queryset = Categorie_Depense.objects.all()







# Formulaire pour le modèle Categorie decaissement
class CategorieDecaissementForm(forms.ModelForm):
    class Meta:
        model = Categorie_Decaissement
        fields = ['nom', 'description']
        widgets = {
            'nom': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.TextInput(attrs={'class': 'form-control'}),
        }




# Formulaire pour le modèle Decaissement
class DecaissementForm(forms.ModelForm):
    categorie = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Categorie_Decaissement.objects.none(),
        widget=SelectAjout('categorie_decaissement', attrs={'class': 'form-control select2bs4', 'id':'idCategorie'}),
    )

    class Meta:
        model = Decaissement
        fields = ['motif','montant','categorie','date']
        widgets = {
            'motif': forms.TextInput(attrs={'class': 'form-control'}),
            'montant': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDate'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['categorie'].queryset = Categorie_Decaissement.objects.all()





# Formulaire pour le modèle Depense
class VersementClientForm(forms.ModelForm):
    client = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Client.objects.none(),
        widget=SelectAjout('client', attrs={'class': 'form-control select2bs4', "id":"idClient"}),
    )

    class Meta:
        model = VersementClient
        fields = ['client', 'montant', 'date', 'typePayement']
        widgets = {
            'montant': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDate'}),
            'typePayement': forms.Select(attrs={'class': 'form-control select2bs4', 'id': 'idTypePayement'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.all()





class pretClientForm(forms.ModelForm):
    client = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Client.objects.none(),
        required=False,
        empty_label="Sélectionnez un client"
    )
    class Meta:
        model = PretClient
        fields = ['client', 'dateEcheance','commentaire']
        widgets = {
            'client': forms.Select(attrs={'class': 'form-control select2bs4', 'id': 'clientid'}),
            'dateEcheance': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date', 'id': 'dateEch'}),
            'commentaire': forms.TextInput(attrs={'class': 'form-control', 'id': 'id_commentaire','placeholder': 'Commentaire'}),
        }
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.all()
        self.fields['client'].required = False
        self.fields['dateEcheance'].required = False



# Formulaire pour le modèle Depense
class detteClientForm(forms.ModelForm):
    client = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Client.objects.none(),
        widget=SelectAjout('client', attrs={'class': "form-control select2bs4", "id":"idClient"}),
    )

    class Meta:
        model = PretClient
        fields = ['client', 'montant', 'date','dateEcheance','commentaire']
        widgets = {
            'montant': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date', 'id':'idDate'}),
            'dateEcheance': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date', 'id':'idDateEch'}),
            'commentaire': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.all()

        




# Formulaire pour le modèle Depense
class clientForm(forms.ModelForm):
    societe = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Societe.objects.none(),
        widget=SelectAjout('societe', attrs={'class': 'form-control select2bs4', "id": "idClient"}),
    )

    class Meta:
        model = Client
        fields = ['societe', 'nom', 'telephone','adresse','email','matricule','pourcentage','detteMaximale']
        widgets = {
            'nom': forms.TextInput(attrs={'class': 'form-control'}),
            'telephone': forms.NumberInput(attrs={'class': 'form-control'}),
            'adresse': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'matricule': forms.TextInput(attrs={'class': 'form-control'}),
            'pourcentage': forms.NumberInput(attrs={'class': 'form-control'}),
            'detteMaximale': forms.NumberInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['societe'].queryset = Societe.objects.all()




# Formulaire pour le modèle Depense
class societeForm(forms.ModelForm):
    class Meta:
        model = Societe
        fields = ['nom','adresse', 'telephone']
        widgets = {
            'nom': forms.TextInput(attrs={'class': 'form-control'}),
            'adresse': forms.TextInput(attrs={'class': 'form-control'}),
            'telephone': forms.NumberInput(attrs={'class': 'form-control'}),
        }





class VersementFournisseurForm(forms.ModelForm):
    fournisseur = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Fournisseur.objects.none(),
        widget=SelectAjout('fournisseur', attrs={'class': 'form-control select2bs4', "id":"idFournisseur"}),
    )

    class Meta:
        model = VersementFournisseur
        fields = ['fournisseur', 'montant', 'date', 'typePayement']
        widgets = {
            'montant': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date', 'id':'idDate'}),
            'typePayement': forms.Select(attrs={'class': 'form-control select2bs4', 'id': 'idTypePayement'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fournisseur'].queryset = Fournisseur.objects.all()




class DetteFournisseurForm(forms.ModelForm):
    fournisseur = forms.ModelChoiceField(
        # queryset vide au niveau classe : évalué au chargement du module, donc
        # hors contexte de requête (le tenant courant n'est pas encore connu).
        # Le vrai queryset (tenant-scopé) est assigné dans __init__, à chaque
        # instanciation du formulaire pendant une requête.
        queryset=Fournisseur.objects.none(),
        widget=SelectAjout('fournisseur', attrs={'class': 'form-control select2bs4', "id":"idFournisseur"}),
    )

    class Meta:
        model = DetteFournisseur
        fields = ['fournisseur', 'montant', 'date']
        widgets = {
            'montant': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDate'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fournisseur'].queryset = Fournisseur.objects.all()





# Formulaire pour le modèle versement gerant
class VersementGerantForm(forms.ModelForm):
    class Meta:
        model = VersementGerant
        fields = ['user', 'montant', 'date', 'commentaire']
        widgets = {
            'commentaire': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 200}),
            'user': forms.Select(attrs={'class': 'form-control select2bs4', "id":"idUser"}),
            'montant': forms.NumberInput(attrs={'class': 'form-control'}),
            'date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date','id':'idDate'}),
        }

    def __init__(self, *args, utilisateurs=None, **kwargs):
        # CustomUser n'est pas filtré par entreprise : sans ce queryset, la
        # liste « Agent » proposerait les comptes de toutes les entreprises.
        # Les vues passent utilisateurs_de_entreprise(request) ; à défaut,
        # liste vide (jamais tous les comptes).
        super().__init__(*args, **kwargs)
        self.fields['user'].queryset = (
            utilisateurs if utilisateurs is not None else self.fields['user'].queryset.none()
        ).order_by('first_name', 'last_name', 'username')





# charger un fichier excel
CHOIX_TABLES = [
    ("societe", "Société"),
    ("client", "Client"),
    ("produit", "Produit"),
]

class UploadFileForm(forms.Form):
    table = forms.ChoiceField(choices=CHOIX_TABLES, label="Table de destination")
    fichier = forms.FileField(label="Choisir un fichier Excel")