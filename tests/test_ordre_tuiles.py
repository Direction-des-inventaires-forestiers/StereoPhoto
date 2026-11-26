# -*- coding: utf-8 -*-
"""Test de l'ordre de chargement des tuiles d'une photo (3B.3, #36).

Le profilage 3B.1 a relevé deux causes de lenteur après un changement de
paire :

- `load_tiled_rect()` dormait `QThread.msleep(1)` après chaque tuile ; sous
  Windows, ce sommeil dure la résolution de la minuterie du système (15,4 ms au
  poste de développement), soit 10 s sur les 10,7 s du chargement d'une photo ;
- `run()` chargeait l'aperçu du centre avant sa pleine résolution, alors que
  l'aperçu est masqué dès l'échelle de travail : la pleine résolution sous la
  vue arrivait plusieurs secondes après le changement de paire.

Ce test vérifie :

- qu'aucun sommeil ne reste dans la boucle de lecture ;
- que le groupe affiché à l'échelle courante est chargé avant le groupe masqué,
  dans les deux sens ;
- que les tuiles du rectangle central partent du centre de la vue vers
  l'extérieur ;
- que le réordonnancement ne perd ni ne double aucune tuile : chaque groupe
  couvre le même quadrillage qu'avant.

`run()`, `calculate_load_rects()` et `load_tiled_rect()` sont extraites de
`src/enhanceManager.py` par analyse syntaxique, puis exécutées avec des
bouchons. Dimensions reprises du modèle q16033_053 : image 11310 x 17310,
aperçus 5655 x 8655 (niveau 0) et 2828 x 4328 (niveau 1).

Usage :
    python tests/test_ordre_tuiles.py [chemin/vers/enhanceManager.py]

Sortie 0 si tout passe, 1 sinon.
"""

import ast
import io
import os
import sys
import types
from math import ceil

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_DEFAUT = os.path.join(RACINE, "src", "enhanceManager.py")

FONCTIONS = ("run", "calculate_load_rects", "load_tiled_rect")


def extraire(chemin):
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    classe = next(
        n
        for n in ast.walk(arbre)
        if isinstance(n, ast.ClassDef) and n.name == "threadShow"
    )
    corps = [
        n for n in classe.body if isinstance(n, ast.FunctionDef) and n.name in FONCTIONS
    ]
    manquantes = set(FONCTIONS) - {n.name for n in corps}
    if manquantes:
        raise AssertionError("fonctions introuvables : %s" % ", ".join(manquantes))
    espace = {
        "ceil": ceil,
        "gc": types.SimpleNamespace(
            disable=lambda: None, enable=lambda: None, collect=lambda: None
        ),
        "_journal": JournalBouchon(),
        "np": types.SimpleNamespace(ascontiguousarray=lambda a: a),
        "QThread": types.SimpleNamespace(
            msleep=lambda n: None, yieldCurrentThread=lambda: None
        ),
        "QImage": ImageBouchon,
    }
    exec(compile(ast.Module(body=corps, type_ignores=[]), "<extrait>", "exec"), espace)
    return espace, {n.name: n for n in corps}


class JournalBouchon:
    def __getattr__(self, _nom):
        return lambda *a, **k: None

    def exception(self, msg, *a):
        raise


class ImageBouchon:
    Format_RGB888 = 13

    def __init__(self, _data=None, largeur=0, hauteur=0, *args):
        self.largeur, self.hauteur = largeur, hauteur

    def copy(self):
        return self


class TuileBouchon:
    data = memoryview(b"")


class BandeBouchon:
    def __init__(self, x, y):
        self.XSize, self.YSize = x, y


class DsBouchon:
    def __init__(self):
        self.apercus = {0: BandeBouchon(5655, 8655), 1: BandeBouchon(2828, 4328)}

    def GetRasterBand(self, i):
        return self

    def GetOverview(self, i):
        return self.apercus[i]


class RectBouchon:
    def __init__(self, gauche, haut, droite, bas):
        self._v = (gauche, haut, droite, bas)

    def left(self):
        return self._v[0]

    def top(self):
        return self._v[1]

    def right(self):
        return self._v[2]

    def bottom(self):
        return self._v[3]


