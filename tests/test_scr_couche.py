# -*- coding: utf-8 -*-
"""Test de la conversion des sommets vers le SCR de la couche (EDI-02).

Les sommets tracés viennent du canevas, donc du système de coordonnées du
projet. Rien ne les convertissait vers celui de la couche éditée : sans effet
tant que les deux concordent, mais l'ajout écrivait au mauvais endroit sur
une couche d'un autre système.

Ce test vérifie, contre des bouchons :

- qu'aucune transformation n'est créée quand les deux SCR concordent, ou
  quand l'un n'est pas valide ;
- que la géométrie ajoutée et les sommets de la ligne de coupe sont
  convertis quand ils diffèrent, la cote étant conservée ;
- qu'une conversion impossible rend None, sans lever ;
- que `ajouterEntite`, `ajouterAvecRognage` et `decouper` convertissent
  avant tout autre contrôle, et que la sélection convertit le clic.

La transformation elle-même appartient à PROJ et ne se vérifie qu'au poste,
dans QGIS.

Usage :
    python tests/test_scr_couche.py [chemin/vers/src]

Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")

FONCTIONS = ("transformationVersCouche", "versScrCouche", "sommetsVersScrCouche")


def extraire(chemin, noms, espace):
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    corps = [n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name in noms]
    manquantes = set(noms) - {n.name for n in corps}
    if manquantes:
        raise AssertionError("fonction(s) introuvable(s) : %s" % sorted(manquantes))
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return espace, {n.name: n for n in arbre.body if isinstance(n, ast.FunctionDef)}


# --- Bouchons -----------------------------------------------------------------


class ScrBouchon:
    def __init__(self, code, valide=True):
        self.code = code
        self.valide = valide

    def isValid(self):
        return self.valide

    def __eq__(self, autre):
        return self.code == autre.code


class ProjetBouchon:
    scr = ScrBouchon("EPSG:2948")

    @classmethod
    def instance(cls):
        return cls

    @classmethod
    def crs(cls):
        return cls.scr


class TransformationBouchon:
    """Décale de 1000 en x : assez pour distinguer un point converti.

    `leve`, porté par la classe, simule une conversion que PROJ refuse.
    """

    leve = False

    def __init__(self, source, cible, _projet):
        self.source = source
        self.cible = cible

    def transform(self, point):
        if TransformationBouchon.leve:
            raise RuntimeError("PROJ")
        return PointXY(point.x() + 1000, point.y())


class PointXY:
    def __init__(self, x, y):
        self._x, self._y = x, y

    def x(self):
        return self._x

    def y(self):
        return self._y


class Point(PointXY):
    def __init__(self, x, y, z=None):
        super().__init__(x, y)
        self._z = z

    def z(self):
        return self._z

    def is3D(self):
        return self._z is not None

    def valeurs(self):
        return (self._x, self._y, self._z)


class ResultatBouchon:
    Success = "Success"


class QgisBouchon:
    GeometryOperationResult = ResultatBouchon


class GeometrieBouchon:
    def __init__(self, source):
        self.decalage = getattr(source, "decalage", 0)

    def transform(self, transformation):
        if TransformationBouchon.leve:
            raise RuntimeError("PROJ")
        self.decalage += 1000
        return ResultatBouchon.Success


class CoucheBouchon:
    def __init__(self, scr):
        self.scr = scr

    def crs(self):
        return self.scr

    def name(self):
        return "peuplements"


class JournalBouchon:
    def __getattr__(self, _nom):
        return lambda *args, **kwargs: None


def preparer(source):
    espace = {
        "Qgis": QgisBouchon,
        "QgsProject": ProjetBouchon,
        "QgsCoordinateTransform": TransformationBouchon,
        "QgsGeometry": GeometrieBouchon,
        "QgsPointXY": PointXY,
        "QgsPoint": Point,
        "_journal": JournalBouchon(),
    }
    return extraire(os.path.join(source, "editionVecteur.py"), FONCTIONS, espace)


# --- Cas ----------------------------------------------------------------------


def casScrConcordants(source):
    espace, _f = preparer(source)
    echecs = []
    couche = CoucheBouchon(ScrBouchon("EPSG:2948"))
    if espace["transformationVersCouche"](couche) is not None:
        echecs.append("transformation créée pour deux SCR concordants")
    geometrie = GeometrieBouchon(None)
    if espace["versScrCouche"](couche, geometrie) is not geometrie:
        echecs.append("géométrie copiée ou modifiée sans raison")
    sommets = [Point(1, 2, 300)]
    if [s.valeurs() for s in espace["sommetsVersScrCouche"](couche, sommets)] != [
        (1, 2, 300)
    ]:
        echecs.append("sommets modifiés sans raison")
    if espace["transformationVersCouche"](CoucheBouchon(ScrBouchon("x", False))):
        echecs.append("transformation créée vers un SCR invalide")
    return echecs, "aucune conversion, aucune copie"


def casScrDifferents(source):
    espace, _f = preparer(source)
    echecs = []
    couche = CoucheBouchon(ScrBouchon("EPSG:32198"))
    transformation = espace["transformationVersCouche"](couche)
    if transformation is None or transformation.cible.code != "EPSG:32198":
        echecs.append("pas de transformation vers le SCR de la couche")
    geometrie = GeometrieBouchon(None)
    convertie = espace["versScrCouche"](couche, geometrie)
    if convertie is geometrie or convertie.decalage != 1000 or geometrie.decalage:
        echecs.append("la géométrie n'est pas convertie sur une copie")
    sommets = [Point(1, 2, 300), Point(3, 4)]
    obtenus = [s.valeurs() for s in espace["sommetsVersScrCouche"](couche, sommets)]
    if obtenus != [(1001, 2, 300), (1003, 4, None)]:
        echecs.append(
            "sommets %r : conversion plane, cote conservée attendue" % obtenus
        )
    return echecs, "copie convertie, cote conservée"


def casConversionImpossible(source):
    espace, _f = preparer(source)
    echecs = []
    couche = CoucheBouchon(ScrBouchon("EPSG:32198"))
    TransformationBouchon.leve = True
    try:
        if espace["versScrCouche"](couche, GeometrieBouchon(None)) is not None:
            echecs.append("géométrie rendue malgré l'échec de conversion")
        if espace["sommetsVersScrCouche"](couche, [Point(1, 2)]) is not None:
            echecs.append("sommets rendus malgré l'échec de conversion")
    finally:
        TransformationBouchon.leve = False
    return echecs, "None, sans lever"


def casConversionEnTete(source):
    """Chaque écriture convertit avant ses autres contrôles."""
    _espace, fonctions = preparer(source)
    echecs = []
    for nom, conversion, controle in (
        ("ajouterEntite", "versScrCouche", "conformerGeometrie"),
        ("ajouterAvecRognage", "versScrCouche", "conformerGeometrie"),
        ("decouper", "sommetsVersScrCouche", "QgsLineString"),
    ):
        fonction = fonctions.get(nom)
        if fonction is None:
            echecs.append("%s introuvable" % nom)
            continue
        lignes = {}
        for n in ast.walk(fonction):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                lignes.setdefault(n.func.id, []).append(n.lineno)
        if conversion not in lignes:
            echecs.append("%s() ne convertit pas vers le SCR de la couche" % nom)
        elif controle in lignes and min(lignes[conversion]) > min(lignes[controle]):
            echecs.append("%s() convertit après %s()" % (nom, controle))
    return echecs, "ajout, ajout avec rognage, découpe"


def casSelectionConvertie(source):
    """`selectionner()` convertit le rectangle et le point du clic."""
    arbre = ast.parse(
        io.open(os.path.join(source, "stereoPhoto.py"), encoding="utf-8").read()
    )
    echecs = []
    fonction = next(
        (
            n
            for n in ast.walk(arbre)
            if isinstance(n, ast.FunctionDef) and n.name == "selectionner"
        ),
        None,
    )
    if fonction is None:
        return ["selectionner introuvable"], "fonction absente"
    attributs = {
        n.func.attr
        for n in ast.walk(fonction)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    for attendu in ("transformationVersCouche", "transformBoundingBox", "transform"):
        if attendu not in attributs:
            echecs.append("selectionner() n'appelle pas %s()" % attendu)
    return echecs, "rectangle et point du clic"


CAS = (
    ("SCR concordants", casScrConcordants),
    ("SCR différents", casScrDifferents),
    ("conversion impossible", casConversionImpossible),
    ("conversion en tête des écritures", casConversionEnTete),
    ("sélection convertie", casSelectionConvertie),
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
    print("Les sommets tracés sont écrits dans le SCR de la couche.")
    return 0


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    sys.exit(executer(source))
