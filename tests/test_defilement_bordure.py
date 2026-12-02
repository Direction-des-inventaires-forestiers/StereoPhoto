# -*- coding: utf-8 -*-
"""Test du défilement en bordure du mode curseur libre (#60, D-31).

Le mode curseur libre levait le piège à souris sans rien mettre à sa place : le
curseur sortait du canevas, aucune vue ne se recentrait, et le bord de 2 % du
changement de paire n'était jamais atteint. Un recentrage par saut ne pouvait
pas le remplacer sans ramener le curseur au centre : recentrer le canevas sous
un curseur resté au bord changerait la coordonnée qu'il désigne, et la croix y
sauterait de nouveau au mouvement suivant. Le canevas avance donc
par petits pas tant que le curseur est dans la bande de marge, les vues avancent
d'autant, et la croix suit la coordonnée sous le curseur.

Quatre familles de cas :

1. `vecteurDefilement()` : nul dans la zone sûre et à sa frontière, croissant
   avec la profondeur dans la bande, borné à 1 au bord du canevas et au-delà.
2. `defilerEnBordure()` et `majDefilement()` : le pas déplace le canevas dans
   le sens de la bande, le pas des vues part avant la position de la croix, et
   le curseur n'est jamais déplacé. Rien ne bouge dans la zone sûre, hors du
   canevas, ni en navigation synchronisée.
3. `deplacerVuesEnBordure()` : les deux vues avancent du même vecteur terrain
   que le canevas, la croix n'est pas ramenée au centre, et rien ne bouge
   pendant un chargement de paire.
4. Les gardes permanentes, par analyse syntaxique : le mode curseur libre ne
   déplace le curseur par aucun chemin, et le défilement s'arrête à la sortie
   du canevas, à la désactivation de l'outil et au retour en mode synchronisé.

Les méthodes sont extraites du fichier source par analyse syntaxique, puis
exécutées avec des bouchons. Ni Qt ni QGIS ne sont importés.

Usage :
    python tests/test_defilement_bordure.py [chemin/vers/src]

Sans argument, les modules testés sont ceux de `src/`, résolus depuis la racine
du dépôt. Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")

# Canevas de 1000 x 600 px et zone sûre aux marges de 150 px. Les bornes sont
# celles de QRect : right() et bottom() valent la dernière colonne et la
# dernière ligne, soit la largeur moins un.
CADRE = (0, 0, 999, 599)
ZONE = (150, 150, 849, 449)

# Taille d'un pixel de canevas au sol, en mètres.
METRES_PAR_PIXEL = 2.0


def lire_arbre(chemin):
    return ast.parse(io.open(chemin, encoding="utf-8").read())


def trouver_classe(arbre, nom):
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.ClassDef) and noeud.name == nom:
            return noeud
    raise AssertionError("classe %s introuvable" % nom)


def extraire_methodes(chemin, classe_visee, methodes_visees, espace):
    """Retourne des méthodes d'une classe, isolées de leur module."""
    classe = trouver_classe(lire_arbre(chemin), classe_visee)
    corps = [
        n
        for n in classe.body
        if isinstance(n, ast.FunctionDef) and n.name in methodes_visees
    ]
    manquantes = set(methodes_visees) - {n.name for n in corps}
    if manquantes:
        raise AssertionError(
            "méthode(s) %s introuvable(s) dans %s"
            % (", ".join(sorted(manquantes)), chemin)
        )

    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return {
        nom: getattr(espace[nom], "__func__", espace[nom]) for nom in methodes_visees
    }


def lire_constantes(chemin, prefixe):
    valeurs = {}
    for noeud in lire_arbre(chemin).body:
        if not isinstance(noeud, ast.Assign):
            continue
        for cible in noeud.targets:
            if isinstance(cible, ast.Name) and cible.id.startswith(prefixe):
                valeurs[cible.id] = ast.literal_eval(noeud.value)
    return valeurs


def appels(noeud):
    """Noms des attributs appelés dans un nœud : `a.b.c()` donne `c`."""
    noms = set()
    for sous in ast.walk(noeud):
        if isinstance(sous, ast.Call) and isinstance(sous.func, ast.Attribute):
            noms.add(sous.func.attr)
    return noms


def deplace_le_curseur(noeud):
    """Vrai si le nœud appelle QCursor.setPos()."""
    for sous in ast.walk(noeud):
        if (
            isinstance(sous, ast.Call)
            and isinstance(sous.func, ast.Attribute)
            and sous.func.attr == "setPos"
            and isinstance(sous.func.value, ast.Name)
            and sous.func.value.id == "QCursor"
        ):
            return True
    return False


# --- Bouchons ---------------------------------------------------------------


