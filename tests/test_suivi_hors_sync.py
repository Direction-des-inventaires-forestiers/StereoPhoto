# -*- coding: utf-8 -*-
"""Test du suivi du canevas dans l'état hors-synchronisation.

Le suivi était branché sur deux signaux de `horsSyncMapTool`, qui n'étaient
émis que par les gestes que cet outil intercepte lui-même. Le déplacement au
bouton du milieu n'y arrivait pas, et les gestes natifs de QGIS, que cet état
rend justement disponibles, non plus. Il est branché sur `extentsChanged` du
canevas depuis, ce qui déplace la question : le signal part maintenant aussi en
navigation synchronisée, à chaque mouvement de souris, puisque le piège à
souris y recentre le canevas. Ce sont les gardes du récepteur qui portent
l'état, et ce fichier les éprouve.

Quatre familles de cas :

1. Les gardes du récepteur : hors de l'état, pendant un chargement, pendant que
   l'extension commande elle-même le canevas, rien ne bouge.
2. Le recadrage : l'échelle suit le canevas, elle ne dérive pas sur un
   déplacement pur, et la croix n'est pas emmenée avec la vue.
3. La boucle et sa borne : `setExtent2Canvas()` ne se fait pas rappeler par le
   recadrage qu'elle provoque, et un déplacement continu ne décide du modèle
   qu'une fois, à l'arrêt.
4. Les gardes permanentes, par analyse syntaxique : la connexion ne retourne
   pas dans `setConnection()`, les deux signaux retirés ne reviennent pas, et
   `loadNewPair()` ne repousse pas le canevas hors synchronisation.

Les méthodes sont extraites du fichier source par analyse syntaxique, puis
exécutées avec des bouchons. Ni Qt ni QGIS ne sont importés.

Usage :
    python tests/test_suivi_hors_sync.py [chemin/vers/src]

Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")

# Taille du pixel au sol d'une photo, en mètres. Valeur d'essai : seul le
# rapport avec l'unité de carte compte.
TAILLE_PIXEL_SOL = 0.25

DELAI_MODELE_MS = 250


def verifier(echecs, condition, message, *args):
    """Accumule un écart au lieu de lever, pour tout relever d'un coup."""
    if not condition:
        echecs.append(message % args if args else message)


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


def methode_de_classe(chemin, classe_visee, methode_visee):
    """Retourne le noeud syntaxique d'une méthode, pour les gardes de forme."""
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
        return None
    return next(
        (
            n
            for n in classe.body
            if isinstance(n, ast.FunctionDef) and n.name == methode_visee
        ),
        None,
    )


class PointBouchon:
    """Ce que le récepteur attend d'un QPointF : deux accesseurs."""

    def __init__(self, x=0.0, y=0.0):
        self._x = float(x)
        self._y = float(y)

    def x(self):
        return self._x

    def y(self):
        return self._y


class MinuterieBouchon:
    """Minuterie à coup unique, tirée à la main par le test."""

    def __init__(self):
        self.demarrages = []
        self.arrets = 0
        self.recepteur = None

    def start(self, delai):
        self.demarrages.append(delai)

    def stop(self):
        self.arrets += 1

    def declencher(self):
        if self.recepteur is not None:
            self.recepteur()


class CanevasBouchon:
    def __init__(self, centre=(0.0, 0.0), uniteCarte=1.0):
        self._centre = PointBouchon(*centre)
        self._uniteCarte = uniteCarte
        self.recentrages = 0
        self.rafraichissements = 0
        self.echellesPosees = []
        # Appelé à chaque setCenter, pour simuler extentsChanged du canevas.
        self.surChangementEmprise = None

    def center(self):
        return self._centre

    def mapUnitsPerPixel(self):
        return self._uniteCarte

    def deplacer(self, x, y):
        self._centre = PointBouchon(x, y)

    def zoomScale(self, echelle):
        self.echellesPosees.append(echelle)

    def setCenter(self, point):
        self.recentrages += 1
        if self.surChangementEmprise is not None:
            self.surChangementEmprise()

    def refresh(self):
        self.rafraichissements += 1
        if self.surChangementEmprise is not None:
            self.surChangementEmprise()

    def mapSettings(self):
        return self

    def outputDpi(self):
        return 96.0


