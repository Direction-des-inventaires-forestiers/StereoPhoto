# -*- coding: utf-8 -*-
"""Test du retrait du dernier sommet d'un tracé en cours (QST-2026-003).

Une seule touche, deux portées départagées par l'état : pendant un tracé
avec Ajouter ou Découper, l'action Annuler retire le dernier sommet posé ;
hors tracé, elle défait le dernier geste écrit au tampon de la couche (D-20).
Le bouton de la barre suit la même règle que la touche.

Cinq familles de cas :

1. Retrait au milieu d'un tracé : un sommet et un trait figé de moins dans
   chaque vue, le trait courant repart du sommet précédent.
2. Retrait du dernier sommet : le tracé est abandonné.
3. Hors tracé : la pile de la couche est sollicitée, comme avant.
4. État du bouton Annuler : actif pendant un tracé même si la pile est vide.
5. Bande élastique du canevas : reconstruite depuis les sommets du tracé,
   le dernier point suivant la souris.

Les méthodes sont extraites des fichiers sources par analyse syntaxique, puis
exécutées avec des bouchons : ni QGIS ni Qt ne sont requis.

Usage :
    python tests/test_retrait_sommet.py [chemin/vers/src]

Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")


def extraire_methodes(chemin, classe_visee, methodes_visees, espace):
    """Retourne des méthodes d'une classe, isolées de leur module."""
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    classe = next(
        (
            n
            for n in ast.walk(arbre)
            if isinstance(n, ast.ClassDef) and n.name == classe_visee
        ),
        None,
    )
    if classe is None:
        raise AssertionError("classe %s introuvable dans %s" % (classe_visee, chemin))

    corps = [
        n
        for n in classe.body
        if isinstance(n, ast.FunctionDef) and n.name in methodes_visees
    ]
    manquantes = set(methodes_visees) - {n.name for n in corps}
    if manquantes:
        raise AssertionError(
            "méthode(s) %s introuvable(s) dans %s"
            % (", ".join(sorted(manquantes)), classe_visee)
        )
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return {nom: espace[nom] for nom in methodes_visees}


# --- Bouchons -----------------------------------------------------------------


class PointBouchon:
    """Sommet du tracé, ou point d'image : x et y suffisent."""

    def __init__(self, x, y):
        self._x = x
        self._y = y

    def x(self):
        return self._x

    def y(self):
        return self._y

    def __eq__(self, autre):
        return (self._x, self._y) == (autre.x(), autre.y())

    def __repr__(self):
        return "(%s, %s)" % (self._x, self._y)


class LigneBouchon:
    def __init__(self, p1, p2):
        self._p1 = p1
        self._p2 = p2

    def p1(self):
        return self._p1


class TraitBouchon:
    """Trait cyan figé : il garde la ligne qui menait au sommet suivant."""

    def __init__(self, depart, arrivee):
        self._ligne = LigneBouchon(depart, arrivee)

    def line(self):
        return self._ligne


class GroupeBouchon:
    def __init__(self):
        self.retires = []

    def removeFromGroup(self, trait):
        self.retires.append(trait)


class SceneBouchon:
    def __init__(self):
        self.retires = []

    def removeItem(self, trait):
        self.retires.append(trait)


class FenetreBouchon:
    def __init__(self):
        self.drawingLineGroup = GroupeBouchon()
        self.scene = SceneBouchon()


class ActionBouchon:
    def __init__(self):
        self.actif = None

    def setEnabled(self, valeur):
        self.actif = valeur


class PileBouchon:
    def __init__(self, peutAnnuler):
        self.peutAnnuler = peutAnnuler

    def canUndo(self):
        return self.peutAnnuler


class CoucheBouchon:
    def __init__(self, peutAnnuler=False):
        self.pile = PileBouchon(peutAnnuler)

    def isEditable(self):
        return True

    def undoStack(self):
        return self.pile


class EditionVecteurBouchon:
    def __init__(self):
        self.annulations = 0

    def modificationsEnAttente(self, couche):
        return False, 0

    def annulerDernier(self, couche):
        self.annulations += 1
        return True


class JournalBouchon:
    def info(self, *args):
        pass

    def debug(self, *args):
        pass


