# -*- coding: utf-8 -*-
"""Test du choix de la paire quand la vue sort du modèle affiché.

Le changement de modèle ne savait répondre qu'un voisin : `calculNextPairWithPos`
délègue à la table d'orientation, qui rend une direction et rien d'autre.
C'est juste pour un déplacement continu, qui franchit les bords l'un après
l'autre, et faux pour un saut, où la vue atterrit à plusieurs modèles de
distance et où le voisin du modèle quitté n'a plus rien à voir avec ce que le
photo-interprète regarde.

L'arbitrage se fait sur la position terrain du centre de la vue : dans
l'emprise d'un voisin, c'est le chemin d'avant, avec son choix par orientation
de caméra ; ailleurs, c'est la recherche sur tout le dossier, celle que fait le
bouton « Trouver la paire avec QGIS ».

Trois familles de cas :

1. L'appartenance à une emprise, fonction pure de `gestionDossier`.
2. L'arbitrage : voisin, saut, et le cas où rien ne doit se charger.
3. Le chargement à une position : ce qu'il mémorise pour l'ouverture de la
   nouvelle paire, son seuil, et le silence qu'il garde là où le bouton parle.

Les fonctions et les méthodes sont extraites par analyse syntaxique : ni Qt, ni
QGIS, ni GDAL ne sont importés.

Usage :
    python tests/test_choix_paire_hors_sync.py [chemin/vers/src]

Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import math
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")

FONCTIONS_DOSSIER = (
    "identifiantsVoisins",
    "coordSurUnModele",
    "findPairWithCoord",
    "numeroPhoto",
)

# Photos d'essai : trois lignes de vol de huit photos, emprise de 600 m de côté
# pour un espacement de 300 m, donc un recouvrement comme au vol réel. Les
# emprises de deux photos voisines se touchent : un modèle « lointain » doit
# être pris à plus de deux crans pour sortir de toutes celles du voisinage.
PAS_M = 300.0
DEMI_EMPRISE_M = 300.0


def verifier(echecs, condition, message, *args):
    """Accumule un écart au lieu de lever, pour tout relever d'un coup."""
    if not condition:
        echecs.append(message % args if args else message)


def lire_constante(chemin, nom):
    """Valeur d'une constante de module, prise au fichier et non recopiée."""
    for noeud in ast.parse(io.open(chemin, encoding="utf-8").read()).body:
        if isinstance(noeud, ast.Assign) and isinstance(noeud.value, ast.Constant):
            for cible in noeud.targets:
                if isinstance(cible, ast.Name) and cible.id == nom:
                    return noeud.value.value
    raise AssertionError("constante %s introuvable dans %s" % (nom, chemin))


class JournalBouchon:
    def __init__(self):
        self.lignes = []

    def _noter(self, msg, *a):
        self.lignes.append(msg % a if a else msg)

    debug = _noter
    info = _noter
    warning = _noter


def extraire_fonctions(chemin, voulues):
    """Retourne les fonctions voulues du module, isolées de leurs imports."""
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    corps = [
        n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name in voulues
    ]
    manquantes = set(voulues) - {n.name for n in corps}
    if manquantes:
        raise AssertionError(
            "fonctions introuvables : %s" % ", ".join(sorted(manquantes))
        )

    espace = {
        "math": math,
        "_journal": JournalBouchon(),
        "PAR_PAIR_PROXIMITY_BUFFER_M": 500,
    }
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return espace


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


def bloc_de_photos():
    """Trois lignes de vol de cinq photos, avec leur emprise au sol."""
    parDict = {}
    for ligne in range(3):
        for numero in range(8):
            x0 = 400000.0 + numero * PAS_M
            y0 = 5390000.0 + ligne * PAS_M
            parDict["q16033_%d%02d_rgb" % (ligne, numero)] = (
                x0,
                y0,
                x0 - DEMI_EMPRISE_M,
                y0 - DEMI_EMPRISE_M,
                x0 + DEMI_EMPRISE_M,
                y0 + DEMI_EMPRISE_M,
            )
    return parDict


PHOTOS = bloc_de_photos()
COURANTE = "q16033_101_rgb"
VOISINE_DROITE = "q16033_102_rgb"
LOINTAINE = "q16033_106_rgb"

# Voisinage de la photo courante, dans la forme que rend get_neighbors_and_pairs.
VOISINS = {
    "leftPic": ("q16033_100_rgb", 0.5),
    "rightPic": (VOISINE_DROITE, 0.5),
    "left": ("q16033_100_rgb", 0.5, PAS_M),
    "right": (VOISINE_DROITE, 0.5, PAS_M),
    "up": [("q16033_201_rgb", 0.5, PAS_M)],
    "down": [("q16033_001_rgb", 0.5, -PAS_M)],
}


