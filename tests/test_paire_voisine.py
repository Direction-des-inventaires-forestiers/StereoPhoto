# -*- coding: utf-8 -*-
"""Test du choix de la paire voisine au changement de modèle.

Le changement de modèle chargeait la paire voisine sans vérifier qu'elle
couvrait la position de la croix. Deux cas ont été constatés le 2026-11-19, en
navigation synchronisée :

- au coin d'un bloc, un bord sans voisin était sauté et le bord suivant
  chargeait un voisin à 2 km de la position ;
- vers le bas, la paire était formée de la photo voisine la plus à l'ouest :
  058/059, alors que la croix était dans 059 et 060, pas dans 058.

Dans les deux cas, setStartingView() se repliait sur le centre de l'image et le
zoom par défaut. La paire est maintenant choisie pour que ses deux photos
couvrent la position, et rien ne se charge si aucune ne la couvre.

Cinq familles de cas :

1. `calculNextPairWithPos()` : une paire voisine qui couvre la position est
   chargée, une qui ne la couvre pas ne l'est pas.
2. `paireCouvrante()` : le constat du 2026-11-19, sur les emprises du dossier.
3. `paireCouvrante()` exclut la paire affichée. Elle couvre la position par
   construction, la croix n'ayant quitté que son cadrage, et la retenir la
   rechargeait à chaque mouvement sans jamais avancer.
4. Garde permanente, par analyse syntaxique : `findNextPair()` ne désactive
   pas l'outil de navigation avant de savoir s'il y a une paire. Elle sortait
   sans le réactiver, et la navigation cessait de répondre.
5. Le cache de `voisinagePhoto()` est vidé à chaque dossier lu : sa clé était
   l'adresse du dictionnaire des photos, qui peut être réutilisée.

Les méthodes sont extraites du fichier source par analyse syntaxique, puis
exécutées avec des bouchons. Ni Qt ni QGIS ne sont importés.

Usage :
    python tests/test_paire_voisine.py [chemin/vers/src]

Sans argument, les modules testés sont ceux de `src/`, résolus depuis la racine
du dépôt. Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import math
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")


def lire_arbre(chemin):
    return ast.parse(io.open(chemin, encoding="utf-8").read())


def classe_stereo(chemin):
    for noeud in ast.walk(lire_arbre(chemin)):
        if isinstance(noeud, ast.ClassDef) and noeud.name == "stereoPhoto":
            return noeud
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


class Gestionnaire:
    """Photo d'échelle 1 px pour 0,5 m, origine décalée : coordToPixel linéaire."""

    kappa = 0.0

    def __init__(self, origine):
        self.origine = origine

    def coordToPixel(self, coord, altitude):
        return (
            (coord[0] - self.origine[0]) / 0.5,
            (self.origine[1] - coord[1]) / 0.5,
        )


def preparer(dossier_source):
    """Rend une classe d'application portant les méthodes testées."""
    chemin_app = os.path.join(dossier_source, "stereoPhoto.py")

    orientation = os.path.join(dossier_source, "orientationModele.py")
    espaceOrientation = {}
    exec(
        compile(io.open(orientation, encoding="utf-8").read(), orientation, "exec"),
        espaceOrientation,
    )
    # coordSurUnModele() est extraite seule : gestionDossier importe GDAL et
    # QGIS, absents du banc.
    gestion = os.path.join(dossier_source, "gestionDossier.py")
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
        "math": math,
        "directionsCandidates": espaceOrientation["directionsCandidates"],
        "coordSurUnModele": espaceGestion["coordSurUnModele"],
        "PAR_CAMERA_ORIENTATION_TOLERANCE_DEG": 20,
    }
    voulues = (
        "bordFranchi",
        "voisinsDisponibles",
        "identifiantsDirection",
        "paireCouvrante",
        "directionCouvrante",
        "calculNextPairWithPos",
    )
    corps = [
        n
        for n in classe_stereo(chemin_app).body
        if isinstance(n, ast.FunctionDef) and n.name in voulues
    ]
    manquantes = set(voulues) - {n.name for n in corps}
    if manquantes:
        raise AssertionError(
            "méthode(s) absente(s) : %s" % ", ".join(sorted(manquantes))
        )
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)

    class Application:
        def __init__(self, voisin):
            self.cursorAltitude = 450.0
            self.leftPictureManager = Gestionnaire((299000.0, 5401000.0))
            # Cadrage de 4000 px de côté : marge de 2 %, soit 80 px.
            self.realCropValueLeft = (0, 0, 4000, 4000)
            self.leftPicSize = (4000, 4000)
            self.leftParID, self.rightParID = "courante", "courante_d"
            self.currentUpID = self.currentDownID = bool(voisin)
            self.currentLeftID = self.currentRightID = bool(voisin)
            # Emprises (centre x, centre y, xmin, ymin, xmax, ymax). « proche »
            # couvre le terrain au nord de la croix, « loin » est décalé de
            # 10 km. Chaque voisin forme sa paire avec une photo de même emprise.
            self.currentParDict = {
                "proche": (300000, 5401500, 299000, 5400500, 301000, 5402500),
                "proche_d": (300000, 5401500, 299000, 5400500, 301000, 5402500),
                "loin": (310000, 5401500, 309000, 5400500, 311000, 5402500),
                "loin_d": (310000, 5401500, 309000, 5400500, 311000, 5402500),
            }
            entree = (voisin, 0.5, 0.0) if voisin else None
            self.infoNeighbors = {
                "left": entree,
                "right": entree,
                "up": [entree] if voisin else [],
                "down": [entree] if voisin else [],
            }
            self.chargements = []

        def voisinagePhoto(self, photo):
            return {"leftPic": (None, 0.0), "rightPic": (photo + "_d", 0.0)}

        def findNextPair(self, direction, paire=None):
            self.chargements.append((direction, paire))

    for nom in voulues:
        setattr(Application, nom, espace[nom])
    return Application, chemin_app


