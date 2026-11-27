# -*- coding: utf-8 -*-
"""Fils Qt encore vivants confiés à Qt quand leur propriétaire disparaît.

Un `QThread` créé depuis Python appartient à son objet Python. Quand la
dernière référence tombe alors que le fil tourne encore, Qt écrit
« QThread: Destroyed while thread is still running » et interrompt le
processus, sans aucune trame Python au rapport (NAV-07, #65).

Pendant `run()`, la trame Python du fil le retient : le risque se limite à
deux fenêtres, entre `start()` et l'entrée dans `run()`, et entre la sortie de
`run()` et la fin réelle du fil. Une session vivante les franchit sans danger,
ses fils étant attendus ou gardés de côté (`arreterThreadAffichage()`). Le
danger vient de la disparition du propriétaire : session fermée, extension
déchargée, fenêtre de rehaussement remplacée, avec des fils encore vivants
dans une liste qui disparaît avec lui.

`confier_a_qt()` retire ces fils à Python. L'application devient leur parent :
leur destruction ne dépend plus d'une référence Python, et leur fin est
branchée sur `deleteLater()`, que Qt n'exécute qu'après la fin réelle du fil.
C'est le patron que Qt documente pour un fil dont personne n'attend la fin.
"""

from qgis.PyQt.QtCore import QCoreApplication

from .journal import obtenir_journal

_journal = obtenir_journal(__name__)

# Signaux des fils de l'extension vers leur propriétaire, rompus avant que le
# fil soit confié : le propriétaire n'est plus là pour les recevoir.
SIGNAUX_VERS_PROPRIETAIRE = ("newImage", "finished")


def confier_a_qt(fils):
    """Confie à Qt les fils encore en cours de `fils`, et vide la liste.

    Les fils terminés sont simplement relâchés : leur destruction est sûre.
    Retourne le nombre de fils confiés. Le fil doit déjà avoir reçu l'ordre de
    s'arrêter : cette fonction ne l'arrête pas, elle garantit seulement qu'il
    ne sera pas détruit avant sa fin.
    """
    application = QCoreApplication.instance()
    confies = 0
    for fil in [f for f in fils if f is not None]:
        if not fil.isRunning():
            continue
        for nom in SIGNAUX_VERS_PROPRIETAIRE:
            signal = getattr(fil, nom, None)
            if signal is None:
                continue
            try:
                signal.disconnect()
            except TypeError:
                # Aucun récepteur branché : rien à rompre.
                pass
        fil.setParent(application)
        fil.finished.connect(fil.deleteLater)
        # Les signaux ont pu être coupés à l'arrêt du fil : sans ce rappel,
        # finished n'atteindrait jamais deleteLater().
        fil.blockSignals(False)
        confies += 1
    del fils[:]
    if confies:
        _journal.info(
            "%d fil(s) encore en cours confié(s) à Qt, détruit(s) à leur fin",
            confies,
        )
    return confies