class ThreadBouchon:
    width, height = 11310, 17310
    target_tile_size = 512
    keepRunning = True
    perform_Enhancing = False
    showThreadInProcess = False

    def __init__(self, groupeVisible):
        # Vue de travail d'environ 1:1 300 au centre du recouvrement.
        self.sceneRect = RectBouchon(6468, 9704, 8212, 10817)
        self.cropValue = (4537, 0, 11310, 17188)
        self.groupeVisible = groupeVisible
        self.ds = DsBouchon()
        self.emises = []
        self.newImage = types.SimpleNamespace(emit=self._noter)

    def _noter(self, img, scaleX, scaleY, topX, topY, groupId):
        # Emprise de la tuile en pixels pleine résolution, bords rognés compris.
        self.emises.append(
            (
                groupId,
                round(topX),
                round(topY),
                scaleX,
                scaleY,
                img.largeur * scaleX,
                img.hauteur * scaleY,
            )
        )

    def fetch_tile(self, x, y, w, h, ovr_index):
        return TuileBouchon()


def preparer(chemin, groupeVisible):
    espace, _ = extraire(chemin)
    for nom in FONCTIONS:
        setattr(ThreadBouchon, nom, espace[nom])
    objet = ThreadBouchon(groupeVisible)
    objet.run()
    return objet


def premier_hors_secours(objet):
    return next(e[0] for e in objet.emises if e[0] != 2)


def casSansSommeil(chemin):
    _, fonctions = extraire(chemin)
    lignes = [
        n.lineno
        for n in ast.walk(fonctions["load_tiled_rect"])
        if isinstance(n, ast.Attribute) and n.attr == "msleep"
    ]
    return ["msleep() reste dans la boucle, ligne %d" % ligne for ligne in lignes], (
        "aucun msleep()"
    )


def casPleineResolutionDabord(chemin):
    objet = preparer(chemin, 0)
    groupe = premier_hors_secours(objet)
    echecs = []
    if groupe != 0:
        echecs.append(
            "premier groupe chargé après le secours : %d au lieu de 0" % groupe
        )
    return echecs, "pleine résolution avant l'aperçu"


def casApercuDabord(chemin):
    objet = preparer(chemin, 1)
    groupe = premier_hors_secours(objet)
    echecs = []
    if groupe != 1:
        echecs.append(
            "premier groupe chargé après le secours : %d au lieu de 1" % groupe
        )
    return echecs, "aperçu avant la pleine résolution"


def casDuCentreVersLExterieur(chemin):
    objet = preparer(chemin, 0)
    r = objet.sceneRect
    cx, cy = (r.left() + r.right()) / 2, (r.top() + r.bottom()) / 2
    pleine = [e for e in objet.emises if e[0] == 0]
    echecs = []
    premiere = pleine[0]
    # La première tuile contient le centre de la vue.
    if not (
        premiere[1] <= cx < premiere[1] + 512 and premiere[2] <= cy < premiere[2] + 512
    ):
        echecs.append(
            "la première tuile (%d, %d) ne couvre pas le centre" % premiere[1:3]
        )
    # Les distances croissent sur les tuiles du rectangle central, qui
    # précèdent les bandes périphériques.
    rects = objet.calculate_load_rects()
    m = rects[0]
    centrales = [e for e in pleine if m[0] <= e[1] < m[2] and m[1] <= e[2] < m[3]]
    # Centre réel de chaque tuile : celles du bord sont plus étroites que 512.
    distances = [
        (e[1] + min(512, m[2] - e[1]) / 2 - cx) ** 2
        + (e[2] + min(512, m[3] - e[2]) / 2 - cy) ** 2
        for e in centrales
    ]
    if distances != sorted(distances):
        echecs.append("tuiles centrales hors d'ordre de distance")
    if pleine[: len(centrales)] != centrales:
        echecs.append("une tuile périphérique passe avant le rectangle central")
    return echecs, "%d tuiles centrales ordonnées" % len(centrales)