def cas_chargement(Application):
    echecs = []

    def verifier(voisin, attendu):
        app = Application(voisin)
        # 20 px au-delà de la marge du haut de l'image.
        coord = (300000.0, 5400990.0)
        px, py = app.leftPictureManager.coordToPixel(coord, app.cursorAltitude)
        point = Point(px, py)
        rangeX, rangeY, _ = app.bordFranchi(point)
        app.calculNextPairWithPos(rangeX, rangeY, point, coord)
        assert app.chargements == attendu, "chargements : %s" % app.chargements

    noter(
        echecs,
        "paire voisine qui couvre la position : chargée",
        lambda: verifier("proche", [("U", ("proche", "proche_d"))]),
    )
    noter(
        echecs,
        "paire voisine qui ne couvre pas : pas chargée",
        lambda: verifier("loin", []),
    )
    noter(echecs, "aucun voisin : rien ne se charge", lambda: verifier(None, []))
    return echecs


def cas_coin(Application):
    """Au coin d'un modèle, les deux bords franchis sont essayés.

    Croix à 20 px du coin haut-gauche, au-delà des deux marges : nord en haut,
    xMin mène à L et yMin à U, L étant essayé en premier. Seul le premier bord
    l'était : quand la paire de L ne couvrait pas la position, rien ne se
    chargeait, même si celle de U la couvrait. Relevé à la revue du Sprint B.
    """
    echecs = []
    coord = (299010.0, 5400990.0)

    def verifier(gauche, haut, attendu):
        app = Application("proche")
        app.infoNeighbors["left"] = (gauche, 0.5, 0.0)
        app.infoNeighbors["up"] = [(haut, 0.5, 0.0)]
        px, py = app.leftPictureManager.coordToPixel(coord, app.cursorAltitude)
        point = Point(px, py)
        rangeX, rangeY, _ = app.bordFranchi(point)
        app.calculNextPairWithPos(rangeX, rangeY, point, coord)
        assert app.chargements == attendu, "chargements : %s" % app.chargements

    noter(
        echecs,
        "coin : paire du 1er bord hors position, celle du 2e retenue",
        lambda: verifier("loin", "proche", [("U", ("proche", "proche_d"))]),
    )
    noter(
        echecs,
        "coin : les deux couvrent, le 1er bord garde la priorité",
        lambda: verifier("proche", "proche", [("L", ("proche", "proche_d"))]),
    )
    noter(
        echecs,
        "coin : aucune ne couvre, rien ne se charge",
        lambda: verifier("loin", "loin", []),
    )
    return echecs


