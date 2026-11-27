# -*- coding: utf-8 -*-
"""Test de la progression du zoom à la roulette par paliers d'échelle (EF-01).

Cinq familles de cas :

1. Les crans du tableau de la demande client n° 1 : 100 sous 1:2 000, 200 de
   2 000 à 3 000, 500 de 3 000 à 5 000, et un facteur constant au-delà.
2. Les passages de limite, dans les deux sens, et une échelle prise entre deux
   crans, ramenée au cran suivant dans le sens du geste.
3. Les bornes : l'échelle ne descend pas sous le premier incrément, et une
   échelle rendue par le canevas à un arrondi près n'est pas lue comme étant
   sous sa limite.
4. Une montée suivie d'une descente revient aux mêmes échelles, et les
   paliers de `config.py` respectent la condition des limites multiples.
5. Un geste horizontal (molette inclinée, pavé tactile) n'est lu comme un
   cran par aucun des deux outils de carte.

Les modules sont chargés depuis les fichiers source, sans QGIS ni Qt.

Usage :
    python tests/test_paliers_zoom.py [chemin/vers/src]

Sans argument, les modules testés sont ceux de `src/`, résolus depuis la racine
du dépôt. Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DEFAUT = os.path.join(RACINE, "src")


def noter(echecs, libelle, verification):
    try:
        verification()
    except AssertionError as erreur:
        echecs.append((libelle, erreur))
        print("ECHEC  %-52s %s" % (libelle, erreur))
    else:
        print("OK     %-52s" % libelle)


def charger(dossier_source):
    chemin = os.path.join(dossier_source, "paliersZoom.py")
    espace = {}
    exec(compile(io.open(chemin, encoding="utf-8").read(), chemin, "exec"), espace)

    # Les deux constantes sont lues de config.py par analyse syntaxique :
    # config.py n'importe rien, mais le banc ne l'importe pas comme module.
    config = os.path.join(dossier_source, "config.py")
    voulues = {"NAVIGATION_ZOOM_PALIERS", "NAVIGATION_ZOOM_FACTEUR_AU_DELA"}
    for noeud in ast.parse(io.open(config, encoding="utf-8").read()).body:
        if (
            isinstance(noeud, ast.Assign)
            and isinstance(noeud.targets[0], ast.Name)
            and noeud.targets[0].id in voulues
        ):
            espace[noeud.targets[0].id] = ast.literal_eval(noeud.value)
    manquantes = voulues - set(espace)
    if manquantes:
        raise AssertionError("constante(s) absente(s) : %s" % ", ".join(manquantes))
    return espace


def proche(a, b):
    return abs(a - b) < 1e-6


def executer(dossier_source):
    m = charger(dossier_source)
    paliers = m["NAVIGATION_ZOOM_PALIERS"]
    facteur = m["NAVIGATION_ZOOM_FACTEUR_AU_DELA"]
    AVANT, ARRIERE = m["AVANT"], m["ARRIERE"]

    def suivante(echelle, sens):
        return m["echelleSuivante"](echelle, sens, paliers, facteur)

    def attendre(echelle, sens, attendu):
        def verifier():
            obtenu = suivante(echelle, sens)
            assert proche(obtenu, attendu), "%s rend %s, attendu %s" % (
                echelle,
                obtenu,
                attendu,
            )

        return verifier

    echecs = []

    # 1. Crans du tableau
    for echelle, sens, attendu, libelle in (
        (1500, ARRIERE, 1600, "sous 2 000, arrière : +100"),
        (1500, AVANT, 1400, "sous 2 000, avant : -100"),
        (2400, ARRIERE, 2600, "2 000 à 3 000, arrière : +200"),
        (2400, AVANT, 2200, "2 000 à 3 000, avant : -200"),
        (4000, ARRIERE, 4500, "3 000 à 5 000, arrière : +500"),
        (4000, AVANT, 3500, "3 000 à 5 000, avant : -500"),
        (10000, ARRIERE, 10000 * facteur, "au-delà de 5 000, arrière : x facteur"),
        (10000, AVANT, 10000 / facteur, "au-delà de 5 000, avant : / facteur"),
    ):
        noter(echecs, libelle, attendre(echelle, sens, attendu))

    # 2. Limites et échelles entre deux crans
    for echelle, sens, attendu, libelle in (
        (1900, ARRIERE, 2000, "1 900 arrière : 2 000"),
        (2000, ARRIERE, 2200, "2 000 arrière : palier de 200"),
        (2000, AVANT, 1900, "2 000 avant : palier de 100"),
        (3000, ARRIERE, 3500, "3 000 arrière : palier de 500"),
        (3000, AVANT, 2800, "3 000 avant : palier de 200"),
        (5000, ARRIERE, 5000 * facteur, "5 000 arrière : logarithmique"),
        (5000, AVANT, 4500, "5 000 avant : palier de 500"),
        (5100, AVANT, 5000, "5 100 avant : retenu à 5 000"),
        (2345, ARRIERE, 2400, "entre deux crans, arrière : cran suivant"),
        (2345, AVANT, 2200, "entre deux crans, avant : cran précédent"),
    ):
        noter(echecs, libelle, attendre(echelle, sens, attendu))

    # 3. Bornes et arrondis du canevas
    noter(echecs, "1:100 avant : l'échelle ne descend plus", attendre(100, AVANT, 100))
    noter(echecs, "sous 1:100 avant : pas de recul", attendre(80, AVANT, 80))
    noter(
        echecs,
        "1 999,9999 arrière : lu comme 2 000",
        attendre(1999.9999, ARRIERE, 2200),
    )
    noter(
        echecs,
        "2 000,0001 avant : lu comme 2 000",
        attendre(2000.0001, AVANT, 1900),
    )

    # 4. Aller-retour et cohérence de la configuration
    def aller_retour():
        echelle, montee = 1000.0, [1000.0]
        for _ in range(30):
            echelle = suivante(echelle, ARRIERE)
            montee.append(echelle)
        for attendu in reversed(montee[:-1]):
            echelle = suivante(echelle, AVANT)
            assert proche(echelle, attendu), "%s au lieu de %s" % (echelle, attendu)

    noter(echecs, "30 crans arrière puis avant : mêmes échelles", aller_retour)

    def limites_multiples():
        assert list(paliers) == sorted(paliers), "paliers hors d'ordre"
        for k, (limite, pas) in enumerate(paliers):
            assert limite % pas == 0, "%s n'est pas un multiple de %s" % (limite, pas)
            if k + 1 < len(paliers):
                pas_suivant = paliers[k + 1][1]
                assert limite % pas_suivant == 0, "%s n'est pas un multiple de %s" % (
                    limite,
                    pas_suivant,
                )
        assert facteur > 1, "facteur au-delà du dernier palier : %s" % facteur

    noter(echecs, "config.py : limites multiples des incréments", limites_multiples)

    # Le canevas : zoomScale() reçoit la cible, rien n'est fait sans changement.
    class Canevas:
        def __init__(self, echelle):
            self.echelle, self.appels = echelle, []

        def scale(self):
            return self.echelle

        def zoomScale(self, echelle):
            self.appels.append(echelle)
            self.echelle = echelle

    def canevas():
        c = Canevas(2400.0)
        assert m["zoomerCanevas"](c, AVANT, paliers, facteur) is True
        assert c.appels == [2200], "appels : %s" % c.appels
        c = Canevas(100.0)
        assert m["zoomerCanevas"](c, AVANT, paliers, facteur) is False
        assert c.appels == [], "appels : %s" % c.appels

    noter(echecs, "zoomerCanevas() : zoomScale() sur la cible seulement", canevas)

    # Geste horizontal (molette inclinée, pavé tactile) : angleDelta().y()
    # vaut 0, et les deux outils le lisaient comme un cran avant.
    def geste_horizontal():
        for fichier, classe in (
            ("navigationQgsMapTool.py", "navigationMapTool"),
            ("horsSyncQgsMapTool.py", "horsSyncMapTool"),
        ):
            roulette, zooms, emissions, accepte = roulette_outil(
                dossier_source, fichier, classe, (-120, 0)
            )
            assert not zooms and not emissions, (
                "%s : geste horizontal lu comme un cran (zoom %s, émis %s)"
                % (classe, zooms, emissions)
            )
            assert accepte, "%s : geste horizontal transmis à QGIS" % classe

    noter(echecs, "Geste horizontal : ni zoom ni parallaxe", geste_horizontal)
    return echecs


def roulette_outil(dossier_source, fichier, classe_visee, delta):
    """Exécute wheelEvent() d'un outil de carte sur un geste, avec bouchons."""
    chemin = os.path.join(dossier_source, fichier)
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    classe = next(
        n for n in arbre.body if isinstance(n, ast.ClassDef) and n.name == classe_visee
    )
    corps = [
        n
        for n in classe.body
        if isinstance(n, ast.FunctionDef) and n.name == "wheelEvent"
    ]
    zooms, emissions, accepte = [], [], []

    class Paliers:
        AVANT, ARRIERE = 1, -1

        @staticmethod
        def zoomerCanevas(_canevas, sens, *_args):
            zooms.append(sens)

    class Point:
        def __init__(self, x, y):
            self._x, self._y = x, y

        def x(self):
            return self._x

        def y(self):
            return self._y

    class Evenement:
        def angleDelta(self):
            return Point(*delta)

        def modifiers(self):
            return 0x04000000  # Qt.ControlModifier

        def pos(self):
            return Point(0, 0)

        def accept(self):
            accepte.append(True)

    class Signal:
        def emit(self, *args):
            emissions.append(args)

    class Canevas:
        def refresh(self):
            pass

    class Outil:
        canvas = Canevas()
        wheelActivate = Signal()
        currentMouseCoord = Point(0.0, 0.0)

        def toMapCoordinates(self, pos):
            return pos

    espace = {
        "paliersZoom": Paliers,
        "Qt": type("Qt", (), {"ControlModifier": 0x04000000}),
        "NAVIGATION_ZOOM_PALIERS": (),
        "NAVIGATION_ZOOM_FACTEUR_AU_DELA": 1.1,
    }
    exec(compile(ast.Module(body=corps, type_ignores=[]), chemin, "exec"), espace)
    espace["wheelEvent"](Outil(), Evenement())
    return espace["wheelEvent"], zooms, emissions, accepte


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DEFAUT
    print("Modules testés : %s\n" % source)
    problemes = executer(source)
    if problemes:
        print("\n%d scénario(s) en échec." % len(problemes))
        sys.exit(1)
    print("\nLe zoom à la roulette suit les paliers d'échelle.")