class OutilCarteBouchon:
    def __init__(self, activateDrawing=True):
        self.activateDrawing = activateDrawing
        self.reconstructions = []
        self.reinitialisations = 0

    def reconstruireTrace(self, sommets):
        self.reconstructions.append(list(sommets))

    def reinitialiserTrace(self):
        self.reinitialisations += 1


METHODES_APPLICATION = (
    "retirerDernierSommet",
    "annulerEdition",
    "annulerTraceEnCours",
    "majEtatActionsEdition",
)


def application(methodes, nombreSommets, peutAnnuler=False):
    """Une application bouchon portant un tracé de `nombreSommets` sommets.

    Les traits figés relient les sommets dans le repère de chaque image :
    le sommet i est au point (10 i, 0) à gauche et (10 i, 5) à droite. Le
    trait courant part du dernier sommet.
    """

    class Application:
        pass

    for nom, fonction in methodes.items():
        setattr(Application, nom, fonction)

    app = Application()
    app.editionVecteur = EditionVecteurBouchon()
    app.journal = JournalBouchon()
    app.vectorLayer = CoucheBouchon(peutAnnuler)
    app.actionAnnulerEdition = ActionBouchon()
    app.actionEnregistrerEdition = ActionBouchon()
    app.graphWindowLeft = FenetreBouchon()
    app.graphWindowRight = FenetreBouchon()
    app.navigMapTool = OutilCarteBouchon()
    app.traitsCourantsRedessines = 0
    app.rafraichissements = 0

    def editCurrentWorkingLine():
        app.traitsCourantsRedessines += 1

    def rafraichirGeometries():
        app.rafraichissements += 1

    app.editCurrentWorkingLine = editCurrentWorkingLine
    app.rafraichirGeometries = rafraichirGeometries

    app.traceEnCours = nombreSommets > 0
    app.list3DPoint = [PointBouchon(10 * i, 100 + i) for i in range(nombreSommets)]
    gauche = [PointBouchon(10 * i, 0) for i in range(nombreSommets)]
    droite = [PointBouchon(10 * i, 5) for i in range(nombreSommets)]
    app.listLeftLineObj = [
        TraitBouchon(gauche[i], gauche[i + 1]) for i in range(nombreSommets - 1)
    ]
    app.listRightLineObj = [
        TraitBouchon(droite[i], droite[i + 1]) for i in range(nombreSommets - 1)
    ]
    app.currentLeftLineObj = object() if nombreSommets else None
    app.currentRightLineObj = object() if nombreSommets else None
    app.startDrawPointLeft = gauche[-1] if gauche else None
    app.startDrawPointRight = droite[-1] if droite else None
    return app


def monter(source):
    chemin_app = os.path.join(source, "stereoPhoto.py")
    espace = {}
    methodes = extraire_methodes(
        chemin_app, "stereoPhoto", METHODES_APPLICATION, espace
    )
    return methodes, espace


def raccorder(espace, app):
    """Les noms de module que les méthodes lisent pointent vers les bouchons."""
    espace["editionVecteur"] = app.editionVecteur


# --- Cas ----------------------------------------------------------------------


def casRetraitAuMilieu(source):
    """Quatre sommets, un retrait : trois sommets, le trait repart du troisième."""
    echecs = []
    methodes, espace = monter(source)
    app = application(methodes, 4)
    raccorder(espace, app)
    traitGauche = app.listLeftLineObj[-1]
    traitDroit = app.listRightLineObj[-1]

    app.annulerEdition()

    if len(app.list3DPoint) != 3:
        echecs.append("%d sommets au lieu de 3" % len(app.list3DPoint))
    if not app.traceEnCours:
        echecs.append("le tracé a été abandonné")
    if len(app.listLeftLineObj) != 2 or len(app.listRightLineObj) != 2:
        echecs.append(
            "traits figés : %d à gauche, %d à droite au lieu de 2"
            % (len(app.listLeftLineObj), len(app.listRightLineObj))
        )
    if app.graphWindowLeft.scene.retires != [traitGauche]:
        echecs.append("le dernier trait figé n'a pas quitté la scène gauche")
    if app.graphWindowRight.drawingLineGroup.retires != [traitDroit]:
        echecs.append("le dernier trait figé n'a pas quitté le groupe droit")
    if app.startDrawPointLeft != PointBouchon(20, 0):
        echecs.append("départ gauche %r au lieu de (20, 0)" % app.startDrawPointLeft)
    if app.startDrawPointRight != PointBouchon(20, 5):
        echecs.append("départ droit %r au lieu de (20, 5)" % app.startDrawPointRight)
    if app.traitsCourantsRedessines != 1:
        echecs.append("le trait courant n'a pas été redessiné")
    if app.navigMapTool.reconstructions != [app.list3DPoint]:
        echecs.append("la bande élastique n'a pas été reconstruite des sommets")
    if app.editionVecteur.annulations:
        echecs.append("la pile de la couche a été sollicitée pendant un tracé")
    return echecs, "un sommet, un trait par vue, départ au sommet précédent"