class Point:
    """Remplace QPoint, QPointF et QgsPointXY : deux coordonnées, rien de plus."""

    def __init__(self, x, y):
        self._x, self._y = x, y

    def x(self):
        return self._x

    def y(self):
        return self._y


class Rect:
    """Remplace QRect, bornes incluses comme lui."""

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

    def contains(self, point):
        return self._g <= point.x() <= self._d and self._h <= point.y() <= self._b

    def center(self):
        return Point((self._g + self._d) // 2, (self._h + self._b) // 2)


class Viewport:
    def rect(self):
        return Rect(*CADRE)

    def mapFromGlobal(self, point):
        return point


class Canevas:
    """Carte de METRES_PAR_PIXEL m/px, axe y inversé comme dans QGIS."""

    def __init__(self, journal):
        self.journal = journal
        self.centre = Point(300000.0, 5400000.0)
        self.vue = Viewport()

    def viewport(self):
        return self.vue

    def center(self):
        return self.centre

    def setCenter(self, point):
        self.centre = point
        self.journal.append(("canevas", point.x(), point.y()))

    def refresh(self):
        pass

    def versCarte(self, pixel):
        milieu = self.vue.rect().center()
        return Point(
            self.centre.x() + (pixel.x() - milieu.x()) * METRES_PAR_PIXEL,
            self.centre.y() - (pixel.y() - milieu.y()) * METRES_PAR_PIXEL,
        )


class Curseur:
    """Remplace QCursor : position lue par le test, déplacements relevés."""

    position = Point(0, 0)
    deplacements = []

    @classmethod
    def pos(cls):
        return cls.position

    @classmethod
    def setPos(cls, position):
        cls.deplacements.append(position)


class Minuterie:
    def __init__(self):
        self.active = False

    def isActive(self):
        return self.active

    def start(self):
        self.active = True

    def stop(self):
        self.active = False


class Signal:
    def __init__(self, journal, nom):
        self.journal, self.nom = journal, nom

    def emit(self, *valeurs):
        self.journal.append((self.nom,) + tuple(valeurs))


class Outil:
    def __init__(self, curseurLibre=True):
        self.journal = []
        self.curseurLibre = curseurLibre
        self.safeRect = Rect(*ZONE)
        self.canvas = Canevas(self.journal)
        self.minuterieDefilement = Minuterie()
        self.defilementBordure = Signal(self.journal, "vues")
        self.mouseMoved = Signal(self.journal, "croix")
        self.drawing = False
        self.lastEmittedCoord = None
        self.currentMouseCoord = None
        self.lastMousePos = None
        self.limiterPas = None

    def toMapCoordinates(self, pixel):
        return self.canvas.versCarte(pixel)


def preparer_outil(chemin_outil, constantes):
    espace = dict(constantes, QPoint=Point, QgsPointXY=Point, QCursor=Curseur)
    methodes = extraire_methodes(
        chemin_outil,
        "navigationMapTool",
        (
            "vecteurDefilement",
            "vecteurSousCurseur",
            "majDefilement",
            "arreterDefilement",
            "defilerEnBordure",
            "traiterPosition",
        ),
        espace,
    )
    for nom, fonction in methodes.items():
        if nom == "vecteurDefilement":
            setattr(Outil, nom, staticmethod(fonction))
        else:
            setattr(Outil, nom, fonction)
    return methodes


def noter(echecs, libelle, verification, detail=""):
    try:
        verification()
    except AssertionError as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-52s %s" % (libelle, erreur))
    else:
        print("OK     %-52s %s" % (libelle, detail))


# --- 1. Vecteur -------------------------------------------------------------


def cas_vecteur(methodes):
    echecs = []
    vecteur = methodes["vecteurDefilement"]

    for libelle, x, y, attendu in (
        ("vecteur nul au centre du canevas", 500, 300, (0.0, 0.0)),
        ("vecteur nul à la frontière de la zone sûre", 150, 449, (0.0, 0.0)),
        ("mi-bande gauche : moitié de la vitesse", 75, 300, (-0.5, 0.0)),
        ("bord gauche du canevas : pleine vitesse", 0, 300, (-1.0, 0.0)),
        ("coin bas-droit : pleine vitesse sur les deux axes", 999, 599, (1.0, 1.0)),
        ("au-delà du canevas : borné à 1", -80, 300, (-1.0, 0.0)),
    ):

        def verifier(x=x, y=y, attendu=attendu):
            obtenu = vecteur(x, y, ZONE, CADRE)
            assert all(abs(o - a) < 1e-9 for o, a in zip(obtenu, attendu)), (
                "attendu %s, obtenu %s" % (attendu, obtenu)
            )

        noter(echecs, libelle, verifier)

    return echecs


# --- 2. Pas de défilement ---------------------------------------------------


def cas_pas(constantes):
    echecs = []
    pas_px = constantes["NAVIGATION_DEFILEMENT_VITESSE_MAX_PX_S"] * (
        constantes["NAVIGATION_DEFILEMENT_INTERVALLE_MS"] / 1000
    )

    # Curseur à mi-bande gauche : le canevas recule de la moitié d'un pas.
    def verifier_bande():
        Curseur.deplacements = []
        outil = Outil()
        Curseur.position = Point(75, 300)
        avant = outil.canvas.center()
        outil.defilerEnBordure()

        dx_attendu = -round(0.5 * pas_px) * METRES_PAR_PIXEL
        apres = outil.canvas.center()
        assert abs(apres.x() - avant.x() - dx_attendu) < 1e-6, (
            "canevas déplacé de %.1f m, attendu %.1f m"
            % (apres.x() - avant.x(), dx_attendu)
        )
        assert apres.y() == avant.y(), "défilement vertical sur la bande gauche"

        ordre = [entree[0] for entree in outil.journal]
        assert ordre == ["canevas", "vues", "croix"], "ordre des pas : %s" % ordre
        vues = outil.journal[1]
        assert abs(vues[1] - dx_attendu) < 1e-6 and vues[2] == 0, (
            "pas des vues %s, attendu (%.1f, 0)" % (vues[1:], dx_attendu)
        )
        assert not Curseur.deplacements, "le curseur a été déplacé"

    noter(echecs, "bande gauche : canevas, vues puis croix", verifier_bande)

    # Bande du haut : le canevas monte, donc y carte augmente.
    def verifier_haut():
        outil = Outil()
        Curseur.position = Point(500, 0)
        avant = outil.canvas.center().y()
        outil.defilerEnBordure()
        assert outil.canvas.center().y() > avant, "le canevas n'est pas monté"

    noter(echecs, "bande du haut : le canevas monte", verifier_haut)

    for libelle, position, curseurLibre in (
        ("zone sûre : rien ne bouge, minuterie arrêtée", Point(500, 300), True),
        ("hors du canevas : rien ne bouge", Point(1200, 300), True),
        ("navigation synchronisée : pas de défilement", Point(0, 300), False),
    ):

        def verifier(position=position, curseurLibre=curseurLibre):
            outil = Outil(curseurLibre)
            outil.minuterieDefilement.start()
            Curseur.position = position
            outil.defilerEnBordure()
            assert not outil.journal, "mouvement : %s" % outil.journal
            assert not outil.minuterieDefilement.isActive(), "minuterie active"

        noter(echecs, libelle, verifier)

    # Entrée dans la bande : premier pas sans attendre l'intervalle.
    def verifier_entree():
        outil = Outil()
        Curseur.position = Point(999, 300)
        outil.majDefilement(Point(999, 300))
        assert outil.minuterieDefilement.isActive(), "minuterie non démarrée"
        assert outil.journal and outil.journal[0][0] == "canevas", "pas immédiat"

        Curseur.position = Point(500, 300)
        outil.majDefilement(Point(500, 300))
        assert not outil.minuterieDefilement.isActive(), "minuterie non arrêtée"

    noter(echecs, "entrée dans la bande, puis retour en zone sûre", verifier_entree)

    # Limite du bloc : un pas annulé ne bouge rien, un pas réduit glisse.
    def verifier_pas_annule():
        outil = Outil()
        outil.limiterPas = lambda dx, dy: (0.0, 0.0)
        Curseur.position = Point(0, 300)
        outil.minuterieDefilement.start()
        outil.defilerEnBordure()
        assert not outil.journal, "mouvement malgré un pas annulé : %s" % outil.journal
        assert outil.minuterieDefilement.isActive(), (
            "minuterie arrêtée sur un pas annulé"
        )

    noter(echecs, "limite du bloc : pas annulé, minuterie gardée", verifier_pas_annule)

    def verifier_pas_reduit():
        outil = Outil()
        outil.limiterPas = lambda dx, dy: (dx, 0.0)
        Curseur.position = Point(0, 0)
        avant = outil.canvas.center()
        outil.defilerEnBordure()
        apres = outil.canvas.center()
        assert apres.x() < avant.x(), "la composante libre n'a pas avancé"
        assert apres.y() == avant.y(), "la composante bloquée a avancé"

    noter(
        echecs,
        "limite du bloc : le défilement glisse le long du bord",
        verifier_pas_reduit,
    )

    return echecs


# --- 3. Vues ----------------------------------------------------------------


class Gestionnaire:
    """Photo d'échelle 1 px pour 0,5 m, origine décalée : coordToPixel linéaire."""

    def __init__(self, origine):
        self.origine = origine

    def coordToPixel(self, coord, altitude):
        return (
            (coord[0] - self.origine[0]) / 0.5,
            (self.origine[1] - coord[1]) / 0.5,
        )

    def pixelToCoord(self, pixel, altitude):
        return (
            self.origine[0] + pixel[0] * 0.5,
            self.origine[1] - pixel[1] * 0.5,
        )


class Identite:
    def mapToScene(self, point):
        return point

    def mapFromScene(self, point):
        return point


class VueGraphique:
    def __init__(self, centre):
        self.centre = centre

    def viewport(self):
        return self

    def rect(self):
        return self

    def center(self):
        return None

    def mapToScene(self, _):
        return self.centre


class FenetrePhoto:
    def __init__(self, centre):
        self.imageRoot = Identite()
        self.ui = type("Ui", (), {})()
        self.ui.graphicsView = VueGraphique(centre)
        self.centrages = []

        self.croix = []

    def custom_centerOn(
        self, point, echelle, forceGroupCall=False, recentrerCroix=True
    ):
        self.centrages.append((point.x(), point.y(), echelle, recentrerCroix))

    def placerCroix(self, point):
        self.croix.append((point.x(), point.y()))


class Application:
    def __init__(self):
        self.isLoadingPair = False
        self.enableShow = True
        self.cursorAltitude = 450.0
        self.currentScale = 0.8
        self.leftPictureManager = Gestionnaire((299000.0, 5401000.0))
        self.rightPictureManager = Gestionnaire((299400.0, 5401000.0))
        self.graphWindowLeft = FenetrePhoto(Point(2000.0, 2000.0))
        self.graphWindowRight = FenetrePhoto(Point(1200.0, 2000.0))
        # Centre du canevas après le pas : c'est lui que les vues doivent viser.
        self.canvas = CanevasCentre(Point(299976.0, 5400010.0))


class CanevasCentre:
    def __init__(self, centre):
        self.centre = centre

    def center(self):
        return self.centre


def cas_vues(chemin_app):
    echecs = []
    methodes = extraire_methodes(
        chemin_app, "stereoPhoto", ("deplacerVuesEnBordure",), {"QPointF": Point}
    )
    deplacer = methodes["deplacerVuesEnBordure"]

    def verifier_pas():
        app = Application()
        deplacer(app, -24.0, 10.0)
        # Centre du canevas (299976, 5400010) : pixel gauche (1952, 1980),
        # pixel droit (1152, 1980).
        gauche = app.graphWindowLeft.centrages
        droite = app.graphWindowRight.centrages
        assert gauche == [(1952.0, 1980.0, 0.8, False)], "gauche : %s" % gauche
        assert droite == [(1152.0, 1980.0, 0.8, False)], "droite : %s" % droite

    noter(echecs, "vues centrées sur le canevas, croix laissée", verifier_pas)

    # Le centre relu sur les vues est arrondi : 300 pas ne doivent rien en
    # garder. Le centre lu ici est faussé d'un pixel à chaque pas, comme
    # l'arrondi du pixel central le faisait ; la cible ne doit pas bouger.
    def verifier_sans_cumul():
        app = Application()
        for n in range(300):
            vue = app.graphWindowLeft.ui.graphicsView
            vue.centre = Point(vue.centre.x() + 1, vue.centre.y() + 1)
            deplacer(app, -24.0, 10.0)
        cibles = set(app.graphWindowLeft.centrages)
        assert cibles == {(1952.0, 1980.0, 0.8, False)}, (
            "la cible suit le centre relu sur la vue : %d cibles" % len(cibles)
        )

    noter(echecs, "300 pas : aucun arrondi des vues ne s'accumule", verifier_sans_cumul)

    def verifier_chargement():
        app = Application()
        app.isLoadingPair = True
        deplacer(app, -24.0, 0.0)
        assert not app.graphWindowLeft.centrages, "vue déplacée en chargement"

    noter(echecs, "chargement de paire : les vues ne bougent pas", verifier_chargement)

    echecs += cas_changement_libre(chemin_app)
    echecs += cas_limite_bloc(chemin_app)
    return echecs


def cas_limite_bloc(chemin_app):
    """Le pas est retenu vers un bord sans voisin, et seulement là."""
    echecs = []
    orientation = os.path.join(os.path.dirname(chemin_app), "orientationModele.py")
    espaceOrientation = {}
    exec(
        compile(io.open(orientation, encoding="utf-8").read(), orientation, "exec"),
        espaceOrientation,
    )
    # coordSurUnModele() est extraite seule : gestionDossier importe GDAL et
    # QGIS, absents du banc.
    gestion = os.path.join(os.path.dirname(chemin_app), "gestionDossier.py")
    fonction = next(
        n
        for n in lire_arbre(gestion).body
        if isinstance(n, ast.FunctionDef) and n.name == "coordSurUnModele"
    )
    espaceGestion = {}
    exec(
        compile(ast.Module(body=[fonction], type_ignores=[]), gestion, "exec"),
        espaceGestion,
    )
    espace = {
        "QPointF": Point,
        "math": __import__("math"),
        "directionProchainModele": espaceOrientation["directionProchainModele"],
        "coordSurUnModele": espaceGestion["coordSurUnModele"],
        "PAR_CAMERA_ORIENTATION_TOLERANCE_DEG": 20,
        "NAVIGATION_LIMITE_BLOC_AU_DELA": lire_constantes(
            os.path.join(os.path.dirname(chemin_app), "config.py"),
            "NAVIGATION_LIMITE_BLOC_",
        )["NAVIGATION_LIMITE_BLOC_AU_DELA"],
    }
    methodes = extraire_methodes(
        chemin_app,
        "stereoPhoto",
        (
            "limiterPasDefilement",
            "bordFranchi",
            "voisinsDisponibles",
            "identifiantsDirection",
            "directionCouvrante",
            "paireCouvrante",
        ),
        espace,
    )

    class App(Application):
        pass

    for nom, fonction in methodes.items():
        setattr(App, nom, fonction)

    def monter(voisins, trace=False):
        app = App()
        app.horsSynchronisation = False
        app.traceEnCours = trace
        app.leftPictureManager.kappa = 0.0
        # Cadrage de 4000 px de côté : marge de 2 %, soit 80 px.
        app.realCropValueLeft = (0, 0, 4000, 4000)
        app.leftPicSize = (4000, 4000)
        app.leftParID, app.rightParID = "courante", "courante_d"
        app.currentUpID = app.currentDownID = bool(voisins)
        app.currentLeftID = app.currentRightID = bool(voisins)
        # Emprises (centre x, centre y, xmin, ymin, xmax, ymax). « proche »
        # couvre le terrain au nord de la croix, « loin » est décalé de 10 km.
        # Chaque voisin forme sa paire avec une photo de même emprise.
        app.currentParDict = {
            "proche": (300000, 5401500, 299000, 5400500, 301000, 5402500),
            "proche_d": (300000, 5401500, 299000, 5400500, 301000, 5402500),
            "loin": (310000, 5401500, 309000, 5400500, 311000, 5402500),
            "loin_d": (310000, 5401500, 309000, 5400500, 311000, 5402500),
        }
        app.voisinagePhoto = lambda photo: {
            "leftPic": (None, 0.0),
            "rightPic": (photo + "_d", 0.0),
        }
        entree = (voisins, 0.5, 0.0) if voisins else None
        app.infoNeighbors = {
            "left": entree,
            "right": entree,
            "up": [entree] if voisins else [],
            "down": [entree] if voisins else [],
        }
        app.navigMapTool = type("Outil", (), {})()
        # Pixel (2000, 60) : 20 px au-delà de la marge du haut de l'image.
        app.navigMapTool.currentMouseCoord = Point(300000.0, 5400970.0)
        return app

    def verifier(voisins, dx, dy, attendu, trace=False, auDela=False, y=5400970.0):
        app = monter(voisins, trace)
        app.navigMapTool.currentMouseCoord = Point(300000.0, y)
        obtenu = app.limiterPasDefilement(dx, dy, auDelaDuCadrage=auDela)
        assert obtenu == attendu, "attendu %s, obtenu %s" % (attendu, obtenu)

    # Curseur centré (D-34) : la limite d'un bord sans voisin est reculée
    # au-delà du cadrage, de la fraction NAVIGATION_LIMITE_BLOC_AU_DELA
    # (200 px pour un cadrage de 4000 px à 5 %). Pixel y = (5401000 - y) / 0,5.
    marge = 4000 * espace["NAVIGATION_LIMITE_BLOC_AU_DELA"]
    for libelle, y, attendu in (
        ("curseur centré : la croix passe le bord de l'image", 5400970.0, (0.0, 10.0)),
        (
            "curseur centré : retenue à la marge au-delà du bord",
            5401000.0 + (marge - 10) * 0.5,
            (0.0, 0.0),
        ),
        (
            "curseur centré, au-delà de la marge : le retour passe",
            5401000.0 + (marge + 100) * 0.5,
            None,
        ),
    ):
        if attendu is None:
            noter(
                echecs,
                libelle,
                lambda y=y: verifier(None, 0.0, -10.0, (0.0, -10.0), auDela=True, y=y),
            )
        else:
            noter(
                echecs,
                libelle,
                lambda y=y, attendu=attendu: verifier(
                    None, 0.0, 10.0, attendu, auDela=True, y=y
                ),
            )

    # Pendant un tracé, aucune paire ne se charge : le voisin ne compte pas, et
    # le pas qui emmènerait la croix hors de l'image est retenu (revue 3B.4).
    noter(
        echecs,
        "tracé en cours : le pas vers un voisin est retenu",
        lambda: verifier("proche", 0.0, 10.0, (0.0, 0.0), trace=True),
    )

    for libelle, voisins, pas, attendu in (
        (
            "sans voisin : le pas vers l'extérieur est retenu",
            None,
            (0.0, 10.0),
            (0.0, 0.0),
        ),
        (
            "sans voisin : le retour vers l'image passe",
            None,
            (0.0, -10.0),
            (0.0, -10.0),
        ),
        (
            "sans voisin : le long du bord, le pas passe",
            None,
            (10.0, 10.0),
            (10.0, 0.0),
        ),
        (
            "avec voisin : le pas passe et charge la paire",
            "proche",
            (0.0, 10.0),
            (0.0, 10.0),
        ),
        (
            "voisin qui ne couvre pas la position : pas retenu",
            "loin",
            (0.0, 10.0),
            (0.0, 0.0),
        ),
    ):
        noter(
            echecs,
            libelle,
            lambda voisins=voisins, pas=pas, attendu=attendu: verifier(
                voisins, *pas, attendu
            ),
        )

    def verifier_branchement():
        texte = ast.unparse(lire_arbre(chemin_app))
        assert "navigMapTool.limiterPas = self.limiterPasDefilement" in texte, (
            "la limite du bloc n'est plus posée sur l'outil"
        )

    noter(echecs, "limite du bloc posée sur l'outil", verifier_branchement)
    return echecs


def cas_curseur_centre(chemin_outil):
    """Curseur centré : le mouvement est retenu à la limite du bloc (D-34).

    En curseur centré, le canevas suivait la souris au-delà du dernier modèle.
    `retenirALaLimiteDuBloc()` soumet le déplacement à la même limite que le
    défilement du curseur libre, et remet le curseur au point retenu.
    """
    echecs = []

    class Vue:
        def mapToGlobal(self, point):
            return Point(point.x() + 1000, point.y() + 500)

    class CanevasPixel:
        """Un pixel vaut une unité de carte, y vers le bas comme à l'écran."""

        def viewport(self):
            return Vue()

    class Minuteur:
        appels = []

        @classmethod
        def singleShot(cls, delai, fonction):
            cls.appels.append(delai)

    espace = {
        "QgsPointXY": Point,
        "QPoint": Point,
        "QCursor": Curseur,
        "QTimer": Minuteur,
        "round": round,
    }
    methode = extraire_methodes(
        chemin_outil, "navigationMapTool", ("retenirALaLimiteDuBloc",), espace
    )["retenirALaLimiteDuBloc"]

    class OutilCentre:
        def __init__(self, limiter):
            self.canvas = CanevasPixel()
            self.limiterPas = limiter
            self.currentMouseCoord = Point(100.0, 100.0)
            self.ignoringSyntheticMove = False

        def toMapCoordinates(self, pixel):
            return Point(float(pixel.x()), float(pixel.y()))

        def toCanvasCoordinates(self, point):
            return Point(point.x(), point.y())

        def clearSyntheticGuard(self):
            self.ignoringSyntheticMove = False

    def verifier_libre_passage():
        Curseur.deplacements = []
        outil = OutilCentre(lambda dx, dy, **k: (dx, dy))
        pixel = Point(130, 90)
        rendu = methode(outil, pixel)
        assert rendu is pixel, "le pixel est modifié alors que rien n'est retenu"
        assert not Curseur.deplacements, "le curseur est déplacé sans raison"

    noter(
        echecs,
        "curseur centré, dans le bloc : mouvement intact",
        verifier_libre_passage,
    )

    def verifier_retenu():
        Curseur.deplacements = []
        # Le limiteur annule la composante y, vers un bord sans voisin.
        demandes = []
        outil = OutilCentre(lambda dx, dy, **k: demandes.append(k) or (dx, 0.0))
        rendu = methode(outil, Point(130, 90))
        assert (rendu.x(), rendu.y()) == (130, 100), (
            "pixel retenu (%s, %s) au lieu de (130, 100)" % (rendu.x(), rendu.y())
        )
        assert len(Curseur.deplacements) == 1, "le curseur n'est pas remis en place"
        remis = Curseur.deplacements[0]
        assert (remis.x(), remis.y()) == (1130, 600), "curseur remis au mauvais point"
        assert demandes == [{"auDelaDuCadrage": True}], (
            "la limite du curseur centré n'est pas reculée au-delà du cadrage"
        )
        assert outil.ignoringSyntheticMove, (
            "le déplacement du curseur n'est pas marqué synthétique : le filtre "
            "le traiterait comme un geste"
        )

    noter(
        echecs,
        "curseur centré, au bord du bloc : retenu le long du bord",
        verifier_retenu,
    )

    def verifier_sans_limiteur():
        Curseur.deplacements = []
        outil = OutilCentre(None)
        pixel = Point(130, 90)
        assert methode(outil, pixel) is pixel and not Curseur.deplacements

    noter(echecs, "sans limite posée : mouvement intact", verifier_sans_limiteur)
    return echecs


def cas_changement_libre(chemin_app):
    """Changement de paire en curseur libre : ni recentrage ni zoom par défaut.

    setStartingView() reprenait le centre des vues, à une demi-vue de la croix
    en curseur libre ; sur une vue dézoomée, il tombait hors de la nouvelle
    photo et la vue repartait au centre de l'image avec le zoom par défaut.
    """
    echecs = []
    methodes = extraire_methodes(
        chemin_app,
        "stereoPhoto",
        ("recadrerApresChangementLibre",),
        {"QPointF": Point},
    )
    recadrer = methodes["recadrerApresChangementLibre"]

    def verifier_cadrage():
        app = Application()
        # Vue dézoomée, comme au constat : l'échelle doit être gardée.
        app.currentScale = 0.056
        app.navigMapTool = type("Outil", (), {})()
        app.navigMapTool.currentMouseCoord = Point(299990.0, 5400200.0)
        recadrer(app)

        # Centre du canevas (299976, 5400010) : pixel gauche (1952, 1980).
        assert app.graphWindowLeft.centrages == [(1952.0, 1980.0, 0.056, False)], (
            "vue gauche : %s" % app.graphWindowLeft.centrages
        )
        assert app.graphWindowRight.centrages == [(1152.0, 1980.0, 0.056, False)], (
            "vue droite : %s" % app.graphWindowRight.centrages
        )
        # Curseur (299990, 5400200) : pixel gauche (1980, 1600), droit (1180, 1600).
        assert app.graphWindowLeft.croix == [(1980.0, 1600.0)], (
            "croix gauche : %s" % app.graphWindowLeft.croix
        )
        assert app.graphWindowRight.croix == [(1180.0, 1600.0)], (
            "croix droite : %s" % app.graphWindowRight.croix
        )

    noter(
        echecs,
        "changement de paire libre : canevas, zoom et croix gardés",
        verifier_cadrage,
    )

    def verifier_aiguillage():
        arbre = lire_arbre(chemin_app)
        classe = trouver_classe(arbre, "stereoPhoto")
        charger = next(
            n
            for n in classe.body
            if isinstance(n, ast.FunctionDef) and n.name == "loadNewPair"
        )
        branche = next(
            (
                n
                for n in ast.walk(charger)
                if isinstance(n, ast.If)
                and "curseurLibre" in ast.unparse(n.test)
                and "ignoreMapTool" in ast.unparse(n.test)
            ),
            None,
        )
        assert branche is not None, "loadNewPair() ne distingue plus le curseur libre"
        assert "recadrerApresChangementLibre" in appels(
            ast.Module(body=branche.body, type_ignores=[])
        ), "la branche du curseur libre ne recadre pas sur le canevas"
        sinon = ast.Module(body=branche.orelse, type_ignores=[])
        assert "setStartingView" in appels(sinon), (
            "setStartingView() n'est plus appelé ailleurs"
        )
        assert "setStartingView" not in appels(
            ast.Module(body=branche.body, type_ignores=[])
        ), "setStartingView() est appelé en curseur libre"

    noter(echecs, "loadNewPair() aiguille le curseur libre", verifier_aiguillage)

    # Zoom CTRL + roulette en curseur libre : le canevas zoome autour de son
    # centre, les vues doivent le suivre et non se centrer sur la souris. Le
    # premier pas du défilement en bordure les ramenait d'un saut, mesuré à
    # 390 m sur la session du 2026-11-20.
    def verifier_zoom_libre():
        arbre = lire_arbre(chemin_app)
        classe = trouver_classe(arbre, "stereoPhoto")
        roulette = next(
            n
            for n in classe.body
            if isinstance(n, ast.FunctionDef) and n.name == "wheelActionEvent"
        )
        branche = next(
            (
                n
                for n in ast.walk(roulette)
                if isinstance(n, ast.If)
                and "curseurLibre" in ast.unparse(n.test)
                and "ControlModifier" in ast.unparse(n.test)
                and "not " not in ast.unparse(n.test)
            ),
            None,
        )
        assert branche is not None, "wheelActionEvent() ne distingue plus le zoom libre"
        corps = appels(ast.Module(body=branche.body, type_ignores=[]))
        assert "recadrerApresChangementLibre" in corps, (
            "le zoom libre ne recadre pas les vues sur le canevas"
        )
        assert "custom_centerOn" not in corps, "le zoom libre centre sur la souris"

    noter(echecs, "zoom libre : vues centrées sur le canevas", verifier_zoom_libre)
    return echecs


# --- 4. Gardes permanentes --------------------------------------------------


def cas_gardes(chemin_outil, chemin_app):
    echecs = []
    outil = {
        n.name: n
        for n in trouver_classe(lire_arbre(chemin_outil), "navigationMapTool").body
        if isinstance(n, ast.FunctionDef)
    }
    app_arbre = lire_arbre(chemin_app)
    app = {
        n.name: n
        for n in trouver_classe(app_arbre, "stereoPhoto").body
        if isinstance(n, ast.FunctionDef)
    }

    def verifier_curseur():
        fautives = [
            nom
            for nom in (
                "majDefilement",
                "defilerEnBordure",
                "vecteurSousCurseur",
                "traiterPosition",
                "arreterDefilement",
            )
            if deplace_le_curseur(outil[nom])
        ]
        assert not fautives, "QCursor.setPos() dans %s" % ", ".join(fautives)

    noter(echecs, "le défilement ne déplace jamais le curseur", verifier_curseur)

    def verifier_filtre():
        noms = appels(outil["eventFilter"])
        assert "majDefilement" in noms, "le mouvement ne pilote plus le défilement"
        assert "arreterDefilement" in noms, "la sortie du canevas ne l'arrête plus"

    noter(echecs, "eventFilter pilote et arrête le défilement", verifier_filtre)

    def verifier_arrets():
        assert "arreterDefilement" in appels(outil["deactivateMapTool"]), (
            "deactivateMapTool() laisse la minuterie tourner"
        )
        assert "arreterDefilement" in appels(app["basculerCurseurLibre"]), (
            "basculerCurseurLibre() laisse défiler en mode synchronisé"
        )

    noter(echecs, "arrêt à la désactivation et à la bascule", verifier_arrets)

    def verifier_branchement():
        texte = ast.unparse(app_arbre)
        assert "defilementBordure.connect(self.deplacerVuesEnBordure)" in texte, (
            "le pas des vues n'est plus branché"
        )

    noter(echecs, "pas des vues branché sur stereoPhoto", verifier_branchement)

    def verifier_coord_zoom():
        roulette = outil["wheelEvent"]
        assert any(
            isinstance(n, ast.Assign)
            and ast.unparse(n.targets[0]) == "self.currentMouseCoord"
            for n in ast.walk(roulette)
        ), "wheelEvent() transmet la coordonnée d'avant le zoom"

    noter(echecs, "zoom : coordonnée sous le curseur relue", verifier_coord_zoom)

    # Zoom au clavier en curseur libre : même relecture que la roulette, sans
    # quoi un clic posé sans bouger la souris tombe sur l'ancien terrain.
    def verifier_coord_zoom_clavier():
        assert "relireCoordonneeSouris" in outil, (
            "l'outil n'offre pas de relecture de la coordonnée sous le curseur"
        )
        assert "traiterPosition" in appels(outil["relireCoordonneeSouris"]), (
            "la relecture ne traite pas la position comme un mouvement"
        )
        zoom = app["keyboardZoom"]
        branche = next(
            (
                n
                for n in ast.walk(zoom)
                if isinstance(n, ast.If)
                and "relireCoordonneeSouris"
                in appels(ast.Module(body=n.body, type_ignores=[]))
            ),
            None,
        )
        assert branche is not None, (
            "keyboardZoom() ne relit pas la coordonnée sous le curseur"
        )
        assert "recentrerCroix" in ast.unparse(branche.test), (
            "la relecture n'est pas réservée au curseur libre : %s"
            % ast.unparse(branche.test)
        )

    noter(
        echecs,
        "zoom clavier libre : coordonnée sous le curseur relue",
        verifier_coord_zoom_clavier,
    )

    return echecs


def executer(dossier_source):
    chemin_outil = os.path.join(dossier_source, "navigationQgsMapTool.py")
    chemin_app = os.path.join(dossier_source, "stereoPhoto.py")
    constantes = lire_constantes(
        os.path.join(dossier_source, "config.py"), "NAVIGATION_DEFILEMENT_"
    )
    for nom in (
        "NAVIGATION_DEFILEMENT_VITESSE_MAX_PX_S",
        "NAVIGATION_DEFILEMENT_INTERVALLE_MS",
    ):
        if nom not in constantes:
            raise AssertionError("constante absente de config.py : %s" % nom)

    methodes = preparer_outil(chemin_outil, constantes)
    echecs = cas_vecteur(methodes)
    echecs += cas_pas(constantes)
    echecs += cas_vues(chemin_app)
    echecs += cas_gardes(chemin_outil, chemin_app)
    echecs += cas_curseur_centre(chemin_outil)
    return echecs


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    print("Modules testés : %s\n" % source)
    problemes = executer(source)
    if problemes:
        print("\n%d scénario(s) en échec." % len(problemes))
        sys.exit(1)
    print("\nLe curseur libre défile en bordure sans jamais déplacer le curseur.")