class PointBouchon:
    def __init__(self, x=0.0, y=0.0):
        self._x = float(x)
        self._y = float(y)

    def x(self):
        return self._x

    def y(self):
        return self._y


class CanevasBouchon:
    def __init__(self, uniteCarte=0.5, emprise=(1000.0, 800.0)):
        self._uniteCarte = uniteCarte
        self._emprise = emprise

    def mapUnitsPerPixel(self):
        return self._uniteCarte

    def extent(self):
        return self

    def width(self):
        return self._emprise[0]

    def height(self):
        return self._emprise[1]

    def xMinimum(self):
        return PHOTOS[COURANTE][0] - self._emprise[0] / 2

    def yMinimum(self):
        return PHOTOS[COURANTE][1] - self._emprise[1] / 2


class ApplicationBouchon:
    """Porte le strict nécessaire aux méthodes extraites."""

    def __init__(self):
        self.canvas = CanevasBouchon()
        self.currentParDict = PHOTOS
        self.infoNeighbors = VOISINS
        self.journal = JournalBouchon()

        self.enableShow = True
        self.leftParID = COURANTE
        self.rightParID = COURANTE + "_d"
        self.buttonPosition = None
        self.buttonMapUnit = None
        self.scrAccepte = True

        # Cadrage de la photo gauche, en pixels, et sa taille.
        self.realCropValueLeft = (0, 0, 1000, 1000)
        self.leftPicSize = (1000, 1000)

        # Photos sans voisine de ligne : elles ne forment aucune paire.
        self.photosIsolees = set()

        self.appels = []

    def voisinagePhoto(self, identifiant):
        if identifiant in self.photosIsolees:
            return {"leftPic": (None, 0.0), "rightPic": (None, 0.0)}
        return {"leftPic": (None, 0.0), "rightPic": (identifiant + "_d", 0.0)}

    def verifierScrProjet(self):
        return self.scrAccepte

    def setPairWithPARId(self, identifiant, second=None):
        self.appels.append(("setPairWithPARId", identifiant))

    def loadNewPair(self, ignoreMapTool=False):
        self.appels.append(("loadNewPair", ignoreMapTool))

    def calculNextPairWithPos(self, rangeX, rangeY, qpoint, coord=None):
        self.appels.append(("calculNextPairWithPos", qpoint.x(), qpoint.y(), coord))

    # Remplacées à l'assemblage par les méthodes extraites.
    def bordFranchi(self, pointImageGauche):
        raise AssertionError("méthode non montée")

    def changerModeleSiBordFranchi(self, pointImageGauche, coordCentre=None):
        raise AssertionError("méthode non montée")

    def chargerPaireAPosition(
        self, coordCentre, ignoreMapTool=False, rechargerCourante=True
    ):
        raise AssertionError("méthode non montée")

    def findPairWithPosition(self):
        raise AssertionError("méthode non montée")


def monter(chemin_app, methodes_voulues, alertes, seuil, espace_dossier):
    """Monte les méthodes demandées sur le bouchon d'application."""

    def avertir_utilisateur(message, *args, **kwargs):
        alertes.append(message)

    espace = {
        "QPointF": PointBouchon,
        "avertir_utilisateur": avertir_utilisateur,
        "RECHERCHE_PAIRE_DISTANCE_MAX_M": seuil,
        "findPairWithCoord": espace_dossier["findPairWithCoord"],
        "identifiantsVoisins": espace_dossier["identifiantsVoisins"],
        "coordSurUnModele": espace_dossier["coordSurUnModele"],
    }
    methodes = extraire_methodes(chemin_app, "stereoPhoto", methodes_voulues, espace)

    app = ApplicationBouchon()
    for nom, fonction in methodes.items():
        setattr(app, nom, fonction.__get__(app, ApplicationBouchon))
    return app