def cas_constat(Application):
    """Vers le bas depuis q16033_159, emprises du dossier.

    Deux photos voisines, 059 et 058. La croix en x 377 798 est dans 059 et
    dans 060, pas dans 058 : c'est 059/060 qu'il faut charger, et non 058/059
    que donnait la photo la plus à l'ouest.
    """
    echecs = []

    def verifier():
        app = Application("proche")
        app.currentParDict = {
            "q16033_058_rgb": (375451, 5394850, 373754, 5392254, 377147, 5397447),
            "q16033_059_rgb": (376811, 5394865, 375114, 5392268, 378507, 5397461),
            "q16033_060_rgb": (378173, 5394883, 376476, 5392287, 379869, 5397480),
        }
        app.infoNeighbors["down"] = [
            ("q16033_059_rgb", 0.31, -3500.7),
            ("q16033_058_rgb", 0.21, -3515.2),
        ]
        ligne = {
            "q16033_058_rgb": (None, "q16033_059_rgb"),
            "q16033_059_rgb": ("q16033_058_rgb", "q16033_060_rgb"),
        }
        app.voisinagePhoto = lambda photo: {
            "leftPic": (ligne[photo][0], 0.0),
            "rightPic": (ligne[photo][1], 0.0),
        }
        paire = app.paireCouvrante("D", (377798.0, 5395752.4))
        assert paire == ("q16033_059_rgb", "q16033_060_rgb"), "paire : %s" % (paire,)

    noter(echecs, "constat du 2026-11-19 : la paire 059/060 est retenue", verifier)
    return echecs


def cas_paire_courante(Application):
    echecs = []
    coord = (300000.0, 5401600.0)

    def seule_candidate():
        app = Application("proche")
        app.leftParID, app.rightParID = "proche", "proche_d"
        paire = app.paireCouvrante("U", coord)
        assert paire is None, "paire courante retenue : %s" % (paire,)

    def autre_candidate():
        app = Application("proche")
        app.leftParID, app.rightParID = "proche", "proche_d"
        # La photo a aussi une voisine de ligne à gauche, qui forme une autre
        # paire couvrant la position, plus loin par le milieu des centres.
        app.currentParDict["proche_g"] = (
            299500,
            5401500,
            298500,
            5400500,
            301000,
            5402500,
        )
        app.voisinagePhoto = lambda photo: {
            "leftPic": ("proche_g", 0.0),
            "rightPic": ("proche_d", 0.0),
        }
        paire = app.paireCouvrante("U", coord)
        assert paire == ("proche_g", "proche"), "paire : %s" % (paire,)

    noter(echecs, "paire courante seule candidate : rien", seule_candidate)
    noter(echecs, "paire courante exclue, l'autre retenue", autre_candidate)
    return echecs


def cas_cache(chemin_app):
    echecs = []
    methodes = {
        n.name: n
        for n in classe_stereo(chemin_app).body
        if isinstance(n, ast.FunctionDef)
    }

    def vide_au_dossier():
        corps = methodes["newPictureFile"]
        lecture = next(
            n.lineno
            for n in ast.walk(corps)
            if isinstance(n, ast.Assign)
            and "self.currentParDict" in ast.unparse(n.targets[0])
        )
        vidage = [
            n.lineno
            for n in ast.walk(corps)
            if isinstance(n, ast.Assign)
            and ast.unparse(n.targets[0]) == "self.cacheVoisinage"
            and ast.unparse(n.value) == "{}"
        ]
        assert vidage and vidage[0] > lecture, (
            "newPictureFile() ne vide pas cacheVoisinage après la lecture du dossier"
        )

    def sans_adresse():
        source = ast.unparse(methodes["voisinagePhoto"])
        assert "id(" not in source, "la clé du cache dépend encore d'une adresse"

    noter(echecs, "cache du voisinage vidé à chaque dossier lu", vide_au_dossier)
    noter(echecs, "clé du cache sans adresse mémoire", sans_adresse)
    return echecs


def cas_garde(chemin_app):
    echecs = []

    def verifier():
        corps = next(
            n
            for n in classe_stereo(chemin_app).body
            if isinstance(n, ast.FunctionDef) and n.name == "findNextPair"
        )
        sortie = next(
            n.lineno
            for n in ast.walk(corps)
            if isinstance(n, ast.If)
            and "newID is None" in ast.unparse(n.test)
            and any(isinstance(x, ast.Return) for x in n.body)
        )
        desactivation = next(
            n.lineno
            for n in ast.walk(corps)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "deactivateMapTool"
        )
        assert sortie < desactivation, (
            "findNextPair() désactive l'outil avant de savoir s'il y a une paire"
        )

    noter(echecs, "findNextPair() : pas de désactivation sans paire", verifier)
    return echecs


def executer(dossier_source):
    Application, chemin_app = preparer(dossier_source)
    return (
        cas_chargement(Application)
        + cas_coin(Application)
        + cas_constat(Application)
        + cas_paire_courante(Application)
        + cas_garde(chemin_app)
        + cas_cache(chemin_app)
    )


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    print("Modules testés : %s\n" % source)
    problemes = executer(source)
    if problemes:
        print("\n%d scénario(s) en échec." % len(problemes))
        sys.exit(1)
    print("\nLa paire voisine chargée couvre la position de la croix.")