def casTraitAbsent(source):
    """Deux clics sans mouvement : aucun trait figé, le départ ne change pas."""
    echecs = []
    methodes, espace = monter(source)
    app = application(methodes, 3)
    raccorder(espace, app)
    app.listLeftLineObj[-1] = None
    app.listRightLineObj[-1] = None
    departGauche = app.startDrawPointLeft

    app.annulerEdition()

    if len(app.list3DPoint) != 2:
        echecs.append("%d sommets au lieu de 2" % len(app.list3DPoint))
    if app.startDrawPointLeft is not departGauche:
        echecs.append("le départ gauche a changé alors qu'aucun trait ne menait")
    if app.graphWindowLeft.scene.retires:
        echecs.append("un trait absent a été retiré de la scène")
    return echecs, "départ inchangé, rien retiré de la scène"


def casDernierSommet(source):
    """Un seul sommet : son retrait abandonne le tracé."""
    echecs = []
    methodes, espace = monter(source)
    app = application(methodes, 1)
    raccorder(espace, app)

    app.annulerEdition()

    if app.traceEnCours:
        echecs.append("le tracé reste ouvert sans sommet")
    if app.list3DPoint:
        echecs.append("des sommets subsistent")
    if app.navigMapTool.reinitialisations != 1:
        echecs.append("la bande élastique n'a pas été effacée")
    if app.actionAnnulerEdition.actif is not False:
        echecs.append("le bouton Annuler reste actif sur une pile vide")
    return echecs, "tracé abandonné, bande effacée, bouton grisé"


def casRetraitsSuccessifs(source):
    """Trois retraits sur trois sommets : deux retraits, puis l'abandon."""
    echecs = []
    methodes, espace = monter(source)
    app = application(methodes, 3)
    raccorder(espace, app)

    app.annulerEdition()
    app.annulerEdition()
    if not app.traceEnCours or len(app.list3DPoint) != 1:
        echecs.append(
            "après deux retraits : tracé %s, %d sommet(s)"
            % (app.traceEnCours, len(app.list3DPoint))
        )
    if app.startDrawPointLeft != PointBouchon(0, 0):
        echecs.append("départ gauche %r au lieu de (0, 0)" % app.startDrawPointLeft)
    app.annulerEdition()
    if app.traceEnCours:
        echecs.append("le troisième retrait n'a pas abandonné le tracé")
    if app.editionVecteur.annulations:
        echecs.append("la pile de la couche a été sollicitée")
    return echecs, "retour au premier sommet, puis abandon"


def casHorsTrace(source):
    """Sans tracé, la pile de la couche défait le dernier geste écrit."""
    echecs = []
    methodes, espace = monter(source)
    app = application(methodes, 0, peutAnnuler=True)
    raccorder(espace, app)

    app.annulerEdition()

    if app.editionVecteur.annulations != 1:
        echecs.append("la pile de la couche n'a pas été sollicitée")
    if app.rafraichissements != 1:
        echecs.append("les vues n'ont pas été redessinées après l'annulation")
    if app.navigMapTool.reconstructions:
        echecs.append("la bande élastique a été touchée hors tracé")
    return echecs, "comportement D-20 inchangé"


def casEtatDuBouton(source):
    """Le bouton suit l'état : tracé, pile, ou ni l'un ni l'autre."""
    echecs = []
    methodes, espace = monter(source)
    for nombre, pile, attendu, libelle in (
        (2, False, True, "tracé, pile vide"),
        (0, True, True, "sans tracé, pile non vide"),
        (0, False, False, "sans tracé, pile vide"),
    ):
        app = application(methodes, nombre, peutAnnuler=pile)
        raccorder(espace, app)
        app.majEtatActionsEdition()
        if app.actionAnnulerEdition.actif is not attendu:
            echecs.append(
                "%s : bouton %s au lieu de %s"
                % (libelle, app.actionAnnulerEdition.actif, attendu)
            )
    return echecs, "actif pendant un tracé, même sur une pile vide"