def casAppartenance(chemin_dossier):
    """La coordonnée tombe-t-elle sur un des modèles nommés ?"""
    echecs = []
    espace = extraire_fonctions(chemin_dossier, FONCTIONS_DOSSIER)
    identifiantsVoisins = espace["identifiantsVoisins"]
    coordSurUnModele = espace["coordSurUnModele"]

    noms = identifiantsVoisins(VOISINS)
    verifier(
        echecs,
        sorted(noms)
        == sorted(
            ["q16033_100_rgb", VOISINE_DROITE, "q16033_201_rgb", "q16033_001_rgb"]
        ),
        "voisins relevés : %r",
        sorted(noms),
    )

    # Une direction sans voisin donne None, et ne doit pas entrer dans la liste.
    sansVoisin = dict(VOISINS, left=(None, 0, math.inf), up=[])
    noms = identifiantsVoisins(sansVoisin)
    verifier(
        echecs,
        None not in noms and len(noms) == 2,
        "bord de bloc : %r au lieu des deux voisins existants",
        noms,
    )

    centreVoisine = (PHOTOS[VOISINE_DROITE][0], PHOTOS[VOISINE_DROITE][1])
    verifier(
        echecs,
        coordSurUnModele(PHOTOS, identifiantsVoisins(VOISINS), centreVoisine),
        "le centre du voisin de droite n'est pas reconnu dans son emprise",
    )

    centreLointaine = (PHOTOS[LOINTAINE][0], PHOTOS[LOINTAINE][1])
    verifier(
        echecs,
        not coordSurUnModele(PHOTOS, identifiantsVoisins(VOISINS), centreLointaine),
        "un modèle à trois paires de distance est pris pour un voisin",
    )

    # Les bornes appartiennent à l'emprise, et un pixel au-delà n'en est plus.
    bbox = PHOTOS[VOISINE_DROITE]
    verifier(
        echecs,
        coordSurUnModele(PHOTOS, [VOISINE_DROITE], (bbox[2], bbox[3])),
        "le coin de l'emprise est exclu alors qu'il en fait partie",
    )
    verifier(
        echecs,
        not coordSurUnModele(PHOTOS, [VOISINE_DROITE], (bbox[4] + 1.0, bbox[5])),
        "un point hors de l'emprise est accepté",
    )

    # Un identifiant absent du dictionnaire ne doit pas lever.
    verifier(
        echecs,
        not coordSurUnModele(PHOTOS, ["inconnue"], centreVoisine),
        "un identifiant absent du dictionnaire est accepté",
    )

    return echecs, "voisins relevés, emprise et ses bornes"