class RacineBouchon:
    def mapToScene(self, point):
        # La scène est le repère image : la transformation n'est pas l'objet
        # du test, et l'identité rend les positions lisibles.
        return point

    def mapFromScene(self, point):
        return point


class VueBouchon:
    def viewport(self):
        return self

    def rect(self):
        return self

    def mapToScene(self, rect):
        return self

    def boundingRect(self):
        return self

    def center(self):
        return PointBouchon(0.0, 0.0)


class InterfaceBouchon:
    def __init__(self):
        self.graphicsView = VueBouchon()


class FenetrePhotoBouchon:
    def __init__(self):
        self.imageRoot = RacineBouchon()
        self.recadrages = []
        self.ui = InterfaceBouchon()

    def custom_centerOn(self, point, echelle, recentrerCroix=True):
        self.recadrages.append((point, echelle, recentrerCroix))


class GestionnairePhotoBouchon:
    def __init__(self):
        self.groundPixelSize = TAILLE_PIXEL_SOL

    def coordToPixel(self, coord, altitude):
        # Un mètre pour un pixel, origine confondue : le test lit des positions
        # et non une projection.
        return coord[0], coord[1]

    def pixelToCoord(self, pixel, altitude):
        return pixel[0], pixel[1]


class ApplicationBouchon:
    """Porte le strict nécessaire aux méthodes extraites."""

    def __init__(self):
        self.canvas = CanevasBouchon()
        self.leftPictureManager = GestionnairePhotoBouchon()
        self.rightPictureManager = GestionnairePhotoBouchon()
        self.graphWindowLeft = FenetrePhotoBouchon()
        self.graphWindowRight = FenetrePhotoBouchon()
        self.minuterieModele = MinuterieBouchon()
        self.minuterieModele.recepteur = lambda: self.deciderModeleApresSuivi()

        self.horsSynchronisation = True
        self.canevasPiloteParLExtension = False
        self.isLoadingPair = False
        self.enableShow = True
        self.cursorAltitude = 400.0
        self.currentScale = 1.0
        self.derniereCoordSuivie = None
        self.dernierPointImageSuivi = None

        self.decisions = []

    # Récepteur relevé et non exécuté : le choix du modèle a son fichier.
    def changerModeleSiBordFranchi(self, pointImageGauche, coordCentre=None):
        self.decisions.append((pointImageGauche.x(), pointImageGauche.y(), coordCentre))

    # Remplacées à l'assemblage par les méthodes extraites.
    def suivreCanevasHorsSync(self):
        raise AssertionError("méthode non montée")

    def recadrerVuesSurCanevas(self):
        raise AssertionError("méthode non montée")

    def deciderModeleApresSuivi(self):
        raise AssertionError("méthode non montée")

    def setExtent2Canvas(self):
        raise AssertionError("méthode non montée")


def monter(chemin_app, methodes_voulues):
    """Monte les méthodes demandées sur le bouchon d'application."""
    espace = {
        "QPointF": PointBouchon,
        "QgsPointXY": PointBouchon,
        "NAVIGATION_SUIVI_DELAI_MODELE_MS": DELAI_MODELE_MS,
    }
    methodes = extraire_methodes(chemin_app, "stereoPhoto", methodes_voulues, espace)

    app = ApplicationBouchon()
    for nom, fonction in methodes.items():
        setattr(app, nom, fonction.__get__(app, ApplicationBouchon))
    return app