def casPoserSommetActiveLeBouton(source):
    """`poserSommet` rafraîchit l'état des boutons, lu par analyse syntaxique."""
    echecs = []
    arbre = ast.parse(
        io.open(os.path.join(source, "stereoPhoto.py"), encoding="utf-8").read()
    )
    for nom in ("poserSommet", "annulerTraceEnCours"):
        fonction = next(
            (
                n
                for n in ast.walk(arbre)
                if isinstance(n, ast.FunctionDef) and n.name == nom
            ),
            None,
        )
        if fonction is None:
            echecs.append("%s introuvable" % nom)
            continue
        appels = [
            n
            for n in ast.walk(fonction)
            if isinstance(n, ast.Attribute) and n.attr == "majEtatActionsEdition"
        ]
        if not appels:
            echecs.append("%s ne rafraîchit pas l'état du bouton Annuler" % nom)
    return echecs, "le bouton suit le début et la fin du tracé"


class BandeBouchon:
    def __init__(self):
        self.points = []
        self.remises = 0

    def reset(self, _type):
        self.points = []
        self.remises += 1

    def addPoint(self, point, _maj=True):
        self.points.append((point.x(), point.y()))


class WkbBouchon:
    class GeometryType:
        LineGeometry = "ligne"


def casBandeReconstruite(source):
    """La bande porte les sommets du tracé, puis la souris."""
    echecs = []
    espace = {"QgsWkbTypes": WkbBouchon, "QgsPointXY": PointBouchon}
    methodes = extraire_methodes(
        os.path.join(source, "navigationQgsMapTool.py"),
        "navigationMapTool",
        ("reconstruireTrace",),
        espace,
    )

    class Outil:
        reconstruireTrace = methodes["reconstruireTrace"]

    outil = Outil()
    outil.rubberBand = BandeBouchon()
    outil.drawing = True
    # Un point de trop, comme après un clic refusé faute d'altitude.
    outil.rubberBand.points = [(0, 0), (1, 1), (2, 2), (3, 3)]
    outil.currentMouseCoord = PointBouchon(9, 9)

    outil.reconstruireTrace([PointBouchon(0, 0), PointBouchon(1, 1)])
    if outil.rubberBand.points != [(0, 0), (1, 1), (9, 9)]:
        echecs.append(
            "bande %r au lieu des deux sommets et de la souris"
            % (outil.rubberBand.points,)
        )
    if not outil.drawing:
        echecs.append("le tracé de la bande n'est plus suivi")

    outil.currentMouseCoord = None
    outil.reconstruireTrace([PointBouchon(4, 4)])
    if outil.rubberBand.points != [(4, 4), (4, 4)]:
        echecs.append(
            "sans souris connue, la bande %r ne finit pas au sommet"
            % (outil.rubberBand.points,)
        )

    outil.reconstruireTrace([])
    if outil.drawing or outil.rubberBand.points:
        echecs.append("sans sommet, la bande n'est pas effacée")
    return echecs, "sommets du tracé puis souris, point en trop écarté"


CAS = (
    ("retrait au milieu d'un tracé", casRetraitAuMilieu),
    ("retrait après deux clics immobiles", casTraitAbsent),
    ("retrait du dernier sommet", casDernierSommet),
    ("retraits successifs", casRetraitsSuccessifs),
    ("annulation hors tracé", casHorsTrace),
    ("état du bouton Annuler", casEtatDuBouton),
    ("rafraîchissement du bouton", casPoserSommetActiveLeBouton),
    ("bande élastique reconstruite", casBandeReconstruite),
)


def executer(source):
    print("Modules testés : %s" % source)
    print()

    total = []
    for libelle, fonction in CAS:
        echecs, note = fonction(source)
        total.extend(echecs)
        print("%-6s %-44s %s" % ("OK" if not echecs else "ECHEC", libelle, note))
        for echec in echecs:
            print("       %s" % echec)

    print()
    if total:
        print("%d écart(s) relevé(s)." % len(total))
        return 1
    print("Le dernier sommet se retire, et la pile de la couche reste intacte.")
    return 0


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    sys.exit(executer(source))
