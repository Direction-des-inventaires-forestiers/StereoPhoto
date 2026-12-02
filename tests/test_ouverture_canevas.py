# -*- coding: utf-8 -*-
"""Test de l'ouverture de la navigation sur la position du canevas.

L'ouverture reprenait la paire et la position enregistrées à la fermeture
précédente : le photo-interprète qui venait de se placer sur ses entités dans
QGIS se retrouvait ailleurs, à 13 km le 2026-11-19. `ouvrirSurCanevas()`
choisit maintenant la paire sous le centre du canevas, par la recherche du
bouton « Trouver la paire avec QGIS », et ne garde la position enregistrée
qu'en repli.

Deux familles de cas :

1. `ouvrirSurCanevas()` : le centre du canevas est retenu quand une paire est
   assez proche, et le repli joue sur un canevas trop large ou loin des
   photos, sans rien changer à la paire enregistrée.
2. Garde permanente, par analyse syntaxique : `createGraphicsWindows()` choisit
   la paire avant de lever `enableShow`, faute de quoi
   `chargerPaireAPosition()` chargerait la paire une première fois, et
   l'ouverture une seconde.

Usage :
    python tests/test_ouverture_canevas.py [chemin/vers/src]

Sans argument, le module testé est `src/stereoPhoto.py`, résolu depuis la
racine du dépôt. Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")

DISTANCE_MAX_M = 7500


def methodes_stereo(chemin):
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.ClassDef) and noeud.name == "stereoPhoto":
            return {n.name: n for n in noeud.body if isinstance(n, ast.FunctionDef)}
    raise AssertionError("classe stereoPhoto introuvable")


def noter(echecs, libelle, verification):
    try:
        verification()
    except AssertionError as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-52s %s" % (libelle, erreur))
    else:
        print("OK     %-52s" % libelle)


class Point:
    def __init__(self, x, y):
        self._x, self._y = x, y

    def x(self):
        return self._x

    def y(self):
        return self._y


class Etendue:
    def __init__(self, cx, cy, largeur, hauteur):
        self.cx, self.cy, self.l, self.h = cx, cy, largeur, hauteur

    def width(self):
        return self.l

    def height(self):
        return self.h

    def center(self):
        return Point(self.cx, self.cy)


class Canevas:
    def __init__(self, etendue):
        self.etendue = etendue

    def extent(self):
        return self.etendue


class Journal:
    def __init__(self):
        self.messages = []

    def info(self, gabarit, *args):
        self.messages.append(gabarit % args if args else gabarit)


class Application:
    def __init__(self, etendue, pairePresente):
        self.canvas = Canevas(etendue)
        self.journal = Journal()
        self.leftParID = "q16033_267_rgb"  # paire enregistrée
        self.pairePresente = pairePresente
        self.recherches = []

    def chargerPaireAPosition(self, coord):
        self.recherches.append(coord)
        if self.pairePresente:
            self.leftParID = "q16033_053_rgb"
            return True
        return False


def cas_ouverture(chemin_app):
    echecs = []
    corps = methodes_stereo(chemin_app)["ouvrirSurCanevas"]
    espace = {"RECHERCHE_PAIRE_DISTANCE_MAX_M": DISTANCE_MAX_M}
    exec(
        compile(ast.Module(body=[corps], type_ignores=[]), "<extrait>", "exec"), espace
    )
    ouvrir = espace["ouvrirSurCanevas"]

    def verifier_canevas():
        app = Application(Etendue(380970.0, 5391740.0, 900.0, 600.0), True)
        assert ouvrir(app) is True, "le canevas n'est pas retenu"
        assert app.recherches == [(380970.0, 5391740.0)], (
            "recherche : %s" % app.recherches
        )
        assert app.leftParID == "q16033_053_rgb", "la paire du canevas n'est pas posée"

    noter(echecs, "canevas sur les photos : ouverture sur le canevas", verifier_canevas)

    def verifier_trop_large():
        app = Application(Etendue(380970.0, 5391740.0, 12000.0, 8000.0), True)
        assert ouvrir(app) is False, "un canevas trop large est retenu"
        assert not app.recherches, "recherche lancée sur un canevas trop large"
        assert app.leftParID == "q16033_267_rgb", "la paire enregistrée a changé"

    noter(
        echecs,
        "canevas trop large : repli sur la dernière position",
        verifier_trop_large,
    )

    def verifier_loin():
        app = Application(Etendue(250000.0, 5200000.0, 900.0, 600.0), False)
        assert ouvrir(app) is False, "un canevas loin des photos est retenu"
        assert app.leftParID == "q16033_267_rgb", "la paire enregistrée a changé"
        assert app.journal.messages, "le repli n'est pas consigné"

    noter(echecs, "canevas loin des photos : repli consigné", verifier_loin)
    return echecs


def cas_garde(chemin_app):
    echecs = []
    corps = methodes_stereo(chemin_app)["createGraphicsWindows"]

    def verifier_ordre():
        appel = None
        levee = None
        for noeud in ast.walk(corps):
            if (
                isinstance(noeud, ast.Call)
                and isinstance(noeud.func, ast.Attribute)
                and noeud.func.attr == "ouvrirSurCanevas"
            ):
                appel = noeud.lineno
            if isinstance(noeud, ast.Assign) and any(
                isinstance(c, ast.Attribute) and c.attr == "enableShow"
                for c in noeud.targets
            ):
                if isinstance(noeud.value, ast.Constant) and noeud.value.value is True:
                    levee = noeud.lineno
        assert appel is not None, "createGraphicsWindows() n'ouvre plus sur le canevas"
        assert levee is not None, "enableShow n'est plus levé à l'ouverture"
        assert appel < levee, (
            "la paire est choisie après enableShow : double chargement"
        )

    noter(echecs, "paire choisie avant enableShow", verifier_ordre)
    return echecs


def executer(dossier_source):
    chemin_app = os.path.join(dossier_source, "stereoPhoto.py")
    return cas_ouverture(chemin_app) + cas_garde(chemin_app)


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    print("Module testé : %s\n" % source)
    problemes = executer(source)
    if problemes:
        print("\n%d scénario(s) en échec." % len(problemes))
        sys.exit(1)
    print("\nLa navigation ouvre sur le canevas, et sur la dernière position en repli.")