def casArbitrage(chemin_app, chemin_dossier, seuil):
    """Voisin, saut, ou rien, selon la position du centre de la vue."""
    echecs = []
    espace_dossier = extraire_fonctions(chemin_dossier, FONCTIONS_DOSSIER)
    methodes = (
        "bordFranchi",
        "changerModeleSiBordFranchi",
        "chargerPaireAPosition",
    )
    alertes = []

    # Centre dans le cadrage : rien ne se charge, quelle que soit la distance.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    app.changerModeleSiBordFranchi(
        PointBouchon(500.0, 500.0), (PHOTOS[LOINTAINE][0], PHOTOS[LOINTAINE][1])
    )
    verifier(
        echecs,
        not app.appels,
        "centre dans le cadrage : %r alors que rien ne doit se charger",
        app.appels,
    )

    # Bord franchi, centre sur un voisin : chemin d'avant, par orientation.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    centreVoisine = (PHOTOS[VOISINE_DROITE][0], PHOTOS[VOISINE_DROITE][1])
    app.changerModeleSiBordFranchi(PointBouchon(1000.0, 500.0), centreVoisine)
    verifier(
        echecs,
        [a[0] for a in app.appels] == ["calculNextPairWithPos"],
        "centre sur un voisin : %r au lieu du seul choix par orientation",
        [a[0] for a in app.appels],
    )
    verifier(
        echecs,
        app.buttonPosition is None,
        "le chemin du voisin pose buttonPosition : l'ouverture de la paire "
        "doit rester celle de la vue quittée",
    )
    # La position est transmise : sans elle, la paire voisine retenue est la
    # photo la plus à l'ouest et non celle qui couvre le centre (revue 3B.4).
    verifier(
        echecs,
        app.appels and app.appels[0][3] == centreVoisine,
        "centre sur un voisin : position non transmise au choix de la paire "
        "(%r), la paire couvrante n'est pas cherchée",
        app.appels[0][3] if app.appels else None,
    )

    # Bord franchi, centre à trois paires : recherche sur tout le dossier.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    centreLointaine = (PHOTOS[LOINTAINE][0], PHOTOS[LOINTAINE][1])
    del alertes[:]
    app.changerModeleSiBordFranchi(PointBouchon(1000.0, 500.0), centreLointaine)
    nomsAppeles = [a[0] for a in app.appels]
    verifier(
        echecs,
        "calculNextPairWithPos" not in nomsAppeles,
        "saut de trois paires : le voisin est chargé au lieu de la paire visée",
    )
    verifier(
        echecs,
        "setPairWithPARId" in nomsAppeles and "loadNewPair" in nomsAppeles,
        "saut de trois paires : %r, aucune paire chargée",
        nomsAppeles,
    )

    # Le saut vient du suivi : il garde l'état hors synchronisation. Sans le
    # drapeau, loadNewPair() ramenait aux photos (windowHandler("picture")).
    verifier(
        echecs,
        ("loadNewPair", True) in app.appels,
        "saut de trois paires : %r, le chargement fait sortir du hors-synchronisation",
        app.appels,
    )

    # La paire retenue est celle que donnerait le bouton sur la même position.
    attendu = espace_dossier["findPairWithCoord"](PHOTOS, centreLointaine)[0]
    retenue = next((a[1] for a in app.appels if a[0] == "setPairWithPARId"), None)
    verifier(
        echecs,
        retenue == attendu,
        "paire retenue %r, alors que le bouton donnerait %r sur la même vue",
        retenue,
        attendu,
    )
    verifier(
        echecs,
        not alertes,
        "le saut avertit l'utilisateur : un message par mouvement serait "
        "intenable pendant un déplacement",
    )

    # Au-delà du seuil : rien ne se charge, et toujours aucun message.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    del alertes[:]
    app.changerModeleSiBordFranchi(
        PointBouchon(1000.0, 500.0),
        (PHOTOS[COURANTE][0] + 10 * seuil, PHOTOS[COURANTE][1]),
    )
    verifier(
        echecs,
        not app.appels,
        "hors du bloc : %r alors que rien ne doit se charger",
        app.appels,
    )
    verifier(echecs, not alertes, "hors du bloc : le suivi avertit l'utilisateur")

    # Au-delà du bord du bloc, sous le seuil : la paire la plus proche est la
    # paire affichée. Le suivi la rechargeait à chaque arrêt du canevas.
    # Position au sud de la première ligne, sous une photo qui n'est voisine
    # ni de COURANTE ni de la paire affichée ; une paire différente y est
    # chargée, la paire affichée ne l'est pas.
    bord = "q16033_005_rgb"
    position = (PHOTOS[bord][0], PHOTOS[bord][3] - seuil / 20)
    assert espace_dossier["findPairWithCoord"](PHOTOS, position)[0] == bord
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    app.changerModeleSiBordFranchi(PointBouchon(500.0, 1500.0), position)
    verifier(
        echecs,
        ("loadNewPair", True) in app.appels,
        "bord du bloc, autre paire affichée : %r, rien ne se charge",
        app.appels,
    )
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    app.leftParID, app.rightParID = bord, bord + "_d"
    app.changerModeleSiBordFranchi(PointBouchon(500.0, 1500.0), position)
    verifier(
        echecs,
        not app.appels,
        "bord du bloc : %r, la paire affichée est rechargée",
        app.appels,
    )

    return echecs, "voisin, saut, cadrage tenu, hors du bloc"


