import time

from qgis.core import QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import (
    QCoreApplication,
    QEvent,
    QEventLoop,
    QObject,
    QPoint,
    Qt,
    QTimer,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QCursor, QKeyEvent
from qgis.PyQt.QtWidgets import qApp

from . import confinementCurseur, paliersZoom
from .config import (
    NAVIGATION_DEFILEMENT_INTERVALLE_MS,
    NAVIGATION_DEFILEMENT_VITESSE_MAX_PX_S,
    NAVIGATION_TRACE_RECENTRAGE_INTERVALLE_S,
    NAVIGATION_TRACE_RECENTRAGE_SEUIL_PAR_S,
    NAVIGATION_ZOOM_FACTEUR_AU_DELA,
    NAVIGATION_ZOOM_PALIERS,
    NAVIGATION_ZONE_SURE_ALERTE_DELAI_MS,
    NAVIGATION_ZONE_SURE_COTE_MIN_PX,
    NAVIGATION_ZONE_SURE_MARGE_MAX_PX,
    NAVIGATION_ZONE_SURE_MARGE_MIN_PX,
    NAVIGATION_ZONE_SURE_MARGE_RATIO,
)
from .journal import avertir_utilisateur, obtenir_journal

journal = obtenir_journal(__name__)


class keyboardInterceptor(QObject):
    def __init__(self, tool):
        super().__init__()
        self.tool = tool

    def eventFilter(self, obj, event):
        if event.type() in [QEvent.ShortcutOverride, QEvent.KeyPress]:
            event.accept()
            self.tool.keyPressEvent(event)
            return True
        return False


class navigationMapTool(QgsMapTool):
    # Les modificateurs voyagent avec le clic : la sélection additive (Ctrl ou
    # Maj) en a besoin, et ils étaient perdus ici, event.modifiers() n'étant lu
    # que par la roulette.
    mouseClicked = pyqtSignal(Qt.MouseButton, tuple, Qt.KeyboardModifiers)
    mouseMoved = pyqtSignal(tuple)
    # Pas de défilement en bordure, en unités de carte, émis après que le
    # canevas a bougé et avant la position du curseur qui en découle :
    # stereoPhoto déplace les deux vues d'autant, puis la croix suit mouseMoved.
    defilementBordure = pyqtSignal(float, float)
    wheelActivate = pyqtSignal(int, Qt.KeyboardModifier, tuple)
    keybordSignal = pyqtSignal(QKeyEvent)

    def __init__(self, canvas, iface):
        super().__init__(canvas)
        self.canvas = canvas
        self.iface = iface
        self.lastMousePos = None
        self.currentMouseCoord = None
        self.lastEmittedCoord = None

        self.ignoringSyntheticMove = False

        # Comportement de navigation. False : les photos
        # défilent sous un curseur ramené au centre par recenterMouse().
        # True : le curseur parcourt les photos sans être ramené au centre ;
        # la bande de marge autour de la zone sûre fait défiler canevas et
        # vues (defilerEnBordure()). Dans les deux cas, le curseur est confiné
        # au canevas (majConfinement(), D-33).
        # L'état est posé par stereoPhoto, qui porte le bouton de bascule.
        self.curseurLibre = False

        # Vrai entre activateMapTool() et deactivateMapTool(). Le changement de
        # paire passe par ces deux méthodes sans changer l'outil du canevas :
        # canvas.mapTool() ne suffit donc pas à dire si la navigation répond.
        self.navigationActive = False

        # Confinement posé par cet outil, et le rectangle physique en vigueur :
        # rien n'est relâché qui n'ait été posé ici, et le rectangle n'est
        # renvoyé au système que s'il a changé.
        self.confinementPose = False
        self.rectConfine = None

        # Défilement en bordure du mode curseur libre. La minuterie prend le
        # relais des événements de mouvement, qui cessent quand la souris est
        # immobile dans la bande.
        self.minuterieDefilement = QTimer()
        self.minuterieDefilement.setInterval(NAVIGATION_DEFILEMENT_INTERVALLE_MS)
        self.minuterieDefilement.timeout.connect(self.defilerEnBordure)

        # Réduit un pas de défilement avant qu'il soit appliqué : posée par
        # stereoPhoto, qui connaît la limite du bloc de photos. None : aucun
        # bornage, l'outil restant utilisable seul.
        self.limiterPas = None

        self.rubberBand = QgsRubberBand(
            self.canvas, QgsWkbTypes.GeometryType.LineGeometry
        )
        self.rubberBand.setColor(Qt.red)
        self.rubberBand.setWidth(2)
        self.drawing = False
        self.activateDrawing = False

        # Zone sûre du piège à souris. None : zone inutilisable, piège levé.
        self.safeRect = None
        self.centerGlobalPos = None

        # Vrai quand la zone est jugée inutilisable : porté à part de
        # safeRect, qui vaut aussi None avant le premier calcul.
        self.zoneSureLevee = False

        # Alerte de canevas trop petit : différée par cette minuterie, et
        # relancée à chaque recalcul tant que la condition tient (voir
        # updateSafeZone()). Le drapeau évite de répéter le message tant que le
        # canevas n'a pas retrouvé une zone utilisable.
        self.minuterieAlerteZoneSure = QTimer()
        self.minuterieAlerteZoneSure.setSingleShot(True)
        self.minuterieAlerteZoneSure.timeout.connect(self.avertirZoneSureLevee)
        self.alerteZoneSureAffichee = False

        # Diagnostic du piège (voir tracerRecentrages()).
        self.recentragesDepuisTrace = 0
        self.derniereTraceRecentrage = time.monotonic()

        # 125Hz Timer (8ms)
        # self.sendPosTimer = QTimer()
        # self.sendPosTimer.setInterval(16) #Diminuer à 60 hz
        # self.sendPosTimer.setTimerType(Qt.PreciseTimer)
        # self.sendPosTimer.timeout.connect(self.sendMouseMovePos)

        self.interceptor = keyboardInterceptor(self)

    def eventFilter(self, obj, event):

        if event.type() == QEvent.MouseMove:
            if self.ignoringSyntheticMove:
                return True

            new_pixel_pos = event.pos()

            # Curseur centré : le mouvement de la main passe par la même limite
            # du bloc de photos que le défilement du curseur libre (D-34). Sans
            # elle, le canevas suivait la souris au-delà du dernier modèle, dans
            # une zone sans image.
            if not self.curseurLibre:
                new_pixel_pos = self.retenirALaLimiteDuBloc(new_pixel_pos)

            self.traiterPosition(new_pixel_pos)

            # Le confinement est revu à chaque mouvement, dans les deux modes,
            # pour suivre une fenêtre déplacée au clavier ; le rectangle étant
            # retenu, l'appel au système n'a lieu que s'il a changé.
            self.majConfinement()

            # Curseur libre : pas de recentrage. Le curseur reste où la main
            # l'a mis, borné au canevas, et la bande de marge démarre ou
            # arrête le défilement.
            if self.curseurLibre:
                self.majDefilement(new_pixel_pos)
                return False

            # Piège à souris, propre au mode synchronisé : sorti de la zone
            # sûre, le curseur est ramené au centre et la carte suit.
            # `is not None` et non une évaluation booléenne : None est
            # désormais un état porté (zone jugée inutilisable, piège levé)
            # qu'il faut distinguer explicitement. Une zone vide était déjà
            # écartée par l'ancienne garde booléenne (PyQt5 rend un QRect vide
            # faux), mais silencieusement : le piège cessait d'agir sans que
            # rien ne le signale, et la course du curseur se trouvait limitée
            # à la taille du canevas.
            if self.safeRect is not None and not self.safeRect.contains(new_pixel_pos):
                self.recenterMouse()
                return True

        elif event.type() == QEvent.Leave:
            # Le curseur ne sort du canevas que si le confinement est levé :
            # dialogue modal, autre fenêtre active, ou système qui ne sait pas
            # confiner. Le défilement s'arrête, la minuterie ne lisant pas la
            # souris au-delà du canevas.
            self.arreterDefilement()
            self.retenirCurseur()

        elif event.type() == QEvent.Resize:
            self.majConfinement()

        return False

    def retenirALaLimiteDuBloc(self, pixel):
        """Position du curseur centré, retenue à la limite du bloc de photos.

        Le déplacement depuis la dernière coordonnée est soumis à `limiterPas`,
        comme un pas de défilement du curseur libre. S'il est réduit, le
        curseur est remis au point retenu, par un déplacement synthétique que
        le filtre ignore. Rend le pixel à traiter.
        """
        if self.limiterPas is None or self.currentMouseCoord is None:
            return pixel
        avant = self.currentMouseCoord
        apres = self.toMapCoordinates(pixel)
        dx = apres.x() - avant.x()
        dy = apres.y() - avant.y()
        # La limite est reculée au-delà du cadrage : la croix, au centre de
        # la vue, doit pouvoir atteindre le bord de l'image.
        retenuX, retenuY = self.limiterPas(dx, dy, auDelaDuCadrage=True)
        if (retenuX, retenuY) == (dx, dy):
            return pixel

        point = self.toCanvasCoordinates(
            QgsPointXY(avant.x() + retenuX, avant.y() + retenuY)
        )
        retenu = QPoint(round(point.x()), round(point.y()))
        self.ignoringSyntheticMove = True
        QCursor.setPos(self.canvas.viewport().mapToGlobal(retenu))
        QTimer.singleShot(0, self.clearSyntheticGuard)
        return retenu

    def traiterPosition(self, pixel):
        """Position du curseur sur le canevas : coordonnée émise et tracé suivi.

        Appelée à chaque mouvement de souris, et à chaque pas de défilement en
        bordure : là, le curseur est immobile mais le canevas a bougé sous lui,
        et la coordonnée qu'il désigne a changé.
        """
        self.currentMouseCoord = self.toMapCoordinates(pixel)
        self.lastMousePos = pixel

        if self.currentMouseCoord != self.lastEmittedCoord:
            coordFormat = (
                float(self.currentMouseCoord.x()),
                float(self.currentMouseCoord.y()),
            )
            self.mouseMoved.emit(coordFormat)
            self.lastEmittedCoord = self.currentMouseCoord

        if self.drawing:
            mapPoint = self.currentMouseCoord
            if self.rubberBand.numberOfVertices() > 1:
                self.rubberBand.movePoint(mapPoint)
            else:
                self.rubberBand.addPoint(mapPoint)

    # --- Confinement au canevas, mode curseur libre --------------------------
    #
    # Sorti du canevas, le curseur glissait vers la fenêtre des vues photo ou
    # hors de QGIS : la navigation cessait de répondre et la croix sautait au
    # point de retour. Il est borné au canevas tant que la navigation répond.
    # Pour quitter le canevas, Échap passe hors synchronisation et `C` revient
    # à la navigation synchronisée.

    def conditionsConfinement(self):
        """Vrai si le curseur doit être retenu dans le canevas.

        Dans les deux modes de navigation (D-33). En curseur centré, le
        recentrage ne vient qu'après coup : sur un geste rapide, le curseur
        franchissait le bord du canevas avant l'événement qui l'aurait ramené
        au centre, et se perdait dans QGIS. Borné par le système, il bute au
        bord et le mouvement suivant le recentre. Le curseur centré n'est
        retenu que si le piège à souris agit (zone sûre utilisable) : sans
        lui, rien ne le ramènerait au centre.

        Jamais quand un dialogue modal ou une autre fenêtre a la main : le
        curseur doit pouvoir y répondre.
        """
        return (
            self.navigationActive
            and (self.curseurLibre or self.safeRect is not None)
            and qApp.applicationState() == Qt.ApplicationActive
            and qApp.activeModalWidget() is None
            and qApp.activeWindow() is self.canvas.window()
        )

    def rectConfinementPhysique(self):
        """Rectangle du canevas en pixels physiques du système, ou None."""
        vue = self.canvas.viewport()
        coin = vue.mapToGlobal(QPoint(0, 0))
        ecran = vue.screen() if hasattr(vue, "screen") else qApp.screenAt(coin)
        if ecran is None:
            return None
        origine = ecran.geometry().topLeft()
        return confinementCurseur.rectPhysique(
            coin.x(),
            coin.y(),
            vue.width(),
            vue.height(),
            (origine.x(), origine.y()),
            ecran.devicePixelRatio(),
        )

    def majConfinement(self, *_):
        """Pose, ajuste ou lève le confinement selon l'état de la navigation.

        Reçoit aussi les arguments des signaux de l'application, ignorés.
        """
        if self.conditionsConfinement():
            rect = self.rectConfinementPhysique()
            if rect is None or rect == self.rectConfine:
                return
            self.confinementPose = confinementCurseur.confiner(*rect)
            self.rectConfine = rect if self.confinementPose else None
        elif self.confinementPose:
            confinementCurseur.liberer()
            self.confinementPose = False
            self.rectConfine = None

    def debrancherConfinement(self):
        for signal in (qApp.applicationStateChanged, qApp.focusWindowChanged):
            try:
                signal.disconnect(self.majConfinement)
            except TypeError:
                # Pas branché : désactivation sans activation préalable.
                pass

    def retenirCurseur(self):
        """Repli sans confinement du système : ramène le curseur au bord.

        Le curseur est remis au dernier point connu du canevas, borné à son
        rectangle. Il a pu sortir d'un geste rapide, la sortie n'étant vue
        qu'après coup.
        """
        if self.confinementPose or not self.conditionsConfinement():
            return
        if self.lastMousePos is None:
            return
        cadre = self.canvas.viewport().rect()
        bord = QPoint(
            min(max(self.lastMousePos.x(), cadre.left()), cadre.right()),
            min(max(self.lastMousePos.y(), cadre.top()), cadre.bottom()),
        )
        QCursor.setPos(self.canvas.viewport().mapToGlobal(bord))

    def relireCoordonneeSouris(self):
        """Coordonnée sous le curseur relue après un zoom qui ne vient pas de lui.

        Le zoom change le terrain sous un curseur immobile : la coordonnée
        retenue au dernier mouvement est alors périmée, et un clic posé sans
        bouger la souris tombait sur l'ancien terrain. La roulette la relit
        d'elle-même ; le zoom au clavier passe par stereoPhoto et appelle ceci.
        Comme pour un pas de défilement en bordure, la position est traitée
        comme un mouvement : coordonnée émise vers la croix, tracé suivi.
        """
        if self.lastMousePos is not None:
            self.traiterPosition(self.lastMousePos)

    def ramenerCurseurAuCentre(self):
        """Curseur au centre du canevas, sans mouvement émis.

        Appelée par stereoPhoto au passage en curseur libre, une fois le
        canevas recentré sur les vues : la croix, au centre des vues, se trouve
        alors sous le curseur.
        """
        self.updateSafeZone()
        if not self.centerGlobalPos:
            return
        self.ignoringSyntheticMove = True
        QCursor.setPos(self.centerGlobalPos)
        centre = self.canvas.viewport().rect().center()
        self.lastMousePos = centre
        self.currentMouseCoord = self.toMapCoordinates(centre)
        self.lastEmittedCoord = self.currentMouseCoord
        QTimer.singleShot(20, self.clearSyntheticGuard)

    # --- Défilement en bordure, mode curseur libre --------------------------
    #
    # Le recentrage par saut du mode synchronisé n'est pas transposable ici :
    # sans ramener le curseur au centre, recentrer le canevas changerait la
    # coordonnée sous un curseur resté au bord, et la croix y sauterait de
    # nouveau au mouvement suivant. Le canevas avance donc par petits pas tant
    # que le curseur est dans la bande de marge, et les vues avancent d'autant :
    # le curseur, la croix et le terrain sous eux restent accordés.

    @staticmethod
    def vecteurDefilement(x, y, zone, cadre):
        """Direction et intensité du défilement, chaque axe dans [-1, 1].

        `zone` et `cadre` sont des (gauche, haut, droite, bas) en pixels : la
        zone sûre et le rectangle du canevas. Nul dans la zone sûre, la valeur
        croît avec la profondeur dans la bande et vaut 1 au bord du canevas.
        Axe y vers le bas, comme les pixels.
        """

        def axe(valeur, debutZone, finZone, debutCadre, finCadre):
            if valeur < debutZone:
                marge = max(debutZone - debutCadre, 1)
                return -min((debutZone - valeur) / marge, 1.0)
            if valeur > finZone:
                marge = max(finCadre - finZone, 1)
                return min((valeur - finZone) / marge, 1.0)
            return 0.0

        return (
            axe(x, zone[0], zone[2], cadre[0], cadre[2]),
            axe(y, zone[1], zone[3], cadre[1], cadre[3]),
        )

    def vecteurSousCurseur(self, pixel):
        """Vecteur de défilement pour une position du canevas, ou None."""
        if not self.curseurLibre or self.safeRect is None:
            return None

        cadre = self.canvas.viewport().rect()
        if not cadre.contains(pixel):
            return None

        zone = self.safeRect
        vx, vy = self.vecteurDefilement(
            pixel.x(),
            pixel.y(),
            (zone.left(), zone.top(), zone.right(), zone.bottom()),
            (cadre.left(), cadre.top(), cadre.right(), cadre.bottom()),
        )
        if vx == 0 and vy == 0:
            return None
        return vx, vy

    def majDefilement(self, pixel):
        """Démarre ou arrête le défilement selon la position du curseur."""
        if self.vecteurSousCurseur(pixel) is None:
            self.arreterDefilement()
        elif not self.minuterieDefilement.isActive():
            # Premier pas immédiat : attendre l'intervalle ferait sentir un
            # retard à l'entrée dans la bande.
            self.defilerEnBordure()
            self.minuterieDefilement.start()

    def arreterDefilement(self):
        self.minuterieDefilement.stop()

    def defilerEnBordure(self):
        """Un pas de défilement : canevas, puis vues, puis croix.

        La position est relue au système et non reprise du dernier événement :
        la souris peut avoir quitté le canevas sans que l'événement de sortie
        soit encore arrivé.
        """
        pixel = self.canvas.viewport().mapFromGlobal(QCursor.pos())
        vecteur = self.vecteurSousCurseur(pixel)
        if vecteur is None:
            self.arreterDefilement()
            return

        pas = NAVIGATION_DEFILEMENT_VITESSE_MAX_PX_S * (
            NAVIGATION_DEFILEMENT_INTERVALLE_MS / 1000
        )
        centrePixel = self.canvas.viewport().rect().center()
        cible = QPoint(
            centrePixel.x() + round(vecteur[0] * pas),
            centrePixel.y() + round(vecteur[1] * pas),
        )

        # Le pas passe par toMapCoordinates() plutôt que par
        # mapUnitsPerPixel() : la conversion tient compte d'une rotation du
        # canevas et du sens inverse de l'axe y.
        avant = self.toMapCoordinates(centrePixel)
        apres = self.toMapCoordinates(cible)
        dx = apres.x() - avant.x()
        dy = apres.y() - avant.y()
        if self.limiterPas is not None:
            # La minuterie continue de tourner sur un pas annulé : le curseur
            # qui longe la limite du bloc reprend dès qu'une direction s'ouvre.
            dx, dy = self.limiterPas(dx, dy)
        if dx == 0 and dy == 0:
            return

        centre = self.canvas.center()
        self.canvas.setCenter(QgsPointXY(centre.x() + dx, centre.y() + dy))
        self.canvas.refresh()

        self.defilementBordure.emit(dx, dy)
        self.traiterPosition(pixel)

    def canvasPressEvent(self, event):

        mapPoint = self.toMapCoordinates(event.pos())
        coordFormat = (float(mapPoint.x()), float(mapPoint.y()))
        self.mouseClicked.emit(event.button(), coordFormat, event.modifiers())

        if self.activateDrawing:
            if event.button() == Qt.LeftButton:
                if not self.drawing:
                    self.rubberBand.reset(QgsWkbTypes.GeometryType.LineGeometry)
                    self.rubberBand.addPoint(mapPoint)
                    self.drawing = True
                else:
                    self.rubberBand.addPoint(mapPoint)

            elif event.button() == Qt.RightButton and self.drawing:
                self.reinitialiserTrace()

        event.accept()

    def reinitialiserTrace(self):
        """Efface la bande élastique du tracé en cours sur le canevas.

        Appelée au clic droit, mais aussi par `annulerTraceEnCours()` de
        stereoPhoto : le tracé s'abandonne au changement d'outil et
        au changement de modèle photo, et la bande élastique doit partir avec
        lui. Elle restait auparavant à l'écran, figurant un geste qui n'existait
        plus.
        """
        self.drawing = False
        self.rubberBand.reset(QgsWkbTypes.GeometryType.LineGeometry)

    def reconstruireTrace(self, sommets):
        """Redessine la bande élastique à partir des sommets du tracé.

        Appelée quand un sommet est retiré (QST-2026-003). La bande est
        reconstruite plutôt que raccourcie : elle reçoit un point à chaque
        clic gauche, même quand stereoPhoto refuse le sommet faute
        d'altitude, et peut donc déjà compter plus de points que le tracé.
        Le dernier point suit la souris, comme dans `traiterPosition()`.
        """
        self.rubberBand.reset(QgsWkbTypes.GeometryType.LineGeometry)
        if not sommets:
            self.drawing = False
            return

        for sommet in sommets:
            self.rubberBand.addPoint(QgsPointXY(sommet.x(), sommet.y()), False)

        souris = self.currentMouseCoord
        if souris is None:
            souris = QgsPointXY(sommets[-1].x(), sommets[-1].y())
        self.rubberBand.addPoint(souris, True)
        self.drawing = True

    def recenterMouse(self):
        if self.curseurLibre:
            # Pas de recentrage en curseur libre : le curseur est confiné au
            # canevas, et la bordure fait défiler canevas et vues, voir
            # defilerEnBordure().
            return

        if not self.centerGlobalPos or not self.currentMouseCoord:
            return

        if self.ignoringSyntheticMove:
            return

        self.tracerRecentrages()

        target_map_coord = self.currentMouseCoord

        # Lock the filter and warp
        self.ignoringSyntheticMove = True
        # Snap map to current coord
        self.canvas.setCenter(self.currentMouseCoord)
        self.canvas.refresh()

        QCursor.setPos(self.centerGlobalPos)

        self.currentMouseCoord = target_map_coord
        self.lastEmittedCoord = target_map_coord

        # Wait 20ms for OS to finish the jump before unlocking the filter
        # QTimer.singleShot(20, self.clearSyntheticGuard)
        QCoreApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        QTimer.singleShot(0, self.clearSyntheticGuard)

    def clearSyntheticGuard(self):
        self.ignoringSyntheticMove = False

    def sendMouseMovePos(self):
        if self.currentMouseCoord != self.lastEmittedCoord:
            coordFormat = (
                float(self.currentMouseCoord.x()),
                float(self.currentMouseCoord.y()),
            )
            self.mouseMoved.emit(coordFormat)
            self.lastEmittedCoord = self.currentMouseCoord

    def wheelEvent(self, event):
        factor = event.angleDelta().y()
        if factor == 0:
            # Geste horizontal (molette inclinée, pavé tactile) : sans
            # composante verticale, il était lu comme un cran avant, de zoom
            # avec CTRL, de parallaxe sans. Il ne commande ni l'un ni l'autre.
            event.accept()
            return
        direction = -1 if factor < 0 else 1
        if event.modifiers() & Qt.ControlModifier:
            # Un cran change l'échelle d'un incrément du palier courant, et non
            # du facteur de QGIS (EF-01, paliersZoom.py).
            paliersZoom.zoomerCanevas(
                self.canvas,
                paliersZoom.AVANT if direction == 1 else paliersZoom.ARRIERE,
                NAVIGATION_ZOOM_PALIERS,
                NAVIGATION_ZOOM_FACTEUR_AU_DELA,
            )
            self.canvas.refresh()
            # Le zoom change le terrain sous le curseur, qui n'a pas bougé :
            # la coordonnée retenue au dernier mouvement est périmée. En curseur
            # libre, la croix serait placée sur l'ancien terrain.
            self.currentMouseCoord = self.toMapCoordinates(event.pos())

        coordFormat = (
            float(self.currentMouseCoord.x()),
            float(self.currentMouseCoord.y()),
        )
        self.wheelActivate.emit(direction, event.modifiers(), coordFormat)
        event.accept()

    def activate(self):
        super().activate()
        self.activateMapTool()

    def activateMapTool(self):
        self.navigationActive = True
        self.updateSafeZone()

        # Install trap on the viewport
        self.canvas.viewport().installEventFilter(self)
        self.canvas.setMouseTracking(True)

        # Curseur amené au centre à l'activation, en mode synchronisé seulement :
        # en mode curseur libre, il doit rester là où le photo-interprète l'a mis.
        if self.centerGlobalPos and not self.curseurLibre:
            self.ignoringSyntheticMove = True
            QCursor.setPos(self.centerGlobalPos)
            QTimer.singleShot(20, self.clearSyntheticGuard)

        # self.sendPosTimer.start()
        qApp.installEventFilter(self.interceptor)
        self.canvas.setFocus()

        # Le confinement suit l'état de l'application : levé quand une autre
        # fenêtre ou un dialogue modal prend la main, reposé au retour. Le
        # branchement est rompu d'abord : le changement de paire réactive
        # l'outil sans toujours l'avoir désactivé.
        self.debrancherConfinement()
        qApp.applicationStateChanged.connect(self.majConfinement)
        qApp.focusWindowChanged.connect(self.majConfinement)
        self.majConfinement()

        # Après un changement de paire, le curseur peut être resté dans la
        # bande : le défilement reprend à l'intervalle suivant. Pas de pas
        # immédiat ici, l'activation pouvant venir d'un pas de défilement.
        if self.curseurLibre:
            pixel = self.canvas.viewport().mapFromGlobal(QCursor.pos())
            if self.vecteurSousCurseur(pixel) is not None:
                self.minuterieDefilement.start()

    def deactivate(self):
        self.deactivateMapTool()
        super().deactivate()

    def deactivateMapTool(self):
        # L'alerte en attente tombe avec l'outil : la taille du canevas ne
        # demande plus rien à l'utilisateur dès que la navigation s'arrête.
        self.minuterieAlerteZoneSure.stop()
        self.arreterDefilement()
        self.navigationActive = False
        self.debrancherConfinement()
        self.majConfinement()
        self.canvas.viewport().removeEventFilter(self)
        # self.sendPosTimer.stop()
        self.rubberBand.reset(QgsWkbTypes.GeometryType.LineGeometry)
        qApp.removeEventFilter(self.interceptor)
        self.drawing = False

    def updateSafeZone(self):
        """Recalcule la zone sûre du piège à souris et le centre du canevas.

        La marge n'est pas une constante : une marge fixe de 150 px exige un
        canevas de plus de 300 px de côté, condition remplie au poste de
        stéréoscopie mais pas sur un canevas réduit par les panneaux latéraux.
        Elle suit donc une part de la dimension du canevas, bornée en pixels.

        Sous un côté minimal, la zone est jugée inutilisable et mise à None :
        le piège est levé pour ce canevas plutôt que de recentrer le curseur à
        chaque mouvement.

        La condition est portée au bandeau de QGIS par `avertirZoneSureLevee()`
        seulement, après un délai que la minuterie relance ici à chaque recalcul.
        Le canevas passe en effet par des tailles minuscules que personne ne
        voit : au montage de la fenêtre de QGIS, à l'ouverture du panneau de
        l'extension, et tout au long d'un déplacement de panneau latéral.
        Avertir sur l'état de passage remplissait le bandeau d'un message
        d'action impossible, le canevas étant déjà redevenu grand.
        """
        rect = self.canvas.viewport().rect()

        margeX = self.margeZoneSure(rect.width())
        margeY = self.margeZoneSure(rect.height())
        zone = rect.adjusted(margeX, margeY, -margeX, -margeY)

        if (
            zone.width() < NAVIGATION_ZONE_SURE_COTE_MIN_PX
            or zone.height() < NAVIGATION_ZONE_SURE_COTE_MIN_PX
        ):
            journal.debug(
                "Canevas de %dx%d px : zone sûre inutilisable, piège levé ; "
                "alerte différée de %d ms",
                rect.width(),
                rect.height(),
                NAVIGATION_ZONE_SURE_ALERTE_DELAI_MS,
            )
            self.safeRect = None
            self.zoneSureLevee = True
            self.minuterieAlerteZoneSure.start(NAVIGATION_ZONE_SURE_ALERTE_DELAI_MS)
        else:
            self.minuterieAlerteZoneSure.stop()
            if self.zoneSureLevee:
                # Le rétablissement reste au journal : l'utilisateur vient
                # d'agrandir le canevas, il n'a pas besoin qu'on le lui dise.
                journal.info(
                    "Canevas de %dx%d px : zone sûre de %dx%d px, "
                    "piège à souris rétabli.",
                    rect.width(),
                    rect.height(),
                    zone.width(),
                    zone.height(),
                )
            self.zoneSureLevee = False
            self.alerteZoneSureAffichee = False
            journal.debug(
                "Zone sûre : %dx%d px (marges %d/%d) pour un canevas de %dx%d px",
                zone.width(),
                zone.height(),
                margeX,
                margeY,
                rect.width(),
                rect.height(),
            )
            self.safeRect = zone

        self.centerGlobalPos = self.canvas.viewport().mapToGlobal(rect.center())

    def avertirZoneSureLevee(self):
        """Porte au bandeau de QGIS un canevas resté trop petit.

        Appelée par la minuterie de `updateSafeZone()`, donc seulement sur une
        condition qui tient depuis NAVIGATION_ZONE_SURE_ALERTE_DELAI_MS : la
        disposition de la fenêtre est stabilisée, et la taille annoncée est
        celle que l'utilisateur a réellement sous les yeux : elle est relue ici
        plutôt que reprise du calcul qui a armé la minuterie.

        Le message va au bandeau, et pas seulement au journal : la condition
        demande une action de l'utilisateur, et le journal n'est pas consulté en
        cours de photo-interprétation. Durée nulle : le message reste affiché
        jusqu'à ce qu'il le ferme.
        """
        if not self.zoneSureLevee or self.alerteZoneSureAffichee:
            # Canevas agrandi entre-temps, ou condition déjà signalée.
            return

        rect = self.canvas.viewport().rect()
        avertir_utilisateur(
            f"Canevas de {rect.width()}x{rect.height()} px trop petit "
            "pour la navigation : le curseur ne peut plus être ramené "
            "au centre et sa course est limitée à la largeur du "
            "canevas. Agrandir le canevas de QGIS en réduisant, repliant "
            "ou détachant les panneaux latéraux.",
            duree_secondes=0,
        )
        self.alerteZoneSureAffichee = True

    @staticmethod
    def margeZoneSure(dimension):
        """Marge (pixels) à retirer de chaque côté pour une dimension donnée."""
        marge = int(dimension * NAVIGATION_ZONE_SURE_MARGE_RATIO)
        marge = max(marge, NAVIGATION_ZONE_SURE_MARGE_MIN_PX)
        return min(marge, NAVIGATION_ZONE_SURE_MARGE_MAX_PX)

    def tracerRecentrages(self):
        """Compte les recentrages et en trace le taux, par intervalles.

        Un recentrage par mouvement de souris est le symptôme d'une zone sûre
        trop étroite : le curseur reste collé au centre et la carte n'avance
        plus que par pas d'un pixel. La trace est agrégée pour ne pas inonder
        le journal, et passe en information au-delà du taux attendu.
        """
        self.recentragesDepuisTrace += 1

        ecoule = time.monotonic() - self.derniereTraceRecentrage
        if ecoule < NAVIGATION_TRACE_RECENTRAGE_INTERVALLE_S:
            return

        taux = self.recentragesDepuisTrace / ecoule
        zone = (
            f"{self.safeRect.width()}x{self.safeRect.height()}"
            if self.safeRect is not None
            else "levée"
        )
        tracer = (
            journal.info
            if taux > NAVIGATION_TRACE_RECENTRAGE_SEUIL_PAR_S
            else journal.debug
        )
        tracer(
            "Piège à souris : %d recentrages en %.1f s (%.1f/s), zone sûre %s",
            self.recentragesDepuisTrace,
            ecoule,
            taux,
            zone,
        )

        self.recentragesDepuisTrace = 0
        self.derniereTraceRecentrage = time.monotonic()

    def canvasResizeEvent(self, event):
        self.updateSafeZone()

    def keyPressEvent(self, event):
        self.keybordSignal.emit(event)


# Autre méthode pour le mouse trap Windows seulement

"""
    # Windows cursor clip
    def _clip_windows(self):
        rect = self.canvas.rect()
        top_left = self.canvas.mapToGlobal(rect.topLeft())
        bottom_right = self.canvas.mapToGlobal(rect.bottomRight())
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long),
                        ("top", ctypes.c_long),
                        ("right", ctypes.c_long),
                        ("bottom", ctypes.c_long)]
        r = RECT(top_left.x(), top_left.y(), bottom_right.x(), bottom_right.y())
        ctypes.windll.user32.ClipCursor(ctypes.byref(r))

    def _release_windows(self):
        ctypes.windll.user32.ClipCursor(None)

    """
