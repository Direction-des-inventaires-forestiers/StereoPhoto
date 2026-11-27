# -*- coding: utf-8 -*-
"""Test du confinement du curseur au canevas (#60, D-31 et D-33).

En curseur libre, le curseur quittait le canevas : il glissait vers la fenêtre
des vues photo ou hors de QGIS, la navigation cessait de répondre, et la croix
sautait au point de retour. Il est maintenant borné au canevas tant que la
navigation répond, et la bande de marge fait défiler la carte et les vues quand
il y bute. Au passage en curseur libre, le canevas est recentré sur les vues et
le curseur amené sous la croix, pour que le bord des vues et la bande du
canevas soient atteints ensemble.

Quatre familles de cas :

1. `rectPhysique()` : conversion des coordonnées logiques de Qt en pixels
   physiques, avec et sans mise à l'échelle de l'affichage, sur l'écran
   principal et sur un écran secondaire.
2. `conditionsConfinement()` : le curseur n'est retenu que si la navigation
   répond et que QGIS a la main, jamais sous un dialogue modal ni quand une
   autre fenêtre est active. Depuis D-33, il l'est dans les deux modes : en
   curseur centré, il se perdait dans QGIS sur un geste rapide, le recentrage
   ne venant qu'après coup. En curseur centré, seulement si le piège à souris
   agit.
3. `majConfinement()` et `retenirCurseur()` : le rectangle n'est envoyé au
   système que s'il a changé, le confinement n'est levé que s'il a été posé
   ici, et le repli ramène le curseur au bord du canevas.
4. Les gardes permanentes, par analyse syntaxique : levée du confinement à la
   désactivation de l'outil et au déchargement de l'extension, réalignement du
   canevas et du curseur au passage en curseur libre.

Les méthodes sont extraites du fichier source par analyse syntaxique, puis
exécutées avec des bouchons. Ni Qt ni QGIS ne sont importés.

Usage :
    python tests/test_confinement_curseur.py [chemin/vers/src]

Sans argument, les modules testés sont ceux de `src/`, résolus depuis la racine
du dépôt. Sortie 0 si tout passe, 1 sinon.
"""

import ast
import importlib.util
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")


def lire_arbre(chemin):
    return ast.parse(io.open(chemin, encoding="utf-8").read())


def methodes_de(chemin, classe_visee):
    for noeud in ast.walk(lire_arbre(chemin)):
        if isinstance(noeud, ast.ClassDef) and noeud.name == classe_visee:
            return {n.name: n for n in noeud.body if isinstance(n, ast.FunctionDef)}
    raise AssertionError("classe %s introuvable dans %s" % (classe_visee, chemin))


def extraire_methodes(chemin, classe_visee, methodes_visees, espace):
    corps = methodes_de(chemin, classe_visee)
    manquantes = set(methodes_visees) - set(corps)
    if manquantes:
        raise AssertionError(
            "méthode(s) %s introuvable(s)" % ", ".join(sorted(manquantes))
        )
    module = ast.Module(body=[corps[n] for n in methodes_visees], type_ignores=[])
    exec(compile(module, "<extrait>", "exec"), espace)
    return {nom: espace[nom] for nom in methodes_visees}


def appels(noeud):
    noms = set()
    for sous in ast.walk(noeud):
        if isinstance(sous, ast.Call) and isinstance(sous.func, ast.Attribute):
            noms.add(sous.func.attr)
    return noms


