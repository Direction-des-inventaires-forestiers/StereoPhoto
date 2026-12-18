# -*- coding: utf-8 -*-
"""Test du rognage des voisines à l'ajout d'un polygone (QST-2026-004, D-36).

À l'ajout, la nouvelle géométrie a priorité : la partie superposée est
retirée des entités existantes de la couche. Ce test vérifie ce que font
`planifierRognage()` et `ajouterAvecRognage()` autour du calcul géométrique :

- trois voisines superposées sont rognées, une seule commande d'édition
  porte l'ajout et les rognages ;
- un simple contact de limite ne modifie rien (objet de M-70) ;
- une voisine entièrement recouverte est supprimée ;
- une voisine scindée devient multipartie dans une couche multiple, et
  plusieurs entités avec copie des attributs, sans la clé, dans une couche
  simple ;
- un tracé qui se recoupe, ou un calcul qui échoue, ajoute l'entité sans
  rognage et le dit ;
- un refus d'écriture défait la commande entière.

Le calcul géométrique lui-même (intersection, différence, conservation du Z)
appartient à GEOS et ne se vérifie qu'au poste, dans QGIS : les bouchons
ci-dessous portent les résultats tout faits.

Les fonctions sont extraites du fichier source par analyse syntaxique, puis
exécutées contre des bouchons : ni QGIS ni Qt ne sont requis.

Usage :
    python tests/test_rognage_ajout.py [chemin/vers/src]

Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")

FONCTIONS = (
    "conformerGeometrie",
    "planifierRognage",
    "calculerRognage",
    "ajouterAvecRognage",
)
CONSTANTES = ("ROGNAGE_AIRE_MIN",)


def extraire(chemin, espace):
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    corps = []
    for noeud in arbre.body:
        if isinstance(noeud, ast.FunctionDef) and noeud.name in FONCTIONS:
            corps.append(noeud)
        elif isinstance(noeud, ast.Assign) and any(
            isinstance(c, ast.Name) and c.id in CONSTANTES for c in noeud.targets
        ):
            corps.append(noeud)
    trouves = {n.name for n in corps if isinstance(n, ast.FunctionDef)}
    manquantes = set(FONCTIONS) - trouves
    if manquantes:
        raise AssertionError("fonction(s) introuvable(s) : %s" % sorted(manquantes))
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return espace


# --- Bouchons -----------------------------------------------------------------


class WkbBouchon:
    """Types réduits à des chaînes : « Polygon », « MultiPolygon »."""

    GeometryCollection = "GeometryCollection"
    PolygonGeometry = "surface"

    @staticmethod
    def isMultiType(t):
        return t.startswith("Multi")

    @staticmethod
    def hasZ(_t):
        return False

    @staticmethod
    def flatType(t):
        return t


class GeometrieBouchon:
    """Géométrie qui porte d'avance ses résultats de calcul.

    `commune` : aire de l'intersection avec la nouvelle géométrie.
    `reste` : géométrie rendue par la différence ; None simule un échec.
    `parts` : morceaux, pour une géométrie multipartie.
    """

    def __init__(
        self,
        nom,
        aire=100.0,
        commune=0.0,
        reste=None,
        parts=None,
        valide=True,
        vide=False,
        leve=False,
    ):
        self.nom = nom
        self.aire = aire
        self.commune = commune
        self.reste = reste
        self.parts = parts or []
        self.multi = bool(parts) and len(parts) > 1
        self.valide = valide
        self.vide = vide
        self.leve = leve

    def __repr__(self):
        return "<%s%s>" % (self.nom, " multi" if self.multi else "")

    def isNull(self):
        return False

    def isEmpty(self):
        return self.vide

    def area(self):
        return self.aire

    def isGeosValid(self):
        return self.valide

    def makeValid(self):
        return self

    def wkbType(self):
        return "MultiPolygon" if self.multi else "Polygon"

    def isMultipart(self):
        return self.multi

    def convertToMultiType(self):
        self.multi = True
        return True

    def asGeometryCollection(self):
        return list(self.parts)

    def boundingBox(self):
        return "emprise de %s" % self.nom

    def intersection(self, _autre):
        if self.leve:
            raise RuntimeError("GEOS")
        return GeometrieBouchon("commune", aire=self.commune)

    def difference(self, _autre):
        return self.reste


class EntiteBouchon:
    def __init__(self, fid, geometrie, attributs=None):
        self._id = fid
        self._geometrie = geometrie
        self._attributs = attributs or [fid, "peuplement %d" % fid]

    def id(self):
        return self._id

    def geometry(self):
        return self._geometrie

    def attributes(self):
        return list(self._attributs)


class CoucheBouchon:
    def __init__(self, voisines, multiple=False, refuser=None):
        self.voisines = voisines
        self.multiple = multiple
        self.refuser = refuser
        self.appels = []
        self.ajouts = []

    def name(self):
        return "peuplements"

    def wkbType(self):
        return "MultiPolygon" if self.multiple else "Polygon"

    def primaryKeyAttributes(self):
        return [0]

    def getFeatures(self, requete):
        self.appels.append(("getFeatures", requete.emprise))
        return iter(self.voisines)

    def beginEditCommand(self, _texte):
        self.appels.append("beginEditCommand")

    def endEditCommand(self):
        self.appels.append("endEditCommand")

    def destroyEditCommand(self):
        self.appels.append("destroyEditCommand")

    def addFeature(self, entite):
        self.appels.append("addFeature")
        self.ajouts.append(entite)
        return self.refuser != "addFeature"

    def changeGeometry(self, fid, geometrie):
        self.appels.append(("changeGeometry", fid, geometrie.nom, geometrie.multi))
        return self.refuser != "changeGeometry"

    def deleteFeature(self, fid):
        self.appels.append(("deleteFeature", fid))
        return self.refuser != "deleteFeature"

    def triggerRepaint(self):
        self.appels.append("triggerRepaint")

    def commandes(self):
        return [
            a
            for a in self.appels
            if a in ("beginEditCommand", "endEditCommand", "destroyEditCommand")
        ]


class RequeteBouchon:
    def __init__(self, emprise):
        self.emprise = emprise


class UtilsBouchon:
    @staticmethod
    def createFeature(_couche, geometrie, attributs=None):
        return ("entité", geometrie.nom, dict(attributs or {}))


class JournalBouchon:
    def __getattr__(self, _nom):
        return lambda *args, **kwargs: None


def preparer(source):
    alertes = []
    ouvertures = []

    def ouvrirEdition(couche):
        ouvertures.append(couche)
        return True

    def avertir_utilisateur(message, *args, **kwargs):
        alertes.append(message)

    espace = {
        "QgsWkbTypes": WkbBouchon,
        "QgsFeatureRequest": RequeteBouchon,
        "QgsVectorLayerUtils": UtilsBouchon,
        "ouvrirEdition": ouvrirEdition,
        "avertir_utilisateur": avertir_utilisateur,
        "_journal": JournalBouchon(),
        # SCR du projet et de la couche concordants : la conversion (EDI-02)
        # est éprouvée à part, par tests/test_scr_couche.py.
        "versScrCouche": lambda _c, geometrie: geometrie,
        "MOTIF_CONVERSION_SCR": "conversion impossible",
    }
    extraire(os.path.join(source, "editionVecteur.py"), espace)
    return espace, alertes, ouvertures


def nouvelle(valide=True):
    return GeometrieBouchon("nouvelle", valide=valide)


def voisineRognee(fid):
    return EntiteBouchon(
        fid,
        GeometrieBouchon(
            "v%d" % fid, commune=10.0, reste=GeometrieBouchon("r%d" % fid)
        ),
    )


# --- Cas ----------------------------------------------------------------------


def casTroisVoisines(source):
    espace, alertes, _o = preparer(source)
    couche = CoucheBouchon([voisineRognee(1), voisineRognee(2), voisineRognee(3)])
    echecs = []
    if espace["ajouterAvecRognage"](couche, nouvelle()) is None:
        echecs.append("l'ajout a été refusé")
    attendu = [
        ("changeGeometry", 1, "r1", False),
        ("changeGeometry", 2, "r2", False),
        ("changeGeometry", 3, "r3", False),
    ]
    modifs = [
        a for a in couche.appels if isinstance(a, tuple) and a[0] == "changeGeometry"
    ]
    if modifs != attendu:
        echecs.append("rognages %r au lieu de %r" % (modifs, attendu))
    if couche.commandes() != ["beginEditCommand", "endEditCommand"]:
        echecs.append("commandes %r : une seule attendue" % couche.commandes())
    if couche.appels.index("addFeature") > couche.appels.index(attendu[0]):
        echecs.append("la nouvelle entité n'est pas écrite en premier")
    if ("getFeatures", "emprise de nouvelle") not in couche.appels:
        echecs.append("les voisines ne sont pas cherchées par l'emprise du tracé")
    if not any("3 voisine(s) rognée(s)" in a for a in alertes):
        echecs.append("aucun bilan du geste : %s" % alertes)
    return echecs, "trois rognages, une seule commande"


def casSimpleContact(source):
    espace, alertes, _o = preparer(source)
    contact = EntiteBouchon(
        4, GeometrieBouchon("v4", commune=0.0, reste=GeometrieBouchon("r4"))
    )
    couche = CoucheBouchon([contact])
    echecs = []
    espace["ajouterAvecRognage"](couche, nouvelle())
    if any(isinstance(a, tuple) and a[0] != "getFeatures" for a in couche.appels):
        echecs.append(
            "une voisine au simple contact a été modifiée : %r" % couche.appels
        )
    if couche.ajouts != [("entité", "nouvelle", {})]:
        echecs.append("ajouts %r" % couche.ajouts)
    if alertes:
        echecs.append("message pour un ajout sans rognage : %s" % alertes)
    return echecs, "voisine intacte, aucun message"


def casEntierementRecouverte(source):
    espace, alertes, _o = preparer(source)
    couverte = EntiteBouchon(
        5,
        GeometrieBouchon("v5", commune=100.0, reste=GeometrieBouchon("r5", vide=True)),
    )
    couche = CoucheBouchon([couverte, voisineRognee(6)])
    echecs = []
    espace["ajouterAvecRognage"](couche, nouvelle())
    if ("deleteFeature", 5) not in couche.appels:
        echecs.append("la voisine recouverte n'est pas supprimée : %r" % couche.appels)
    if couche.commandes() != ["beginEditCommand", "endEditCommand"]:
        echecs.append("commandes %r" % couche.commandes())
    if not any("1 entièrement recouverte(s) et supprimée(s)" in a for a in alertes):
        echecs.append("la suppression n'est pas annoncée : %s" % alertes)
    return echecs, "supprimée dans la même commande, et annoncée"


def voisineScindee(fid):
    morceaux = [GeometrieBouchon("m%d_%d" % (fid, i)) for i in (1, 2, 3)]
    reste = GeometrieBouchon("r%d" % fid, parts=morceaux)
    return EntiteBouchon(
        fid,
        GeometrieBouchon("v%d" % fid, commune=10.0, reste=reste),
        [fid, "pessière", 42],
    )


def casScindeeCoucheSimple(source):
    espace, alertes, _o = preparer(source)
    couche = CoucheBouchon([voisineScindee(7)], multiple=False)
    echecs = []
    espace["ajouterAvecRognage"](couche, nouvelle())
    if ("changeGeometry", 7, "m7_1", False) not in couche.appels:
        echecs.append("le premier morceau ne garde pas l'entité : %r" % couche.appels)
    copies = couche.ajouts[1:]
    attendues = [
        ("entité", "m7_2", {1: "pessière", 2: 42}),
        ("entité", "m7_3", {1: "pessière", 2: 42}),
    ]
    if copies != attendues:
        echecs.append("morceaux %r au lieu de %r (clé exclue)" % (copies, attendues))
    if couche.commandes() != ["beginEditCommand", "endEditCommand"]:
        echecs.append("commandes %r" % couche.commandes())
    if not any("2 morceau(x) devenu(s) entité(s)" in a for a in alertes):
        echecs.append("les morceaux ne sont pas annoncés : %s" % alertes)
    return echecs, "un morceau garde l'entité, deux copies sans la clé"


def casScindeeCoucheMultiple(source):
    espace, _alertes, _o = preparer(source)
    couche = CoucheBouchon([voisineScindee(8)], multiple=True)
    echecs = []
    espace["ajouterAvecRognage"](couche, nouvelle())
    if ("changeGeometry", 8, "r8", True) not in couche.appels:
        echecs.append("la voisine n'est pas écrite en multipartie : %r" % couche.appels)
    if len(couche.ajouts) != 1:
        echecs.append("%d entité(s) ajoutée(s) au lieu de 1" % len(couche.ajouts))
    return echecs, "une seule entité multipartie"


def casTraceQuiSeRecoupe(source):
    espace, alertes, _o = preparer(source)
    couche = CoucheBouchon([voisineRognee(9)])
    echecs = []
    if espace["ajouterAvecRognage"](couche, nouvelle(valide=False)) is None:
        echecs.append("le tracé invalide a été perdu")
    if any(isinstance(a, tuple) for a in couche.appels):
        echecs.append("des voisines ont été touchées : %r" % couche.appels)
    if not any("se recoupe" in a for a in alertes):
        echecs.append("le recoupement n'est pas signalé : %s" % alertes)
    return echecs, "ajouté sans rognage, et signalé"


def casCalculQuiEchoue(source):
    espace, alertes, ouvertures = preparer(source)
    fautive = EntiteBouchon(10, GeometrieBouchon("v10", commune=10.0, leve=True))
    couche = CoucheBouchon([voisineRognee(11), fautive])
    echecs = []
    if espace["ajouterAvecRognage"](couche, nouvelle()) is None:
        echecs.append("le tracé a été perdu sur un échec de calcul")
    if any(isinstance(a, tuple) and a[0] != "getFeatures" for a in couche.appels):
        echecs.append("rognage partiel après un échec de calcul : %r" % couche.appels)
    if not any("calcul du rognage a échoué" in a for a in alertes):
        echecs.append("l'échec n'est pas signalé : %s" % alertes)
    return echecs, "ajouté sans rognage, et signalé"


def casDifferenceImpossible(source):
    espace, alertes, _o = preparer(source)
    fautive = EntiteBouchon(12, GeometrieBouchon("v12", commune=10.0, reste=None))
    couche = CoucheBouchon([fautive, voisineRognee(13)])
    echecs = []
    espace["ajouterAvecRognage"](couche, nouvelle())
    if ("changeGeometry", 13, "r13", False) not in couche.appels:
        echecs.append("la voisine rognable n'a pas été rognée")
    if any(isinstance(a, tuple) and a[1:2] == (12,) for a in couche.appels):
        echecs.append("la voisine fautive a été touchée")
    if not any("12" in a and "superposées" in a for a in alertes):
        echecs.append("la voisine laissée superposée n'est pas nommée : %s" % alertes)
    return echecs, "voisine fautive laissée intacte et nommée"


def casRefusEcriture(source):
    espace, alertes, _o = preparer(source)
    couche = CoucheBouchon(
        [voisineRognee(14), voisineRognee(15)], refuser="changeGeometry"
    )
    echecs = []
    if espace["ajouterAvecRognage"](couche, nouvelle()) is not None:
        echecs.append("un refus d'écriture rend une entité")
    if couche.commandes() != ["beginEditCommand", "destroyEditCommand"]:
        echecs.append("commande non défaite : %r" % couche.commandes())
    if not any("rien n'a été modifié" in a for a in alertes):
        echecs.append("le refus n'est pas expliqué : %s" % alertes)
    return echecs, "commande défaite, geste entier abandonné"


CAS = (
    ("trois voisines rognées", casTroisVoisines),
    ("simple contact de limite", casSimpleContact),
    ("voisine entièrement recouverte", casEntierementRecouverte),
    ("voisine scindée, couche simple", casScindeeCoucheSimple),
    ("voisine scindée, couche multiple", casScindeeCoucheMultiple),
    ("tracé qui se recoupe", casTraceQuiSeRecoupe),
    ("calcul du rognage qui échoue", casCalculQuiEchoue),
    ("différence impossible sur une voisine", casDifferenceImpossible),
    ("refus d'écriture", casRefusEcriture),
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
    print("La nouvelle entité a priorité, en un seul geste.")
    return 0


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    sys.exit(executer(source))