def casGardesDuRecepteur(chemin_app):
    """Hors de l'état, en chargement ou sous notre propre commande : rien."""
    echecs = []
    methodes = (
        "suivreCanevasHorsSync",
        "recadrerVuesSurCanevas",
        "deciderModeleApresSuivi",
    )

    # La garde qui compte le plus : en navigation synchronisée, recenterMouse()
    # recentre le canevas à chaque mouvement de souris. Si le suivi y répondait,
    # il tournerait en concurrence avec mouseMoveEvent.
    app = monter(chemin_app, methodes)
    app.horsSynchronisation = False
    app.suivreCanevasHorsSync()
    verifier(
        echecs,
        not app.graphWindowLeft.recadrages,
        "navigation synchronisée : %d recadrage(s) alors que le suivi ne doit "
        "pas répondre",
        len(app.graphWindowLeft.recadrages),
    )

    app = monter(chemin_app, methodes)
    app.canevasPiloteParLExtension = True
    app.suivreCanevasHorsSync()
    verifier(
        echecs,
        not app.graphWindowLeft.recadrages,
        "emprise posée par l'extension : le suivi la reprend au lieu de sortir",
    )

    for attribut, valeur, libelle in (
        ("isLoadingPair", True, "chargement en cours"),
        ("enableShow", False, "session sans affichage"),
        ("cursorAltitude", None, "altitude indéterminée"),
    ):
        app = monter(chemin_app, methodes)
        setattr(app, attribut, valeur)
        app.suivreCanevasHorsSync()
        verifier(
            echecs,
            not app.graphWindowLeft.recadrages,
            "%s : le suivi recadre les vues au lieu de sortir",
            libelle,
        )

    app = monter(chemin_app, methodes)
    del app.graphWindowLeft
    app.suivreCanevasHorsSync()
    verifier(echecs, True, "fenêtres démontées : aucune levée")

    # La décision de modèle rejoue les gardes : une minuterie partie avant un
    # chargement ne doit pas charger par-dessus.
    app = monter(chemin_app, methodes)
    app.dernierPointImageSuivi = PointBouchon(10.0, 10.0)
    app.isLoadingPair = True
    app.deciderModeleApresSuivi()
    verifier(
        echecs,
        not app.decisions,
        "décision pendant un chargement : %d décision(s) au lieu d'aucune",
        len(app.decisions),
    )

    return echecs, "6 gardes du récepteur et 1 de la décision"


def casRecadrage(chemin_app):
    """L'échelle suit le canevas, ne dérive pas, et la croix reste en place."""
    echecs = []
    methodes = (
        "suivreCanevasHorsSync",
        "recadrerVuesSurCanevas",
        "deciderModeleApresSuivi",
    )

    app = monter(chemin_app, methodes)
    app.canvas._uniteCarte = TAILLE_PIXEL_SOL / 2
    app.suivreCanevasHorsSync()
    verifier(
        echecs,
        app.currentScale == 2.0,
        "échelle : %r au lieu de 2.0 pour un canevas deux fois plus serré",
        app.currentScale,
    )
    verifier(
        echecs,
        len(app.graphWindowLeft.recadrages) == 1
        and len(app.graphWindowRight.recadrages) == 1,
        "les deux vues doivent être recadrées une fois chacune",
    )
    verifier(
        echecs,
        app.graphWindowLeft.recadrages[0][1] == app.currentScale,
        "l'échelle transmise à la vue n'est pas celle qui vient d'être calculée",
    )

    # Un déplacement pur laisse l'unité de carte inchangée : la division rend
    # la même valeur, et l'égalité doit être exacte. Une dérive signalerait un
    # calcul qui s'appuie sur son propre résultat.
    depart = app.currentScale
    for pas in range(1, 21):
        app.canvas.deplacer(pas * 10.0, 0.0)
        app.suivreCanevasHorsSync()
    verifier(
        echecs,
        app.currentScale == depart,
        "échelle dérivée après 20 déplacements : %r au lieu de %r",
        app.currentScale,
        depart,
    )

    for cote, fenetre in (
        ("gauche", app.graphWindowLeft),
        ("droite", app.graphWindowRight),
    ):
        verifier(
            echecs,
            all(not recadrage[2] for recadrage in fenetre.recadrages),
            "vue %s : la croix est recentrée alors qu'elle marque un point de l'image",
            cote,
        )

    return echecs, "échelle, vues recadrées, croix laissée en place"


