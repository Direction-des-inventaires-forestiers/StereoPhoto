# -*- coding: utf-8 -*-
"""Drapeau de chargement d'une paire abaissé même quand le chargement échoue.

`loadNewPair()` lève `isLoadingPair` le temps du chargement. Le mouvement de
la souris, la roulette, le suivi du canevas hors synchronisation et le choix
du modèle après ce suivi sortent tous sans rien faire tant qu'il est levé.
Une exception au milieu du chargement (un `.par` ou un `.tif` manquant, par
exemple) le laissait levé : la navigation restait figée, sans message, jusqu'à
la fermeture de la session.

`loadNewPair()` est extraite du fichier source par analyse syntaxique, puis
exécutée avec des bouchons : la première étape du chargement lève, et le
contrôle porte sur le drapeau, la trace au journal et l'exception, qui doit
remonter à QGIS pour que l'utilisateur la voie.

Usage :
    python tests/test_chargement_paire.py [chemin/vers/src]

Sans argument, les modules testés sont ceux de `src/`, résolus depuis la racine
du dépôt. Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")


def extraire_methode(chemin, classe_visee, methode_visee, espace):
    """Retourne une méthode d'une classe, isolée de son module."""
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    classe = next(
        n
        for n in ast.walk(arbre)
        if isinstance(n, ast.ClassDef) and n.name == classe_visee
    )
    corps = [
        n
        for n in classe.body
        if isinstance(n, ast.FunctionDef) and n.name == methode_visee
    ]
    if not corps:
        raise AssertionError("méthode %s introuvable" % methode_visee)
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return espace[methode_visee]


class JournalBouchon:
    def __init__(self):
        self.messages = []

    def exception(self, gabarit, *args):
        self.messages.append(("exception", gabarit % args))

    def __getattr__(self, nom):
        if nom in ("debug", "info", "warning", "error"):
            return lambda gabarit, *args: self.messages.append((nom, gabarit % args))
        raise AttributeError(nom)


class FichierAbsent(Exception):
    pass


class ApplicationBouchon:
    """Application dont la première étape du chargement lève."""

    def __init__(self):
        self.journal = JournalBouchon()
        self.isLoadingPair = False
        self.leftParID = "q16034_005_rgb"
        self.rightParID = "q16034_006_rgb"
        self.currentLeftTIF = "q16034_005_rgb.tif"
        self.currentRightTIF = "q16034_006_rgb.tif"
        self.drapeauPendant = None

    def removeCurrentScene(self, conserver=()):
        self.drapeauPendant = self.isLoadingPair
        raise FichierAbsent("q16034_006_rgb.par introuvable")


def verifier(libelle, echecs, controle):
    try:
        controle()
    except AssertionError as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-52s %s" % (libelle, erreur))
    except Exception as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-52s %s : %s" % (libelle, type(erreur).__name__, erreur))
    else:
        print("OK     %-52s" % libelle)


def executer(dossier_source):
    chemin_app = os.path.join(dossier_source, "stereoPhoto.py")
    echecs = []

    def drapeau_abaisse_apres_echec():
        charger = extraire_methode(
            chemin_app, "stereoPhoto", "loadNewPair", {"__builtins__": __builtins__}
        )
        app = ApplicationBouchon()
        remontee = None
        try:
            charger(app)
        except FichierAbsent as erreur:
            remontee = erreur

        assert app.drapeauPendant is True, (
            "le drapeau n'est pas levé pendant le chargement"
        )
        assert remontee is not None, (
            "l'exception du chargement doit remonter à QGIS, pas être avalée"
        )
        assert app.isLoadingPair is False, (
            "drapeau resté levé après l'échec : la navigation reste figée"
        )
        traces = [m for n, m in app.journal.messages if n == "exception"]
        assert len(traces) == 1 and "q16034_005_rgb" in traces[0], (
            "l'échec doit laisser une trace nommant la paire : %r"
            % (app.journal.messages,)
        )

    verifier(
        "Chargement en échec : drapeau abaissé, trace, exception",
        echecs,
        drapeau_abaisse_apres_echec,
    )

    return echecs


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    print("Modules testés : %s\n" % source)
    problemes = executer(source)
    if problemes:
        print("\n%d scénario(s) en échec." % len(problemes))
        sys.exit(1)
    print("\nUn chargement en échec ne fige plus la navigation.")