def charger_module(chemin):
    spec = importlib.util.spec_from_file_location("confinementCurseur", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def noter(echecs, libelle, verification):
    try:
        verification()
    except AssertionError as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-52s %s" % (libelle, erreur))
    else:
        print("OK     %-52s" % libelle)


# --- Bouchons ---------------------------------------------------------------


class Point:
    def __init__(self, x, y):
        self._x, self._y = x, y

    def x(self):
        return self._x

    def y(self):
        return self._y


class Rect:
    def __init__(self, gauche, haut, droite, bas):
        self._g, self._h, self._d, self._b = gauche, haut, droite, bas

    def left(self):
        return self._g

    def top(self):
        return self._h

    def right(self):
        return self._d

    def bottom(self):
        return self._b


class Viewport:
    def __init__(self):
        self.origine = (100, 200)

    def rect(self):
        return Rect(0, 0, 999, 599)

    def mapToGlobal(self, point):
        return Point(point.x() + self.origine[0], point.y() + self.origine[1])


class Fenetre:
    pass


class Canevas:
    def __init__(self):
        self.fenetre = Fenetre()
        self.vue = Viewport()

    def window(self):
        return self.fenetre

    def viewport(self):
        return self.vue


class Application:
    """Remplace qApp : état de l'application, dialogue modal, fenêtre active."""

    ApplicationActive = "actif"

    def __init__(self, fenetreActive):
        self.etat = "actif"
        self.modal = None
        self.active = fenetreActive

    def applicationState(self):
        return self.etat

    def activeModalWidget(self):
        return self.modal

    def activeWindow(self):
        return self.active


class Systeme:
    """Remplace confinementCurseur : relève les appels au système."""

    def __init__(self, reussit=True):
        self.reussit = reussit
        self.appels = []

    def confiner(self, *rect):
        self.appels.append(("confiner", rect))
        return self.reussit

    def liberer(self):
        self.appels.append(("liberer",))


class Curseur:
    deplacements = []

    @classmethod
    def setPos(cls, point):
        cls.deplacements.append((point.x(), point.y()))


class Outil:
    def __init__(self, rect=(0, 0, 1000, 600)):
        self.canvas = Canevas()
        self.navigationActive = True
        self.curseurLibre = True
        # Zone sûre du piège à souris : utilisable par défaut.
        self.safeRect = object()
        self.confinementPose = False
        self.rectConfine = None
        self.lastMousePos = None
        self.rect = rect

    def rectConfinementPhysique(self):
        return self.rect


def preparer(chemin_outil, systeme, application):
    espace = {
        "qApp": application,
        "Qt": Application,
        "confinementCurseur": systeme,
        "QPoint": Point,
        "QCursor": Curseur,
    }
    methodes = extraire_methodes(
        chemin_outil,
        "navigationMapTool",
        ("conditionsConfinement", "majConfinement", "retenirCurseur"),
        espace,
    )
    for nom, fonction in methodes.items():
        setattr(Outil, nom, fonction)


# --- 1. Conversion ----------------------------------------------------------


def cas_conversion(module):
    echecs = []
    conversion = module.rectPhysique

    for libelle, args, attendu in (
        (
            "écran à 100 % : rectangle inchangé",
            (100, 200, 1000, 600, (0, 0), 1.0),
            (100, 200, 1100, 800),
        ),
        (
            "écran principal à 150 % : tout mis à l'échelle",
            (100, 200, 1000, 600, (0, 0), 1.5),
            (150, 300, 1650, 1200),
        ),
        (
            "écran secondaire à 125 % : origine conservée",
            (2020, 100, 800, 400, (1920, 0), 1.25),
            (2045, 125, 3045, 625),
        ),
    ):

        def verifier(args=args, attendu=attendu):
            obtenu = conversion(*args)
            assert obtenu == attendu, "attendu %s, obtenu %s" % (attendu, obtenu)

        noter(echecs, libelle, verifier)

    def verifier_vide():
        assert module.confiner(10, 10, 10, 50) is False, "rectangle vide accepté"

    noter(echecs, "rectangle vide : aucun confinement", verifier_vide)
    return echecs


# --- 2. Conditions ----------------------------------------------------------


def cas_conditions(chemin_outil):
    echecs = []

    def verifier_cas(modifier, attendu):
        outil = Outil()
        application = Application(outil.canvas.window())
        preparer(chemin_outil, Systeme(), application)
        modifier(outil, application)
        obtenu = outil.conditionsConfinement()
        assert obtenu is attendu, "attendu %s, obtenu %s" % (attendu, obtenu)

    for libelle, modifier, attendu in (
        ("curseur libre, QGIS actif : curseur retenu", lambda o, a: None, True),
        (
            "curseur centré, piège actif : curseur retenu (D-33)",
            lambda o, a: setattr(o, "curseurLibre", False),
            True,
        ),
        (
            "curseur centré, piège levé : pas de confinement",
            lambda o, a: (
                setattr(o, "curseurLibre", False),
                setattr(o, "safeRect", None),
            ),
            False,
        ),
        (
            "outil désactivé : pas de confinement",
            lambda o, a: setattr(o, "navigationActive", False),
            False,
        ),
        (
            "dialogue modal ouvert : curseur relâché",
            lambda o, a: setattr(a, "modal", object()),
            False,
        ),
        (
            "fenêtre des vues active : curseur relâché",
            lambda o, a: setattr(a, "active", Fenetre()),
            False,
        ),
        (
            "autre application active : curseur relâché",
            lambda o, a: setattr(a, "etat", "inactif"),
            False,
        ),
    ):
        noter(
            echecs,
            libelle,
            lambda modifier=modifier, attendu=attendu: verifier_cas(modifier, attendu),
        )

    return echecs


# --- 3. Pose, levée et repli ------------------------------------------------


def cas_pose(chemin_outil):
    echecs = []

    def verifier_pose():
        outil = Outil()
        systeme = Systeme()
        application = Application(outil.canvas.window())
        preparer(chemin_outil, systeme, application)

        outil.majConfinement()
        outil.majConfinement()
        assert systeme.appels == [("confiner", (0, 0, 1000, 600))], (
            "appels : %s" % systeme.appels
        )
        assert outil.confinementPose, "confinement non retenu"

        outil.rect = (0, 0, 800, 600)
        outil.majConfinement()
        assert systeme.appels[-1] == ("confiner", (0, 0, 800, 600)), (
            "rectangle changé non renvoyé"
        )

        application.modal = object()
        outil.majConfinement()
        assert systeme.appels[-1] == ("liberer",), "confinement non levé"
        assert not outil.confinementPose and outil.rectConfine is None

    noter(echecs, "posé une fois, ajusté, levé sous un dialogue", verifier_pose)

    def verifier_rien_a_lever():
        outil = Outil()
        outil.navigationActive = False
        systeme = Systeme()
        preparer(chemin_outil, systeme, Application(outil.canvas.window()))
        outil.majConfinement()
        assert not systeme.appels, "levée d'un confinement jamais posé"

    noter(echecs, "rien n'est levé qui n'a été posé ici", verifier_rien_a_lever)

    def verifier_repli():
        outil = Outil()
        systeme = Systeme(reussit=False)
        preparer(chemin_outil, systeme, Application(outil.canvas.window()))
        outil.majConfinement()
        assert not outil.confinementPose, "échec du système pris pour un succès"

        Curseur.deplacements = []
        outil.lastMousePos = Point(1012, -4)
        outil.retenirCurseur()
        # Borné à (999, 0) dans le canevas, origine globale (100, 200).
        assert Curseur.deplacements == [(1099, 200)], (
            "curseur ramené en %s" % Curseur.deplacements
        )

    noter(echecs, "repli : curseur ramené au bord du canevas", verifier_repli)

    def verifier_sans_repli():
        outil = Outil()
        preparer(chemin_outil, Systeme(), Application(outil.canvas.window()))
        outil.majConfinement()
        Curseur.deplacements = []
        outil.lastMousePos = Point(1012, -4)
        outil.retenirCurseur()
        assert not Curseur.deplacements, "curseur déplacé malgré le confinement"

    noter(echecs, "confinement posé : aucun repli", verifier_sans_repli)
    return echecs


# --- 4. Gardes permanentes --------------------------------------------------


def cas_gardes(chemin_outil, chemin_app):
    echecs = []
    outil = methodes_de(chemin_outil, "navigationMapTool")
    app = methodes_de(chemin_app, "stereoPhoto")

    def verifier_desactivation():
        corps = outil["deactivateMapTool"]
        assert "majConfinement" in appels(corps), "confinement non revu"
        assert "debrancherConfinement" in appels(corps), "signaux non rompus"
        affectations = [
            n
            for n in ast.walk(corps)
            if isinstance(n, ast.Assign)
            and any(
                isinstance(c, ast.Attribute) and c.attr == "navigationActive"
                for c in n.targets
            )
            and isinstance(n.value, ast.Constant)
            and n.value.value is False
        ]
        assert affectations, "navigationActive n'est pas remis à False"
        appel = next(
            n
            for n in ast.walk(corps)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "majConfinement"
        )
        assert affectations[0].lineno < appel.lineno, (
            "le confinement est revu avant que l'outil se dise inactif"
        )

    noter(echecs, "désactivation : confinement levé", verifier_desactivation)

    def verifier_activation():
        noms = appels(outil["activateMapTool"])
        for attendu in ("debrancherConfinement", "connect", "majConfinement"):
            assert attendu in noms, "%s() absent de activateMapTool()" % attendu

    noter(echecs, "activation : confinement posé et suivi", verifier_activation)

    def verifier_dechargement():
        assert "liberer" in appels(app["unload"]), "unload() ne lève pas le confinement"

    noter(echecs, "déchargement : confinement levé", verifier_dechargement)

    def verifier_bascule():
        noms = appels(app["basculerCurseurLibre"])
        for attendu in ("setExtent2Canvas", "ramenerCurseurAuCentre", "majConfinement"):
            assert attendu in noms, "%s() absent de la bascule" % attendu

    noter(echecs, "bascule : canevas réaligné, curseur sous la croix", verifier_bascule)
    return echecs


def executer(dossier_source):
    chemin_outil = os.path.join(dossier_source, "navigationQgsMapTool.py")
    chemin_app = os.path.join(dossier_source, "stereoPhoto.py")
    module = charger_module(os.path.join(dossier_source, "confinementCurseur.py"))

    echecs = cas_conversion(module)
    echecs += cas_conditions(chemin_outil)
    echecs += cas_pose(chemin_outil)
    echecs += cas_gardes(chemin_outil, chemin_app)
    return echecs


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    print("Modules testés : %s\n" % source)
    problemes = executer(source)
    if problemes:
        print("\n%d scénario(s) en échec." % len(problemes))
        sys.exit(1)
    print("\nLe curseur libre reste dans le canevas tant que la navigation répond.")
