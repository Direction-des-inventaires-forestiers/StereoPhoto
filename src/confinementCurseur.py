# -*- coding: utf-8 -*-
"""Confinement du curseur au canevas, en mode curseur libre.

Le curseur libre ne ramène pas le curseur au centre, mais il ne doit pas quitter
le canevas : sorti du canevas, il glissait vers la fenêtre des vues photo ou
hors de QGIS, la navigation cessait de répondre, et la croix sautait au point
de retour. Le curseur est donc borné au canevas, et la bande de marge fait
défiler la carte et les vues quand il y bute.

Le confinement est confié à Windows (`ClipCursor`) : le système borne le
curseur avant qu'il ne bouge, sans les à-coups d'un curseur ramené après coup.
Ailleurs, `confiner()` rend False et l'outil de navigation se replie sur un
retour du curseur à la sortie du canevas.

Le module ne dépend ni de QGIS ni de Qt. Les coordonnées reçues sont celles du
système, en pixels physiques : la conversion depuis les coordonnées logiques de
Qt, qui suivent la mise à l'échelle de l'affichage, est faite par
`rectPhysique()`.
"""

import ctypes
import sys

_user32 = None
if sys.platform == "win32":
    try:
        _user32 = ctypes.windll.user32
    except (AttributeError, OSError):
        _user32 = None


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def disponible():
    """Vrai si le système sait confiner le curseur."""
    return _user32 is not None


def rectPhysique(gauche, haut, largeur, hauteur, origineEcran, ratio):
    """Rectangle logique de Qt converti en pixels physiques du système.

    Sous Qt 5, les coordonnées globales d'un écran partent de son origine
    physique, puis avancent en pixels logiques : un écran mis à l'échelle à
    150 % a son coin au même point pour Qt et pour Windows, mais chaque pixel
    logique y vaut 1,5 pixel physique. `origineEcran` est ce coin, `ratio` le
    facteur d'échelle de l'écran.

    Rend (gauche, haut, droite, bas), droite et bas exclus comme pour un RECT de
    Windows.
    """
    ox, oy = origineEcran
    g = ox + round((gauche - ox) * ratio)
    h = oy + round((haut - oy) * ratio)
    d = ox + round((gauche + largeur - ox) * ratio)
    b = oy + round((haut + hauteur - oy) * ratio)
    return g, h, d, b


def confiner(gauche, haut, droite, bas):
    """Borne le curseur au rectangle physique donné. Rend False si impossible."""
    if _user32 is None or droite <= gauche or bas <= haut:
        return False
    rect = _RECT(int(gauche), int(haut), int(droite), int(bas))
    return bool(_user32.ClipCursor(ctypes.byref(rect)))


def liberer():
    """Rend au curseur tout l'écran."""
    if _user32 is not None:
        _user32.ClipCursor(None)