def casBoucleEtBornage(chemin_app):
    """La rétroaction est coupée, et le déplacement continu décide une fois."""
    echecs = []
    methodes = (
        "suivreCanevasHorsSync",
        "recadrerVuesSurCanevas",
        "deciderModeleApresSuivi",
        "setExtent2Canvas",
    )

    # setExtent2Canvas pousse la vue vers le canevas, qui émet extentsChanged :
    # sans le drapeau, le recadrage repartirait sur notre propre emprise.
    app = monter(chemin_app, methodes)
    app.canvas.surChangementEmprise = app.suivreCanevasHorsSync
    app.setExtent2Canvas()
    verifier(
        echecs,
        not app.graphWindowLeft.recadrages,
        "boucle non coupée : %d recadrage(s) provoqué(s) par setExtent2Canvas",
        len(app.graphWindowLeft.recadrages),
    )
    verifier(
        echecs,
        app.canevasPiloteParLExtension is False,
        "le drapeau reste levé après setExtent2Canvas : tout suivi ultérieur "
        "serait ignoré",
    )

    # Quarante pas d'un déplacement continu : les vues suivent à chaque pas,
    # la décision de modèle n'est prise qu'à l'arrêt, sur la dernière position.
    app = monter(chemin_app, methodes)
    for pas in range(1, 41):
        app.canvas.deplacer(pas * 100.0, 0.0)
        app.suivreCanevasHorsSync()

    verifier(
        echecs,
        len(app.graphWindowLeft.recadrages) == 40,
        "déplacement continu : %d recadrage(s) au lieu de 40, le suivi des "
        "vues ne doit pas être bridé",
        len(app.graphWindowLeft.recadrages),
    )
    verifier(
        echecs,
        not app.decisions,
        "déplacement continu : %d décision(s) de modèle avant l'arrêt",
        len(app.decisions),
    )
    verifier(
        echecs,
        len(app.minuterieModele.demarrages) == 40,
        "minuterie : %d démarrage(s) au lieu de 40",
        len(app.minuterieModele.demarrages),
    )
    verifier(
        echecs,
        set(app.minuterieModele.demarrages) == {DELAI_MODELE_MS},
        "le délai posé n'est pas celui de config.py : %r",
        sorted(set(app.minuterieModele.demarrages)),
    )

    app.minuterieModele.declencher()
    verifier(
        echecs,
        len(app.decisions) == 1,
        "arrêt : %d décision(s) de modèle au lieu d'une seule",
        len(app.decisions),
    )
    if app.decisions:
        _px, _py, coord = app.decisions[0]
        verifier(
            echecs,
            coord == (4000.0, 0.0),
            "la décision porte sur %r au lieu de la dernière position atteinte",
            coord,
        )

    return echecs, "boucle coupée, 40 recadrages pour 1 chargement"


