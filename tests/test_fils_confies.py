# -*- coding: utf-8 -*-
"""Fils encore vivants confiés à Qt quand leur propriétaire disparaît (NAV-07).

Un `QThread` relâché par Python entre `start()` et l'entrée dans `run()`, ou
entre la sortie de `run()` et sa fin réelle, fait écrire à Qt « QThread:
Destroyed while thread is still running » et interrompt le processus, sans
trame Python au rapport. Reproduit hors QGIS le 2026-11-27 avec l'interpréteur
et le Qt de QGIS 3.44.11 : c'est la signature de l'abandon du 2026-11-13.

Deux familles de cas :

1. `confier_a_qt()` exécutée avec des bouchons : un fil en cours prend
   l'application pour parent, ses signaux vers le propriétaire sont rompus,
   sa fin est branchée sur `deleteLater()` et ses signaux sont rouverts ; un
   fil terminé est simplement relâché ; la liste est vidée.
2. Les quatre endroits où un propriétaire disparaît avec des fils vivants le
   font passer par `confier_a_qt()` : fermeture de la session (fils gardés de
   côté et calcul des géométries), réouverture, fermeture de la fenêtre de
   rehaussement, et son remplacement.

Usage :
    python tests/test_fils_confies.py [chemin/vers/src]

Sans argument, les modules testés sont ceux de `src/`, résolus depuis la racine
du dépôt. Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")


def lire_arbre(chemin):
    return ast.parse(io.open(chemin, encoding="utf-8").read())


def methode(arbre, classe, nom):
    cls = next(
        n for n in ast.walk(arbre) if isinstance(n, ast.ClassDef) and n.name == classe
    )
    trouvee = next(
        (n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == nom),
        None,
    )
    assert trouvee is not None, "%s.%s introuvable" % (classe, nom)
    return trouvee


def appels(noeud):
    """Noms appelés dans le nœud, dans l'ordre du source."""
    trouves = []
    for n in ast.walk(noeud):
        if isinstance(n, ast.Call):
            f = n.func
            nom = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if nom:
                trouves.append((n.lineno, n.col_offset, nom))
    return [nom for _, _, nom in sorted(trouves)]


class Journal:
    def __getattr__(self, _nom):
        return lambda *args, **kwargs: None


class Signal:
    def __init__(self, nom, trace, branche=True):
        self.nom, self.trace, self.branche = nom, trace, branche

    def disconnect(self):
        self.trace.append("rupture %s" % self.nom)
        if not self.branche:
            raise TypeError("aucun récepteur")

    def connect(self, recepteur):
        self.trace.append("branchement %s -> %s" % (self.nom, recepteur.__name__))


class Fil:
    def __init__(self, enCours, branche=True):
        self.trace = []
        self.enCours = enCours
        self.parent = None
        self.newImage = Signal("newImage", self.trace, branche)
        self.finished = Signal("finished", self.trace, branche)

    def isRunning(self):
        return self.enCours

    def setParent(self, parent):
        self.trace.append("parent")
        self.parent = parent

    def deleteLater(self):
        pass

    def blockSignals(self, bloque):
        self.trace.append("signaux %s" % ("coupés" if bloque else "rouverts"))


APPLICATION = object()


def charger_confier(dossier_source):
    """confier_a_qt() isolée de son module, avec ses dépendances en bouchons."""
    arbre = lire_arbre(os.path.join(dossier_source, "filsQt.py"))
    corps = [
        n
        for n in arbre.body
        if (isinstance(n, ast.FunctionDef) and n.name == "confier_a_qt")
        or (
            isinstance(n, ast.Assign)
            and any(
                getattr(c, "id", "") == "SIGNAUX_VERS_PROPRIETAIRE" for c in n.targets
            )
        )
    ]
    espace = {
        "QCoreApplication": type(
            "Application", (), {"instance": staticmethod(lambda: APPLICATION)}
        ),
        "_journal": Journal(),
    }
    exec(compile(ast.Module(body=corps, type_ignores=[]), "filsQt.py", "exec"), espace)
    return espace["confier_a_qt"]


def verifier(libelle, echecs, controle):
    try:
        controle()
    except AssertionError as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-56s %s" % (libelle, erreur))
    except Exception as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-56s %s : %s" % (libelle, type(erreur).__name__, erreur))
    else:
        print("OK     %-56s" % libelle)


