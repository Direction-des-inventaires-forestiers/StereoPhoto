# -*- coding: utf-8 -*-
"""Test du découpage limité à la sélection (#66, décision D-30).

L'outil Découper coupait toutes les entités traversées par la ligne de coupe,
sans égard à la sélection : `decouper()` vidait la sélection juste avant
d'appeler `splitFeatures()`, qui ne coupe que les entités sélectionnées
quand il y en a. La DIF a demandé que la sélection fixe la portée de la coupe,
et D-30 rend la sélection obligatoire : sans elle, rien n'est coupé.

Ce test vérifie ce que fait `decouper()` autour de `splitFeatures()` :

- sans sélection, le découpage est refusé avant toute écriture : la couche
  n'entre pas en édition, aucune commande n'est ouverte, un message invite à
  sélectionner l'entité à couper ;
- une sélection que la ligne ne traverse pas est refusée de la même façon ;
- une sélection traversée est coupée, et la sélection n'est jamais vidée ;
- quand `splitFeatures()` ne coupe rien, la commande est défaite et le message
  dit pourquoi, sans le code brut de QGIS.

La restriction de la coupe aux seules entités sélectionnées appartient à
`splitFeatures()` elle-même et ne se vérifie qu'au poste, dans QGIS : c'est
l'essai manuel de #66. Les bouchons ci-dessous ne la simulent pas, ils
enregistrent seulement les appels reçus.

`decouper` est extraite du fichier source par analyse syntaxique, puis
exécutée contre des bouchons.

Usage :
    python tests/test_decoupe_selection.py [chemin/vers/src]

Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")


def extraire_fonction(chemin, nom, espace):
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    corps = [n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name == nom]
    if not corps:
        raise AssertionError("fonction %s introuvable dans %s" % (nom, chemin))
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return espace[nom], corps[0]


class ResultatBouchon:
    Success = "Success"
    NothingHappened = "NothingHappened"
    InvalidBaseGeometry = "InvalidBaseGeometry"


class QgisBouchon:
    GeometryOperationResult = ResultatBouchon


class LigneBouchon:
    def __init__(self, sommets):
        self.sommets = list(sommets)


class GeometrieBouchon:
    """Géométrie qui sait seulement si la ligne de coupe la traverse."""

    def __init__(self, source=None, traversee=False):
        self.source = source
        self.traversee = traversee

    def intersects(self, _autre):
        return self.traversee


class EntiteBouchon:
    def __init__(self, traversee):
        self._geometrie = GeometrieBouchon(traversee=traversee)

    def geometry(self):
        return self._geometrie


class CoucheBouchon:
    def __init__(self, selection, enEdition=False):
        self.selection = list(selection)
        self.appels = []
        self.enEdition = enEdition

    def isEditable(self):
        return self.enEdition

    def rollBack(self):
        self.appels.append("rollBack")
        self.enEdition = False

    def name(self):
        return "peuplements"

    def selectedFeatureCount(self):
        return len(self.selection)

    def getSelectedFeatures(self):
        return iter(self.selection)

    def removeSelection(self):
        self.appels.append("removeSelection")
        self.selection = []

    def beginEditCommand(self, _texte):
        self.appels.append("beginEditCommand")

    def endEditCommand(self):
        self.appels.append("endEditCommand")

    def destroyEditCommand(self):
        self.appels.append("destroyEditCommand")

    def triggerRepaint(self):
        self.appels.append("triggerRepaint")


class JournalBouchon:
    def __getattr__(self, _nom):
        return lambda *args, **kwargs: None


def preparer(source, couche, resultat):
    alertes = []
    ouvertures = []
    coupes = []

    class UtilsBouchon:
        def __init__(self, c):
            self.couche = c

        def splitFeatures(self, ligne, *args):
            coupes.append(ligne)
            return (resultat, [])

    def ouvrirEdition(c):
        ouvertures.append(c)
        c.enEdition = True
        return True

    def avertir_utilisateur(message, *args, **kwargs):
        alertes.append(message)

    espace = {
        "Qgis": QgisBouchon,
        "QgsGeometry": GeometrieBouchon,
        "QgsLineString": LigneBouchon,
        "QgsVectorLayerEditUtils": UtilsBouchon,
        "ouvrirEdition": ouvrirEdition,
        "avertir_utilisateur": avertir_utilisateur,
        "_journal": JournalBouchon(),
        # SCR du projet et de la couche concordants : la conversion (EDI-02)
        # est éprouvée à part, par tests/test_scr_couche.py.
        "sommetsVersScrCouche": lambda _c, sommets: list(sommets),
        "MOTIF_CONVERSION_SCR": "conversion impossible",
    }
    decouper, _ = extraire_fonction(
        os.path.join(source, "editionVecteur.py"), "decouper", espace
    )
    return decouper, alertes, ouvertures, coupes


SOMMETS = ["p1", "p2", "p3"]


def casSansSelection(source):
    couche = CoucheBouchon([])
    decouper, alertes, ouvertures, coupes = preparer(
        source, couche, ResultatBouchon.Success
    )
    echecs = []
    if decouper(couche, SOMMETS) is not False:
        echecs.append("le découpage sans sélection n'est pas refusé")
    if ouvertures or coupes or couche.appels:
        echecs.append(
            "refus sans sélection après une écriture : édition %d, coupes %d, "
            "appels %s" % (len(ouvertures), len(coupes), couche.appels)
        )
    if not any("sélectionner" in a for a in alertes):
        echecs.append("aucun message n'invite à sélectionner l'entité : %s" % alertes)
    return echecs, "refusé avant l'édition"


def casSelectionNonTraversee(source):
    couche = CoucheBouchon([EntiteBouchon(False), EntiteBouchon(False)])
    decouper, alertes, ouvertures, coupes = preparer(
        source, couche, ResultatBouchon.Success
    )
    echecs = []
    if decouper(couche, SOMMETS) is not False:
        echecs.append("une sélection non traversée n'est pas refusée")
    if ouvertures or coupes or couche.appels:
        echecs.append(
            "refus de la sélection non traversée après une écriture : appels %s"
            % couche.appels
        )
    if not any("ne traverse aucune entité sélectionnée" in a for a in alertes):
        echecs.append("message absent ou imprécis : %s" % alertes)
    if len(couche.selection) != 2:
        echecs.append("la sélection a été modifiée")
    return echecs, "refusée avant l'édition"


def casSelectionTraversee(source):
    selection = [EntiteBouchon(False), EntiteBouchon(True)]
    couche = CoucheBouchon(selection)
    decouper, alertes, ouvertures, coupes = preparer(
        source, couche, ResultatBouchon.Success
    )
    echecs = []
    if decouper(couche, SOMMETS) is not True:
        echecs.append("la coupe d'une sélection traversée n'aboutit pas")
    if len(coupes) != 1:
        echecs.append("splitFeatures() appelée %d fois au lieu d'une" % len(coupes))
    if "removeSelection" in couche.appels:
        echecs.append("la sélection est vidée : la coupe s'étendrait aux voisins")
    if couche.selection != selection:
        echecs.append("la sélection n'est pas conservée après la coupe")
    if couche.appels[:2] != ["beginEditCommand", "endEditCommand"]:
        echecs.append("commande d'édition mal fermée : %s" % couche.appels)
    if alertes:
        echecs.append("message inattendu après une coupe réussie : %s" % alertes)
    return echecs, "coupée, sélection conservée"


def casRienCoupe(source):
    couche = CoucheBouchon([EntiteBouchon(True)])
    decouper, alertes, ouvertures, coupes = preparer(
        source, couche, ResultatBouchon.NothingHappened
    )
    echecs = []
    if decouper(couche, SOMMETS) is not False:
        echecs.append("une coupe sans effet est rapportée comme réussie")
    if "destroyEditCommand" not in couche.appels or "endEditCommand" in couche.appels:
        echecs.append(
            "la commande d'une coupe sans effet n'est pas défaite : %s" % couche.appels
        )
    if not any("de part en part" in a for a in alertes):
        echecs.append("message absent ou imprécis : %s" % alertes)
    if any("NothingHappened" in a for a in alertes):
        echecs.append("le message expose le code brut de splitFeatures()")
    if "rollBack" not in couche.appels or couche.enEdition:
        echecs.append(
            "l'édition ouverte par la coupe reste ouverte : %s" % couche.appels
        )
    return echecs, "commande défaite, édition refermée, message clair"


def casRienCoupeEditionDejaOuverte(source):
    couche = CoucheBouchon([EntiteBouchon(True)], enEdition=True)
    decouper, _alertes, _ouvertures, _coupes = preparer(
        source, couche, ResultatBouchon.NothingHappened
    )
    echecs = []
    if decouper(couche, SOMMETS) is not False:
        echecs.append("une coupe sans effet est rapportée comme réussie")
    if "rollBack" in couche.appels or not couche.enEdition:
        echecs.append(
            "l'édition ouverte par l'utilisateur est refermée, ses "
            "modifications perdues : %s" % couche.appels
        )
    return echecs, "édition de l'utilisateur laissée ouverte"


def casAucunViderSelection(source):
    _, fonction = extraire_fonction(
        os.path.join(source, "editionVecteur.py"),
        "decouper",
        {
            "Qgis": None,
            "QgsGeometry": None,
            "QgsLineString": None,
            "QgsVectorLayerEditUtils": None,
            "ouvrirEdition": None,
            "avertir_utilisateur": None,
            "_journal": None,
        },
    )
    appels = [
        n.lineno
        for n in ast.walk(fonction)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "removeSelection"
    ]
    echecs = ["decouper() vide la sélection ligne %d" % ligne for ligne in appels]
    return echecs, "aucun removeSelection()"


CAS = (
    ("sans sélection : refus", casSansSelection),
    ("sélection non traversée : refus", casSelectionNonTraversee),
    ("sélection traversée : coupe", casSelectionTraversee),
    ("coupe sans effet : message clair", casRienCoupe),
    ("coupe sans effet, couche déjà en édition", casRienCoupeEditionDejaOuverte),
    ("sélection jamais vidée", casAucunViderSelection),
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
    print("Le découpage suit la sélection.")
    return 0


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    sys.exit(executer(source))