def casGardesPermanentes(chemin_app):
    """Les formes que la correction interdit de voir revenir."""
    echecs = []
    source = io.open(chemin_app, encoding="utf-8").read()

    # La connexion au canevas ne doit pas retourner dans setConnection() : le
    # canevas est un singleton de QGIS, et setConnection() est rejouée à
    # chaque ouverture de session.
    setConnection = methode_de_classe(chemin_app, "stereoPhoto", "setConnection")
    verifier(echecs, setConnection is not None, "setConnection introuvable")
    if setConnection is not None:
        connexions = [
            n
            for n in ast.walk(setConnection)
            if isinstance(n, ast.Attribute) and n.attr == "extentsChanged"
        ]
        verifier(
            echecs,
            not connexions,
            "extentsChanged connecté dans setConnection : les connexions "
            "s'empileraient d'une par session",
        )

    init = methode_de_classe(chemin_app, "stereoPhoto", "__init__")
    verifier(echecs, init is not None, "__init__ introuvable")
    if init is not None:
        connexions = [
            n
            for n in ast.walk(init)
            if isinstance(n, ast.Attribute) and n.attr == "extentsChanged"
        ]
        verifier(
            echecs,
            connexions,
            "aucune connexion à extentsChanged dans __init__ : le suivi du "
            "canevas ne serait branché nulle part",
        )

    # Les deux signaux retirés ne doivent pas revenir : ils feraient deux
    # recadrages par geste, sans couvrir les gestes natifs de QGIS.
    chemin_outil = os.path.join(os.path.dirname(chemin_app), "horsSyncQgsMapTool.py")
    source_outil = io.open(chemin_outil, encoding="utf-8").read()
    for signal in ("panDemande", "zoomDemande"):
        verifier(
            echecs,
            signal not in source_outil and signal not in source,
            "le signal %s est de retour : le recadrage se ferait deux fois par geste",
            signal,
        )

    # loadNewPair ne doit pas repousser le canevas hors synchronisation : les
    # vues y suivent le canevas, elles ne le commandent plus.
    loadNewPair = methode_de_classe(chemin_app, "stereoPhoto", "loadNewPair")
    verifier(echecs, loadNewPair is not None, "loadNewPair introuvable")
    if loadNewPair is not None:
        appels = [
            n
            for n in ast.walk(loadNewPair)
            if isinstance(n, ast.Attribute) and n.attr == "setExtent2Canvas"
        ]
        verifier(
            echecs,
            appels,
            "loadNewPair n'appelle plus setExtent2Canvas : le canevas ne "
            "suivrait plus la paire en navigation synchronisée",
        )
        # Ensemble et non liste : un appel placé sous deux conditions
        # imbriquées sur horsSynchronisation ne compte qu'une fois.
        sousCondition = set()
        for noeud in ast.walk(loadNewPair):
            if not isinstance(noeud, ast.If):
                continue
            nomsTestes = {
                n.attr for n in ast.walk(noeud.test) if isinstance(n, ast.Attribute)
            }
            if "horsSynchronisation" not in nomsTestes:
                continue
            sousCondition.update(
                id(n)
                for n in ast.walk(noeud)
                if isinstance(n, ast.Attribute) and n.attr == "setExtent2Canvas"
            )
        verifier(
            echecs,
            len(sousCondition) == len(appels),
            "setExtent2Canvas est appelée hors d'une condition sur "
            "horsSynchronisation : la rétroaction reviendrait",
        )

    # Le canevas survit à l'extension : une instance déchargée qui reste
    # branchée tire sur des objets en cours de démolition, et les instances
    # s'empilent à chaque rechargement de l'extension.
    unload = methode_de_classe(chemin_app, "stereoPhoto", "unload")
    verifier(echecs, unload is not None, "unload introuvable")
    if unload is not None:
        ruptures = [
            n
            for n in ast.walk(unload)
            if isinstance(n, ast.Attribute) and n.attr == "disconnect"
        ]
        noms = {
            n.attr
            for rupture in ruptures
            for n in ast.walk(rupture)
            if isinstance(n, ast.Attribute)
        }
        verifier(
            echecs,
            "extentsChanged" in noms,
            "unload ne rompt pas le suivi du canevas : le récepteur d'une "
            "instance déchargée resterait branché",
        )
        arrets = [
            n
            for n in ast.walk(unload)
            if isinstance(n, ast.Attribute) and n.attr == "minuterieModele"
        ]
        verifier(
            echecs,
            arrets,
            "unload n'arrête pas la minuterie de décision de modèle",
        )

    # Le drapeau doit être relâché par finally, et non à la suite des appels :
    # une levée du canevas laisserait le suivi éteint pour la session.
    setExtent = methode_de_classe(chemin_app, "stereoPhoto", "setExtent2Canvas")
    verifier(echecs, setExtent is not None, "setExtent2Canvas introuvable")
    if setExtent is not None:
        essais = [n for n in ast.walk(setExtent) if isinstance(n, ast.Try)]
        relache = any(
            isinstance(n, ast.Attribute) and n.attr == "canevasPiloteParLExtension"
            for essai in essais
            for n in ast.walk(ast.Module(body=essai.finalbody, type_ignores=[]))
        )
        verifier(
            echecs,
            relache,
            "le drapeau de commande du canevas n'est pas relâché par finally",
        )

    return echecs, "connexion, signaux retirés, canevas non repoussé, finally"


CAS = (
    ("gardes du récepteur", casGardesDuRecepteur),
    ("recadrage des vues", casRecadrage),
    ("boucle et bornage des chargements", casBoucleEtBornage),
    ("gardes permanentes", casGardesPermanentes),
)


def executer(source):
    chemin_app = os.path.join(source, "stereoPhoto.py")
    print("Modules testés : %s" % source)
    print()

    total = []
    for libelle, fonction in CAS:
        echecs, note = fonction(chemin_app)
        total.extend(echecs)
        print("%-6s %-44s %s" % ("OK" if not echecs else "ECHEC", libelle, note))
        for echec in echecs:
            print("       %s" % echec)

    print()
    if total:
        print("%d écart(s) relevé(s)." % len(total))
        return 1
    print("Les vues suivent le canevas, sans boucle ni chargement en chaîne.")
    return 0


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    sys.exit(executer(source))