def executer(dossier_source):
    echecs = []
    chemin_app = os.path.join(dossier_source, "stereoPhoto.py")
    chemin_rehaussement = os.path.join(dossier_source, "enhanceManager.py")

    def fil_en_cours_confie():
        confier = charger_confier(dossier_source)
        enCours, termine = Fil(True), Fil(False)
        sansRecepteur = Fil(True, branche=False)
        fils = [enCours, None, termine, sansRecepteur]
        assert confier(fils) == 2, "deux fils en cours à confier"
        assert fils == [], "la liste n'est pas vidée : %r" % fils

        for fil in (enCours, sansRecepteur):
            assert fil.parent is APPLICATION, "le fil n'a pas l'application pour parent"
            t = fil.trace
            assert "rupture newImage" in t and "rupture finished" in t, (
                "signaux vers le propriétaire non rompus : %r" % t
            )
            assert "branchement finished -> deleteLater" in t, (
                "la fin du fil n'est pas branchée sur deleteLater() : %r" % t
            )
            assert t.index("rupture finished") < t.index(
                "branchement finished -> deleteLater"
            ), "deleteLater() branché puis rompu avec le reste : %r" % t
            assert t[-1] == "signaux rouverts", (
                "signaux laissés coupés : finished n'atteindrait pas deleteLater() "
                ": %r" % t
            )
        assert termine.trace == [] and termine.parent is None, (
            "un fil terminé n'a rien à confier : %r" % termine.trace
        )

    verifier(
        "confier_a_qt() : fils en cours confiés, terminés relâchés",
        echecs,
        fil_en_cours_confie,
    )

    def fermeture_de_session():
        noms = appels(
            methode(lire_arbre(chemin_app), "stereoPhoto", "closeAllSideWindows")
        )
        assert "confier_a_qt" in noms, (
            "closeAllSideWindows() abandonne les fils gardés de côté avec l'instance"
        )
        assert noms.index("confier_a_qt") > noms.index("removeCurrentScene"), (
            "les fils sont confiés avant l'arrêt des fils de la paire courante"
        )
        assert "stop" in noms and noms.index("stop") < noms.index("confier_a_qt"), (
            "le calcul des géométries n'est pas arrêté avant d'être confié"
        )
        source = ast.unparse(
            methode(lire_arbre(chemin_app), "stereoPhoto", "closeAllSideWindows")
        )
        assert "tPolygon" in source and "threadsEnArret" in source, (
            "le calcul des géométries ou les fils gardés ne sont pas confiés"
        )

    verifier(
        "Fermeture de session : fils gardés et géométries confiés",
        echecs,
        fermeture_de_session,
    )

    def reouverture():
        init = methode(lire_arbre(chemin_app), "stereoPhoto", "initGlobalParam")
        rang_confie = next(
            (
                n.lineno
                for n in ast.walk(init)
                if isinstance(n, ast.Call)
                and getattr(n.func, "id", "") == "confier_a_qt"
            ),
            None,
        )
        rang_vide = next(
            n.lineno
            for n in ast.walk(init)
            if isinstance(n, ast.Assign)
            and ast.unparse(n.targets[0]) == "self.threadsEnArret"
        )
        assert rang_confie is not None and rang_confie < rang_vide, (
            "initGlobalParam() remet la liste à zéro sans confier ses fils"
        )

    verifier("Réouverture : liste confiée avant d'être vidée", echecs, reouverture)

    def rehaussement():
        arbre = lire_arbre(chemin_rehaussement)
        noms = appels(methode(arbre, "enhanceManager", "cancelEnhance"))
        assert "confier_a_qt" in noms and noms.index("confier_a_qt") > noms.index(
            "removeCurrentScene"
        ), "la fenêtre de rehaussement se ferme en abandonnant ses fils gardés"

        noms = appels(methode(lire_arbre(chemin_app), "stereoPhoto", "enhanceClick"))
        assert "cancelEnhance" in noms and noms.index("cancelEnhance") < noms.index(
            "enhanceManager"
        ), "la fenêtre de rehaussement est remplacée sans arrêter ses fils"

    verifier(
        "Rehaussement : fermée ou remplacée, ses fils confiés",
        echecs,
        rehaussement,
    )

    return echecs


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    print("Modules testés : %s\n" % source)
    problemes = executer(source)
    if problemes:
        print("\n%d scénario(s) en échec." % len(problemes))
        sys.exit(1)
    print("\nAucun fil vivant n'est abandonné avec son propriétaire.")
