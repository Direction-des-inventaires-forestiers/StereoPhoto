# -*- coding: utf-8 -*-
"""Progression du zoom à la roulette par paliers d'échelle (EF-01).

Le zoom à la roulette passait par `zoomIn()` et `zoomOut()` du canevas, qui
appliquent le facteur de QGIS : par défaut, chaque cran double ou divise par
deux l'échelle. À grande échelle, un cran faisait passer de 1:2 000 à 1:1 000,
un saut trop fort pour la photo-interprétation.

Chaque cran change maintenant l'échelle d'un incrément fixe, qui dépend du
palier où elle se trouve (tableau de la demande client n° 1) :

| Échelle de la carte | Incrément par cran |
|---|---|
| < 2 000 | 100 |
| 2 000 à 3 000 | 200 |
| 3 000 à 5 000 | 500 |
| > 5 000 | progression logarithmique |

Au-delà du dernier palier, chaque cran multiplie ou divise l'échelle par un
facteur constant. Les paliers et le facteur sont dans `config.py`.

Une échelle prise entre deux crans, après un zoom au clavier, un recadrage sur
les vues photo ou un geste natif de QGIS, est ramenée au cran suivant dans le
sens du geste : de 1:2 345, un cran vers l'arrière mène à 1:2 400, un cran
vers l'avant à 1:2 200. La progression retombe ainsi sur les valeurs rondes du
tableau dès le premier cran.

Le module ne dépend ni de QGIS ni de Qt.
"""

import math

# Écart (en unités d'échelle) sous lequel deux échelles sont tenues pour égales.
# Le canevas ne rend pas exactement l'échelle demandée : après zoomScale(2000),
# scale() peut rendre 1999,9999. Sans tolérance, cette valeur serait lue comme
# étant sous le palier de 2 000 et le cran suivant mènerait à 2 000 au lieu de
# 2 200. La valeur est loin sous le plus petit incrément.
TOLERANCE = 0.5

AVANT = 1
ARRIERE = -1


def echelleSuivante(echelle, sens, paliers, facteur):
    """Rend l'échelle atteinte par un cran de roulette.

    `echelle` est le dénominateur de l'échelle courante (2000 pour 1:2 000).
    `sens` vaut AVANT pour un cran qui rapproche (l'échelle diminue) et
    ARRIERE pour un cran qui éloigne (l'échelle augmente). `paliers` est la
    suite des (échelle limite, incrément), en ordre croissant ; chaque limite
    doit être un multiple de l'incrément de son palier et de celui du palier
    suivant, pour que la progression ne saute pas une limite. `facteur`
    s'applique au-delà de la dernière limite.

    L'échelle ne descend pas sous le premier incrément : vers l'avant, à cette
    échelle, la valeur rendue est l'échelle elle-même.
    """
    if echelle <= 0 or not paliers:
        return echelle
    limiteHaute = paliers[-1][0]
    minimum = paliers[0][1]

    if sens == ARRIERE:
        if echelle >= limiteHaute - TOLERANCE:
            return echelle * facteur
        pas = next(p for limite, p in paliers if echelle < limite - TOLERANCE)
        return (math.floor(echelle / pas + TOLERANCE / pas) + 1) * pas

    if echelle <= minimum + TOLERANCE:
        return echelle
    if echelle > limiteHaute + TOLERANCE:
        return max(echelle / facteur, limiteHaute)
    pas = next(p for limite, p in paliers if echelle <= limite + TOLERANCE)
    suivante = (math.ceil(echelle / pas - TOLERANCE / pas) - 1) * pas
    return max(suivante, minimum)


def zoomerCanevas(canvas, sens, paliers, facteur):
    """Applique un cran de roulette au canevas, autour de son centre.

    `zoomScale()` garde le centre du canevas, comme `zoomIn()` et `zoomOut()`
    qu'il remplace. Rend True si l'échelle a changé.
    """
    courante = canvas.scale()
    cible = echelleSuivante(courante, sens, paliers, facteur)
    if abs(cible - courante) <= TOLERANCE:
        return False
    canvas.zoomScale(cible)
    return True
