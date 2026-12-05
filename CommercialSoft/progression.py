"""Suivi d'avancement des imports / exports longs.

Le traitement écrit son état dans un petit fichier JSON
(IMPORT_TEMP_DIR/wcs_progress_<jeton>.json), en dehors de toute transaction
de base de données : une autre requête (la page qui interroge
/commerce/progression/<jeton>/) peut donc le lire pendant que l'import
tourne. Le jeton (32 caractères hexadécimaux) est créé par la page au clic.

Sans jeton, toutes les méthodes ne font rien.
"""
import json
import os
import re
import time

from django.conf import settings

INTERVALLE = 0.4  # secondes minimum entre deux écritures


def chemin(jeton):
    if not jeton or not re.fullmatch(r'[0-9a-f]{32}', jeton):
        return None
    return os.path.join(settings.IMPORT_TEMP_DIR, f"wcs_progress_{jeton}.json")


def lire(jeton):
    fichier = chemin(jeton)
    if fichier is None:
        return None
    try:
        with open(fichier, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class Progression:
    def __init__(self, jeton, nb_etapes=None):
        self.fichier = chemin(jeton)
        self.nb_etapes = nb_etapes
        self.numero = 0
        self.libelle = ''
        self.fait = 0
        self.total = None
        self._derniere = 0.0

    @classmethod
    def depuis_requete(cls, request, nb_etapes=None):
        return cls(request.POST.get('progression') or request.GET.get('progression'), nb_etapes)

    def _ecrire(self, etat='en_cours', message=None, forcer=False):
        if self.fichier is None:
            return
        maintenant = time.monotonic()
        if not forcer and maintenant - self._derniere < INTERVALLE:
            return
        self._derniere = maintenant
        donnees = {
            'etat': etat, 'etape': self.libelle, 'numero': self.numero, 'nb_etapes': self.nb_etapes,
            'fait': self.fait, 'total': self.total, 'message': message,
        }
        try:
            os.makedirs(os.path.dirname(self.fichier), exist_ok=True)
            temporaire = self.fichier + '.tmp'
            with open(temporaire, 'w', encoding='utf-8') as f:
                json.dump(donnees, f)
            os.replace(temporaire, self.fichier)
        except OSError:
            pass  # la progression n'est qu'une aide : ne jamais faire échouer l'import

    def etape(self, libelle, total=None):
        """Passe à l'étape suivante (total = nombre d'éléments, si connu)."""
        self.numero += 1
        self.libelle = libelle
        self.fait = 0
        self.total = total
        self._ecrire(forcer=True)

    def avancer(self, fait=None, total=None):
        self.fait = self.fait + 1 if fait is None else fait
        if total is not None:
            self.total = total
        # Fin d'étape toujours publiée (sinon limitée à une écriture / INTERVALLE)
        self._ecrire(forcer=self.total is not None and self.fait >= self.total)

    def suivre(self, elements, libelle):
        """Itère sur `elements` (liste) en publiant l'avancement de l'étape."""
        elements = list(elements)
        self.etape(libelle, len(elements))
        for i, element in enumerate(elements, start=1):
            yield element
            self.avancer(i)

    def terminer(self, message="Terminé"):
        self.libelle = message
        self._ecrire('termine', message, forcer=True)

    def echouer(self, message):
        self._ecrire('erreur', message, forcer=True)


class ListeSuivie(list):
    """Liste qui publie l'avancement quand on la parcourt (étape = libellé)."""

    def __init__(self, elements, progression, libelle):
        super().__init__(elements)
        self._progression = progression
        self._libelle = libelle

    def __iter__(self):
        if not self._progression or not len(self):
            yield from super().__iter__()
            return
        self._progression.etape(self._libelle, len(self))
        for i, element in enumerate(super().__iter__(), start=1):
            yield element
            self._progression.avancer(i)