def casCouvertureIntacte(chemin):
    echecs = []
    for visible in (0, 1):
        objet = preparer(chemin, visible)
        vues = [(e[0], e[1], e[2]) for e in objet.emises]
        if len(vues) != len(set(vues)):
            echecs.append("tuile émise deux fois (groupe visible %d)" % visible)
        # Quadrillage attendu, calculé indépendamment sur les cinq rectangles.
        attendu = set()
        for rect in objet.calculate_load_rects():
            for apercu, groupe in ((1, 2), (0, 1), (-1, 0)):
                if apercu == -1:
                    mx, my, sx, sy = objet.width, objet.height, 1.0, 1.0
                else:
                    b = objet.ds.apercus[apercu]
                    mx, my = b.XSize, b.YSize
                    sx, sy = objet.width / mx, objet.height / my
                x0 = max(0, min(int(rect[0] / sx), mx))
                y0 = max(0, min(int(rect[1] / sy), my))
                x1 = max(0, min(int(rect[2] / sx), mx))
                y1 = max(0, min(int(rect[3] / sy), my))
                for x in range(x0, x1, 512):
                    for y in range(y0, y1, 512):
                        attendu.add((groupe, round(x * sx), round(y * sy)))
        if set(vues) != attendu:
            echecs.append(
                "couverture changée (groupe visible %d) : %d manquantes, %d en trop"
                % (visible, len(attendu - set(vues)), len(set(vues) - attendu))
            )
    return echecs, "%d tuiles, aucune perdue ni doublée" % len(vues)


def casRehaussementPleineResolutionDessus(chemin):
    """La fenêtre de rehaussement met toutes les tuiles dans une même scène, au
    même Z, sans groupe masqué : la dernière insérée passe dessus. Chaque tuile
    pleine résolution doit donc arriver après les aperçus qu'elle recouvre
    (revue 3B.4, #36)."""
    arbre = ast.parse(io.open(chemin, encoding="utf-8").read())
    classe = next(
        n
        for n in ast.walk(arbre)
        if isinstance(n, ast.ClassDef) and n.name == "enhanceManager"
    )
    valeurs = [
        n.value.value
        for n in ast.walk(classe)
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Attribute)
        and n.targets[0].attr == "groupeVisible"
        and isinstance(n.value, ast.Constant)
    ]
    # Sans affectation, threadShow garde sa valeur par défaut.
    visible = valeurs[0] if valeurs else 0
    objet = preparer(chemin, visible)
    pleines = [(k, e) for k, e in enumerate(objet.emises) if e[0] == 0]
    apercus = [(k, e) for k, e in enumerate(objet.emises) if e[0] == 1]
    recouvertes = 0
    for kp, p in pleines:
        for ka, a in apercus:
            # Tolérance d'un pixel d'aperçu : la troncature des bornes en
            # coordonnées d'aperçu fait déborder une tuile de bord d'une
            # fraction de pixel sur le rectangle voisin.
            marge = a[3]
            if (
                a[1] + marge < p[1] + p[5]
                and p[1] + marge < a[1] + a[5]
                and a[2] + marge < p[2] + p[6]
                and p[2] + marge < a[2] + a[6]
                and ka > kp
            ):
                recouvertes += 1
                break
    echecs = []
    if recouvertes:
        echecs.append(
            "%d tuiles pleine résolution recouvertes par un aperçu arrivé après"
            % recouvertes
        )
    return echecs, "groupe posé à %d, pleine résolution au-dessus" % visible


CAS = (
    ("aucun sommeil entre les tuiles", casSansSommeil),
    ("rehaussement : pleine résolution dessus", casRehaussementPleineResolutionDessus),
    ("échelle de travail : pleine résolution", casPleineResolutionDabord),
    ("vue éloignée : aperçu d'abord", casApercuDabord),
    ("rectangle central : du centre au bord", casDuCentreVersLExterieur),
    ("couverture inchangée", casCouvertureIntacte),
)


def executer(chemin):
    print("Module testé : %s\n" % chemin)
    total = []
    for libelle, fonction in CAS:
        echecs, note = fonction(chemin)
        total.extend(echecs)
        print("%-6s %-42s %s" % ("OK" if not echecs else "ECHEC", libelle, note))
        for echec in echecs:
            print("       %s" % echec)
    print()
    if total:
        print("%d écart(s) relevé(s)." % len(total))
        return 1
    print("Les tuiles visibles arrivent d'abord, sans sommeil.")
    return 0


if __name__ == "__main__":
    sys.exit(executer(sys.argv[1] if len(sys.argv) > 1 else MODULE_DEFAUT))
