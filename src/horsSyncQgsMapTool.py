# -*- coding: utf-8 -*-
"""Outil de carte de l'état hors-synchronisation.

Avant ce module, le raccourci de bascule retirait l'outil de navigation du canevas
(`unsetMapTool`) : l'état atteint n'était pas un mode mais une absence d'outil,
plus aucun code de l'extension ne s'exécutait, et les trois fonctions attendues
dans cet état (zoom à la roulette, navigation « main », changement automatique
de modèle à la limite) étaient irréalisables.

Cet outil occupe cette place. Il déplace et zoome le canevas de QGIS, et laisse
tomber ce qui gêne hors navigation :

- pas de filtre d'événements posé sur `qApp` : les raccourcis natifs de QGIS
  répondent de nouveau ;
- pas de piège à souris : le curseur sort librement du canevas ;
- pas de tracé : l'édition reste à la navigation synchronisée.

Les vues photo suivent le canevas sans que cet outil l'annonce : `stereoPhoto`
écoute `extentsChanged` du canevas, ce qui couvre aussi les gestes natifs de
QGIS, qui ne passent pas par ici. Le seul signal qui reste est le retour à la
navigation synchronisée, qui est un événement clavier et non un changement
d'emprise.

Choisir un outil de QGIS dans sa barre d'outils remplace celui-ci, comme pour
n'importe quel outil de carte. Le raccourci de bascule ramène à la
navigation synchronisée.
"""

from qgis.core import QgsPointXY
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import Qt, pyqtSignal

from . import paliersZoom
from .config import NAVIGATION_ZOOM_FACTEUR_AU_DELA, NAVIGATION_ZOOM_PALIERS


class horsSyncMapTool(QgsMapTool):
    """Zoom, pan « main » et retour, dans l'état atteint hors synchronisation."""

    # Le déplacement et le zoom ne sont pas annoncés : cet outil bouge le
    # canevas lui-même, et stereoPhoto réaligne les vues photo en écoutant
    # extentsChanged du canevas. Un signal de plus ferait deux recadrages par
    # geste, et ne couvrirait toujours pas les gestes natifs de QGIS, qui ne
    # passent pas par ici.
    retourSynchronise = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        # Point de la carte saisi sous le curseur au début du geste de pan.
        # Il reste sous le curseur pendant tout le déplacement.
        self.ancrePan = None

        # Codes de touche de Qt qui ramènent à la navigation synchronisée.
        # stereoPhoto les remplace depuis la table des raccourcis à l'ouverture
        # d'une session : ce module ne lit pas le fichier de paramètres et ne
        # connaît pas la table, il ne reçoit que des codes de touche. La valeur
        # ci-dessous le laisse utilisable seul, et vaut le défaut de la table.
        self.touchesRetour = frozenset([Qt.Key_Escape])

    def canvasPressEvent(self, event):
        # Bouton du milieu : convention de QGIS et d'ArcGIS, hypothèse à
        # confirmer à la DIF aux tests manuels.
        if event.button() == Qt.MiddleButton:
            self.ancrePan = self.toMapCoordinates(event.pos())
            self.canvas.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def canvasMoveEvent(self, event):
        if self.ancrePan is None:
            return

        positionCourante = self.toMapCoordinates(event.pos())
        dx = self.ancrePan.x() - positionCourante.x()
        dy = self.ancrePan.y() - positionCourante.y()
        if dx == 0 and dy == 0:
            return

        # Déplacer le centre de l'écart ramène le point d'ancrage sous le
        # curseur : c'est ce qui donne la sensation de tirer la carte.
        centre = self.canvas.center()
        self.canvas.setCenter(QgsPointXY(centre.x() + dx, centre.y() + dy))
        self.canvas.refresh()

        event.accept()

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton and self.ancrePan is not None:
            self.ancrePan = None
            self.canvas.setCursor(Qt.ArrowCursor)
            event.accept()

    def wheelEvent(self, event):
        # La roulette seule zoome ici, alors qu'elle règle la
        # parallaxe en navigation synchronisée. Le photo-interprète ne règle
        # pas la parallaxe dans un état où les photos ne suivent plus. Les
        # crans suivent les paliers d'échelle de la navigation (EF-01).
        if event.angleDelta().y() == 0:
            # Geste horizontal (molette inclinée, pavé tactile) : il était lu
            # comme un cran de zoom avant.
            event.accept()
            return
        paliersZoom.zoomerCanevas(
            self.canvas,
            paliersZoom.ARRIERE if event.angleDelta().y() < 0 else paliersZoom.AVANT,
            NAVIGATION_ZOOM_PALIERS,
            NAVIGATION_ZOOM_FACTEUR_AU_DELA,
        )
        self.canvas.refresh()

        event.accept()

    def keyPressEvent(self, event):
        if event.key() in self.touchesRetour:
            self.retourSynchronise.emit()
            event.accept()
            return

        # Toute autre touche est laissée à QGIS. C'est la propriété que cet
        # état apporte, et la raison de ne pas rediriger le clavier vers le
        # gestionnaire de la navigation : celui-ci accepte tout, et les
        # raccourcis natifs cesseraient de répondre ici aussi.
        super().keyPressEvent(event)

    def deactivate(self):
        self.ancrePan = None
        super().deactivate()