def casChargementAPosition(chemin_app, chemin_dossier, seuil):
    """Ce que le chargement mémorise, son seuil, et le message du bouton."""
    echecs = []
    espace_dossier = extraire_fonctions(chemin_dossier, FONCTIONS_DOSSIER)
    methodes = ("chargerPaireAPosition", "findPairWithPosition")
    alertes = []

    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    centreVoisine = (PHOTOS[VOISINE_DROITE][0], PHOTOS[VOISINE_DROITE][1])
    charge = app.chargerPaireAPosition(centreVoisine)
    verifier(echecs, charge is True, "chargement refusé sur une position valide")
    verifier(
        echecs,
        app.buttonPosition == centreVoisine,
        "buttonPosition vaut %r : la nouvelle paire s'ouvrirait ailleurs que "
        "sur le point visé",
        app.buttonPosition,
    )
    verifier(
        echecs,
        app.buttonMapUnit == app.canvas.mapUnitsPerPixel(),
        "buttonMapUnit vaut %r : la paire s'ouvrirait à une autre échelle que "
        "celle du canevas",
        app.buttonMapUnit,
    )

    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    del alertes[:]
    charge = app.chargerPaireAPosition((PHOTOS[COURANTE][0] + 10 * seuil, 0.0))
    verifier(echecs, charge is False, "une position hors du bloc est acceptée")
    verifier(echecs, not app.appels, "une position hors du bloc charge une paire")
    verifier(echecs, not alertes, "le chargement à une position avertit lui-même")
    verifier(
        echecs,
        app.journal.lignes,
        "aucune trace au journal pour une position sans paire",
    )

    # Le bouton, lui, parle : c'est un geste explicite qui mérite une réponse.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    app.canvas._emprise = (10 * seuil, 10 * seuil)
    del alertes[:]
    app.findPairWithPosition()
    verifier(echecs, len(alertes) == 1, "vue trop large : %d message(s)", len(alertes))
    verifier(
        echecs,
        app.buttonPosition is None,
        "vue trop large : buttonPosition n'est pas remis à None",
    )
    verifier(echecs, not app.appels, "vue trop large : une paire est chargée")

    # Vue serrée et bien placée : le bouton charge et se tait.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    del alertes[:]
    app.findPairWithPosition()
    verifier(echecs, not alertes, "vue valide : le bouton avertit quand même")
    verifier(
        echecs,
        [a[0] for a in app.appels] == ["setPairWithPARId", "loadNewPair"],
        "vue valide : %r au lieu du chargement de la paire",
        [a[0] for a in app.appels],
    )
    verifier(
        echecs,
        ("loadNewPair", False) in app.appels,
        "bouton : %r, le chargement doit ramener aux photos",
        app.appels,
    )

    # Constat 3 : une photo isolée ne forme aucune paire. Le chargement est
    # refusé avant de toucher à la paire courante, sans quoi l'ouverture
    # chargeait un identifiant vide.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    app.photosIsolees = set(PHOTOS)
    del alertes[:]
    charge = app.chargerPaireAPosition(centreVoisine)
    verifier(echecs, charge is False, "photo isolée : la paire est dite retenue")
    verifier(
        echecs,
        not app.appels,
        "photo isolée : %r, la paire courante est remplacée",
        app.appels,
    )
    verifier(
        echecs,
        app.buttonPosition is None,
        "photo isolée : buttonPosition est posé sans paire à ouvrir",
    )

    # La garde du SCR reste sur le bouton seul.
    app = monter(chemin_app, methodes, alertes, seuil, espace_dossier)
    app.scrAccepte = False
    del alertes[:]
    app.findPairWithPosition()
    verifier(echecs, not app.appels, "SCR refusé : le bouton charge quand même")

    return echecs, "mémorisation, seuil, silence du suivi, message du bouton"


def casSeuilLuDeConfig(chemin_app, chemin_config):
    """Le seuil vit dans config.py, et nulle part ailleurs en littéral."""
    echecs = []
    seuil = lire_constante(chemin_config, "RECHERCHE_PAIRE_DISTANCE_MAX_M")
    verifier(
        echecs,
        isinstance(seuil, (int, float)) and seuil > 0,
        "seuil de recherche invalide : %r",
        seuil,
    )

    arbre = ast.parse(io.open(chemin_app, encoding="utf-8").read())
    litteraux = [
        n for n in ast.walk(arbre) if isinstance(n, ast.Constant) and n.value == seuil
    ]
    verifier(
        echecs,
        not litteraux,
        "la valeur du seuil est encore écrite en dur dans stereoPhoto.py, ligne(s) %s",
        ", ".join(str(n.lineno) for n in litteraux),
    )

    return echecs, "seuil de %g m, nommé dans config.py" % seuil


CAS_DOSSIER = (("appartenance à une emprise", casAppartenance),)


def executer(source):
    chemin_app = os.path.join(source, "stereoPhoto.py")
    chemin_dossier = os.path.join(source, "gestionDossier.py")
    chemin_config = os.path.join(source, "config.py")
    seuil = lire_constante(chemin_config, "RECHERCHE_PAIRE_DISTANCE_MAX_M")

    print("Modules testés : %s" % source)
    print()

    cas = (
        ("appartenance à une emprise", lambda: casAppartenance(chemin_dossier)),
        (
            "arbitrage voisin ou recherche globale",
            lambda: casArbitrage(chemin_app, chemin_dossier, seuil),
        ),
        (
            "chargement à une position",
            lambda: casChargementAPosition(chemin_app, chemin_dossier, seuil),
        ),
        ("seuil lu de config", lambda: casSeuilLuDeConfig(chemin_app, chemin_config)),
    )

    total = []
    for libelle, fonction in cas:
        echecs, note = fonction()
        total.extend(echecs)
        print("%-6s %-44s %s" % ("OK" if not echecs else "ECHEC", libelle, note))
        for echec in echecs:
            print("       %s" % echec)

    print()
    if total:
        print("%d écart(s) relevé(s)." % len(total))
        return 1
    print("La paire chargée est celle que la vue désigne.")
    return 0


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    sys.exit(executer(source))
