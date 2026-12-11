# -*- coding: utf-8 -*-
"""Écriture dans les couches vectorielles.

Toutes les écritures de l'extension passent par ici, et toutes passent par
l'API de la couche et son tampon d'édition.

Ce qui a changé. Les primitives d'origine, dans `drawFunction.py`, écrivaient
par `dataProvider().addFeature()` entre un `startEditing()` et un
`commitChanges()` immédiat. Écrire par le fournisseur de données va
directement au fichier : l'ajout échappait au tampon, donc
l'annulation était sans effet. Et le `commitChanges()` immédiat des trois
autres refermait la session après chaque geste, ce qui vidait la pile
d'annulation. Multiplier les outils d'édition sur ce chemin aurait multiplié
les gestes irréversibles.

Ici, la session d'édition s'ouvre au premier geste d'écriture et reste ouverte.
Chaque geste est une commande d'édition nommée, donc une frappe d'annulation,
et l'enregistrement est un geste explicite de l'utilisateur.

Trois conséquences de forme, que le banc de tests garde :
aucun `dataProvider()` d'écriture dans le dépôt, aucun `commitChanges()`
ailleurs que dans `enregistrer()`, et aucune sortie de fonction qui laisse une
commande d'édition ouverte. Cette dernière compte autant que les deux autres :
`QUndoStack::canUndo()` rend False tant qu'une macro est en cours, de sorte
qu'une commande oubliée sur un chemin d'erreur désactive l'annulation de la
couche pour le reste de la session, sans que rien ne le signale. Le drapeau
`commandeOuverte` des trois fonctions d'écriture sert à cela, et à ne pas
défaire une commande qui n'a pas été ouverte : l'exception peut survenir avant
le `beginEditCommand()`, et `destroyEditCommand()` défait alors le geste
précédent.

Le module ne porte que ce que les outils d'édition appellent. La suppression
d'entités n'y entre que par le rognage à l'ajout, qui retire une voisine
entièrement recouverte, et par la fusion. L'abandon d'un tampon entier n'en
fait pas partie : l'écrire sans qu'aucun geste ne l'atteigne aurait ajouté du
code inatteignable. QGIS l'offre, dans l'état atteint après la touche Échap.
"""

from qgis.core import (
    Qgis,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsGeometry,
    QgsLineString,
    QgsPoint,
    QgsPointXY,
    QgsProject,
    QgsVectorDataProvider,
    QgsVectorLayerEditUtils,
    QgsVectorLayerUtils,
    QgsWkbTypes,
)
from qgis.utils import iface

import logging

from .journal import obtenir_journal, avertir_utilisateur

# Journal du module; le préfixe « _ » le réserve à l'usage interne
_journal = obtenir_journal(__name__)


def ouvrirEdition(couche):
    """Ouvre la session d'édition de la couche, si elle ne l'est pas déjà.

    L'ouverture est paresseuse, au premier geste d'écriture, et non à la
    désignation de la couche : le panneau d'options désigne une couche éditable
    par défaut, souvent sans intention de l'utilisateur.

    Retourne False et avertit si la couche n'accepte pas l'écriture. Le code
    d'origine ne contrôlait aucun de ces retours : sur une couche en lecture
    seule, le geste était perdu sans un mot.
    """
    if couche is None:
        return False

    if couche.isEditable():
        return True

    if not couche.isValid():
        avertir_utilisateur(
            "La couche « %s » n'est pas valide : aucune modification possible."
            % couche.name()
        )
        return False

    capacites = couche.dataProvider().capabilities()
    manquantes = [
        libelle
        for libelle, drapeau in (
            ("ajout d'entités", QgsVectorDataProvider.AddFeatures),
            ("modification de géométries", QgsVectorDataProvider.ChangeGeometries),
            ("suppression d'entités", QgsVectorDataProvider.DeleteFeatures),
        )
        if not capacites & drapeau
    ]
    if manquantes:
        avertir_utilisateur(
            "La couche « %s » n'accepte pas l'écriture (%s) : elle est en "
            "lecture seule, ou son fichier est verrouillé."
            % (couche.name(), ", ".join(manquantes))
        )
        _journal.warning(
            "Couche %s en lecture seule ; capacités manquantes : %s",
            couche.name(),
            ", ".join(manquantes),
        )
        return False

    if not couche.startEditing():
        avertir_utilisateur(
            "La session d'édition de la couche « %s » n'a pas pu s'ouvrir."
            % couche.name()
        )
        _journal.warning("startEditing() refusé sur la couche %s", couche.name())
        return False

    _journal.info("Session d'édition ouverte sur la couche %s", couche.name())
    return True


def conformerGeometrie(couche, geometrie):
    """Accorde une géométrie au type de la couche, ou dit pourquoi c'est non.

    Retourne `(géométrie ou None, motif)`. Quatre écarts possibles entre ce que
    le geste produit et ce que la couche porte, dont aucun n'était vérifié :

    - couche multipartie et géométrie simple : la géométrie est convertie, sans
      quoi certains fournisseurs refusent l'entité à l'enregistrement, donc
      longtemps après le geste ;
    - couche simple et géométrie multipartie : refus immédiat. C'est le cas de
      la fusion de deux entités disjointes dans un shapefile de polygones ;
    - couche sans Z et géométrie avec Z : la cote est retirée ;
    - couche avec Z et géométrie sans Z : signalé au journal, la garde
      d'altitude devant l'avoir écarté en amont.
    """
    if geometrie is None or geometrie.isNull() or geometrie.isEmpty():
        return None, "La géométrie obtenue est vide."

    typeCouche = couche.wkbType()
    coucheMultiple = QgsWkbTypes.isMultiType(typeCouche)
    geoMultiple = QgsWkbTypes.isMultiType(geometrie.wkbType())

    if coucheMultiple and not geoMultiple:
        if not geometrie.convertToMultiType():
            return None, "La géométrie n'a pas pu être convertie en multipartie."

    if geoMultiple and not coucheMultiple:
        return None, (
            "La couche « %s » ne porte qu'une partie par entité : le résultat, "
            "qui en compte plusieurs, ne peut pas y être écrit. Fusionner des "
            "entités jointives, ou choisir une couche multipartie." % couche.name()
        )

    coucheAUnZ = QgsWkbTypes.hasZ(typeCouche)
    geoAUnZ = QgsWkbTypes.hasZ(geometrie.wkbType())

    if geoAUnZ and not coucheAUnZ:
        geometrie.get().dropZValue()
    elif coucheAUnZ and not geoAUnZ:
        _journal.warning(
            "Géométrie sans altitude écrite dans la couche %s, qui porte un Z",
            couche.name(),
        )

    return geometrie, ""


def transformationVersCouche(couche):
    """Transformation du SCR du projet vers celui de la couche, ou None.

    Les sommets tracés viennent du canevas, donc du SCR du projet. Rien ne
    les convertissait vers le SCR de la couche éditée (EDI-02) : sans effet
    tant que les deux concordent, ce que l'extension pose au choix de la
    couche, mais l'ajout écrivait au mauvais endroit si le SCR du projet
    était changé ensuite. None quand les deux concordent, ou si l'un n'est
    pas valide : il n'y a alors rien à convertir.
    """
    projet = QgsProject.instance()
    source = projet.crs()
    cible = couche.crs()
    if not source.isValid() or not cible.isValid() or source == cible:
        return None
    return QgsCoordinateTransform(source, cible, projet)


def versScrCouche(couche, geometrie):
    """Copie de la géométrie dans le SCR de la couche, ou None si impossible.

    La cote n'est pas touchée : la transformation est plane, et l'altitude
    portée par le tracé reste celle du MNT et de la croix.
    """
    transformation = transformationVersCouche(couche)
    if transformation is None:
        return geometrie
    copie = QgsGeometry(geometrie)
    try:
        resultat = copie.transform(transformation)
    except Exception:
        _journal.exception(
            "Conversion vers le SCR de la couche %s impossible", couche.name()
        )
        return None
    if resultat != Qgis.GeometryOperationResult.Success:
        _journal.warning(
            "Conversion vers le SCR de la couche %s refusée", couche.name()
        )
        return None
    return copie


def sommetsVersScrCouche(couche, sommets):
    """Sommets d'un tracé dans le SCR de la couche, ou None si impossible."""
    transformation = transformationVersCouche(couche)
    if transformation is None:
        return list(sommets)
    convertis = []
    try:
        for sommet in sommets:
            point = transformation.transform(QgsPointXY(sommet.x(), sommet.y()))
            if sommet.is3D():
                convertis.append(QgsPoint(point.x(), point.y(), sommet.z()))
            else:
                convertis.append(QgsPoint(point.x(), point.y()))
    except Exception:
        _journal.exception(
            "Conversion vers le SCR de la couche %s impossible", couche.name()
        )
        return None
    return convertis


MOTIF_CONVERSION_SCR = (
    "Les sommets tracés n'ont pas pu être convertis dans le système de "
    "coordonnées de la couche : rien n'a été écrit."
)


def ajouterEntite(couche, geometrie, ouvrirFormulaire=False):
    """Ajoute une entité par le tampon d'édition de la couche.

    `QgsVectorLayerUtils.createFeature()` honore les valeurs par défaut et les
    contraintes des champs, ce que l'ancien `addPolygon()` ne faisait pas : il
    écrivait une entité sans aucun champ.

    Avec `ouvrirFormulaire`, le formulaire d'attributs de QGIS s'ouvre après
    l'ajout, et son refus annule l'ajout par la pile d'annulation. Le code
    d'origine écrivait l'entité par le fournisseur puis la supprimait par le
    fournisseur en cas de refus : deux écritures directes, et une entité qui
    avait réellement existé dans le fichier.

    Retourne l'entité ajoutée, ou None.
    """
    geometrie = versScrCouche(couche, geometrie)
    if geometrie is None:
        avertir_utilisateur(MOTIF_CONVERSION_SCR)
        return None

    geometrie, motif = conformerGeometrie(couche, geometrie)
    if geometrie is None:
        avertir_utilisateur(motif)
        return None

    if not ouvrirEdition(couche):
        return None

    commandeOuverte = False
    try:
        entite = QgsVectorLayerUtils.createFeature(couche, geometrie)
        couche.beginEditCommand("StereoPhoto : ajout d'une entité")
        commandeOuverte = True
        if not couche.addFeature(entite):
            couche.destroyEditCommand()
            commandeOuverte = False
            avertir_utilisateur(
                "L'entité n'a pas pu être ajoutée à la couche « %s »." % couche.name()
            )
            _journal.warning("addFeature() refusé sur la couche %s", couche.name())
            return None
        couche.endEditCommand()
        commandeOuverte = False
    except Exception:
        if commandeOuverte:
            couche.destroyEditCommand()
        _journal.exception(
            "Échec de l'ajout d'une entité à la couche %s", couche.name()
        )
        avertir_utilisateur(
            "L'ajout d'une entité a échoué. Voir le journal de l'extension."
        )
        return None

    if ouvrirFormulaire and not iface.openFeatureForm(couche, entite):
        # Formulaire refusé : la commande d'édition entière est défaite, donc
        # l'entité disparaît du tampon sans jamais avoir atteint le fichier.
        annulerDernier(couche)
        _journal.info("Ajout annulé : formulaire d'attributs refusé")
        return None

    couche.triggerRepaint()
    return entite


# Aire sous laquelle une superposition est tenue pour un simple contact de
# limite, et un reste de rognage pour vide. En unités de la couche, soit des
# mètres carrés dans les systèmes projetés des données de la DIF : un
# centimètre carré, bien en deçà de ce qu'un tracé à la main peut viser.
ROGNAGE_AIRE_MIN = 1e-4


def planifierRognage(couche, nouvelle):
    """Calcule, sans écrire, le rognage des voisines par une nouvelle géométrie.

    Demande QST-2026-004, décision D-36 : à l'ajout d'un polygone, la nouvelle
    géométrie a priorité et la partie superposée est retirée des entités
    existantes de la couche. Seules les entités dont la superposition a une
    aire sont touchées : un simple contact de limite ne modifie rien, ce qui
    garde l'objet du scénario M-70.

    Rend `(operations, ignorees)` :

    - `operations` : liste de tuples, dans l'ordre d'écriture,
      `("modifier", fid, géométrie)`, `("supprimer", fid, None)` ou
      `("ajouter", attributs, géométrie)`. Une voisine entièrement recouverte
      est supprimée ; une voisine scindée en plusieurs morceaux devient
      multipartie si la couche l'accepte, sinon le premier morceau garde
      l'entité et chacun des autres devient une entité qui porte une copie de
      ses attributs, sans sa clé ;
    - `ignorees` : identifiants des voisines qui n'ont pas pu être rognées,
      laissées intactes.
    """
    operations = []
    ignorees = []
    coucheMultiple = QgsWkbTypes.isMultiType(couche.wkbType())
    cles = set(couche.primaryKeyAttributes())

    requete = QgsFeatureRequest(nouvelle.boundingBox())
    for voisine in couche.getFeatures(requete):
        geometrie = voisine.geometry()
        if geometrie is None or geometrie.isNull() or geometrie.isEmpty():
            continue

        if not geometrie.isGeosValid():
            geometrie = geometrie.makeValid()

        commune = geometrie.intersection(nouvelle)
        if commune is None or commune.isNull() or commune.area() <= ROGNAGE_AIRE_MIN:
            continue

        reste = geometrie.difference(nouvelle)
        if reste is None or reste.isNull():
            ignorees.append(voisine.id())
            _journal.warning("Rognage impossible de l'entité %s", voisine.id())
            continue

        if reste.isEmpty() or reste.area() <= ROGNAGE_AIRE_MIN:
            operations.append(("supprimer", voisine.id(), None))
            continue

        # Une différence de polygones est surfacique, mais une géométrie
        # rendue valide peut avoir laissé une collection : seules les parties
        # surfaciques sont gardées.
        if QgsWkbTypes.flatType(reste.wkbType()) == QgsWkbTypes.GeometryCollection:
            reste = reste.convertToType(QgsWkbTypes.PolygonGeometry, True)
            if reste is None or reste.isNull():
                ignorees.append(voisine.id())
                continue

        if coucheMultiple or not reste.isMultipart():
            morceaux = [reste]
        else:
            morceaux = [
                m for m in reste.asGeometryCollection() if m.area() > ROGNAGE_AIRE_MIN
            ]

        conformes = []
        for morceau in morceaux:
            morceau, motif = conformerGeometrie(couche, morceau)
            if morceau is None:
                _journal.warning(
                    "Morceau refusé pour l'entité %s : %s", voisine.id(), motif
                )
                break
            conformes.append(morceau)
        if len(conformes) != len(morceaux) or not conformes:
            ignorees.append(voisine.id())
            continue

        operations.append(("modifier", voisine.id(), conformes[0]))
        if len(conformes) > 1:
            attributs = {
                i: valeur
                for i, valeur in enumerate(voisine.attributes())
                if i not in cles
            }
            for morceau in conformes[1:]:
                operations.append(("ajouter", attributs, morceau))

    return operations, ignorees


def calculerRognage(couche, geometrie):
    """`planifierRognage()`, ou None si le calcul lève.

    Le calcul précède toute écriture : son échec n'ouvre pas l'édition, et
    l'appelant ajoute alors l'entité sans rognage, pour ne pas perdre le
    tracé.
    """
    try:
        return planifierRognage(couche, geometrie)
    except Exception:
        _journal.exception("Calcul du rognage échoué sur la couche %s", couche.name())
        return None


def ajouterAvecRognage(couche, geometrie):
    """Ajoute un polygone et retire sa surface des entités qu'il recouvre.

    Demande QST-2026-004, décision D-36. L'ajout et tous les rognages tiennent
    dans une seule commande d'édition : une frappe d'annulation défait le
    geste entier, et non la moitié (D-20).

    Un tracé qui se recoupe lui-même n'est pas une surface valide : il est
    ajouté tel quel, comme avant, et les voisines restent intactes, plutôt
    que de perdre un tracé de plusieurs dizaines de sommets. Il en va de même
    si le calcul du rognage échoue. Dans les deux cas, un message le dit.

    Retourne l'entité ajoutée, ou None.
    """
    geometrie = versScrCouche(couche, geometrie)
    if geometrie is None:
        avertir_utilisateur(MOTIF_CONVERSION_SCR)
        return None

    geometrie, motif = conformerGeometrie(couche, geometrie)
    if geometrie is None:
        avertir_utilisateur(motif)
        return None

    operations = []
    ignorees = []
    traceValide = geometrie.isGeosValid()
    rognageEchoue = False
    if traceValide:
        plan = calculerRognage(couche, geometrie)
        if plan is None:
            rognageEchoue = True
        else:
            operations, ignorees = plan

    if not ouvrirEdition(couche):
        return None

    commandeOuverte = False
    try:
        entite = QgsVectorLayerUtils.createFeature(couche, geometrie)
        couche.beginEditCommand("StereoPhoto : ajout avec rognage")
        commandeOuverte = True
        reussi = couche.addFeature(entite)
        for nature, cible, morceau in operations:
            if not reussi:
                break
            if nature == "modifier":
                reussi = couche.changeGeometry(cible, morceau)
            elif nature == "supprimer":
                reussi = couche.deleteFeature(cible)
            else:
                neuve = QgsVectorLayerUtils.createFeature(couche, morceau, cible)
                reussi = couche.addFeature(neuve)
        if not reussi:
            couche.destroyEditCommand()
            commandeOuverte = False
            avertir_utilisateur(
                "L'ajout avec rognage n'a pas pu être écrit dans la couche "
                "« %s » : rien n'a été modifié." % couche.name()
            )
            _journal.warning("Écriture refusée pendant l'ajout avec rognage")
            return None
        couche.endEditCommand()
        commandeOuverte = False
    except Exception:
        if commandeOuverte:
            couche.destroyEditCommand()
        _journal.exception(
            "Échec de l'ajout avec rognage sur la couche %s", couche.name()
        )
        avertir_utilisateur(
            "L'ajout d'une entité a échoué. Voir le journal de l'extension."
        )
        return None

    couche.triggerRepaint()

    rognees = {cible for nature, cible, _m in operations if nature == "modifier"}
    supprimees = [cible for nature, cible, _m in operations if nature == "supprimer"]
    morceaux = sum(1 for nature, _c, _m in operations if nature == "ajouter")
    _journal.info(
        "Ajout avec rognage sur %s : %d rognée(s), %d supprimée(s), %d morceau(x) "
        "ajouté(s), %d ignorée(s)",
        couche.name(),
        len(rognees),
        len(supprimees),
        morceaux,
        len(ignorees),
    )
    if rognageEchoue:
        avertir_utilisateur(
            "Entité ajoutée, mais le calcul du rognage a échoué : les entités "
            "voisines n'ont pas été rognées. Voir le journal de l'extension."
        )
    elif not traceValide:
        avertir_utilisateur(
            "Entité ajoutée, mais le tracé se recoupe lui-même : les entités "
            "voisines n'ont pas été rognées."
        )
    elif ignorees:
        avertir_utilisateur(
            "Entité ajoutée ; %d entité(s) voisine(s) n'ont pas pu être "
            "rognées et restent superposées (identifiant(s) %s)."
            % (len(ignorees), ", ".join(str(i) for i in ignorees))
        )
    elif rognees or supprimees:
        bilan = "Entité ajoutée ; %d voisine(s) rognée(s)" % len(rognees)
        if supprimees:
            bilan += ", %d entièrement recouverte(s) et supprimée(s)" % len(supprimees)
        if morceaux:
            bilan += ", %d morceau(x) devenu(s) entité(s)" % morceaux
        avertir_utilisateur(bilan + ".", niveau=20)
    return entite


def fusionnerSelection(couche):
    """Fusionne les entités sélectionnées en une seule.

    Même sémantique que « Fusionner les entités sélectionnées » de QGIS, et
    même geste pour les trois types de géométrie : les géométries sont
    combinées, les attributs de la première entité sont conservés, les autres
    entités sont supprimées.

    « La première » est celle dont l'identifiant est le plus petit, et non la
    première cliquée : la fusion doit donner le même résultat quel que soit
    l'ordre des clics.

    Tout tient dans une seule commande d'édition : une frappe d'annulation
    défait la fusion entière, et non la suppression de la dernière entité
    seule. L'ancien `mergePolygon()` ne combinait que deux géométries, puis
    refermait la session d'édition.

    La session d'édition n'est ouverte qu'une fois la géométrie fusionnée
    obtenue et acceptée. Tout ce qui précède se calcule sans écrire, et un refus
    ne doit rien laisser derrière lui : ouvrir la session d'abord faisait entrer
    la couche en édition même quand la fusion était refusée.
    """
    identifiants = sorted(couche.selectedFeatureIds())
    if len(identifiants) < 2:
        avertir_utilisateur(
            "Sélectionner au moins deux entités avant de les combiner : %d "
            "entité(s) sélectionnée(s)." % len(identifiants)
        )
        return False

    commandeOuverte = False
    try:
        entites = {f.id(): f for f in couche.getFeatures(identifiants)}
        manquants = [fid for fid in identifiants if fid not in entites]
        if manquants:
            avertir_utilisateur(
                "Entité(s) introuvable(s) dans la couche : la sélection a "
                "changé depuis le dernier clic."
            )
            _journal.warning("Entités sélectionnées introuvables : %s", manquants)
            return False

        geometrie = entites[identifiants[0]].geometry()
        for fid in identifiants[1:]:
            geometrie = geometrie.combine(entites[fid].geometry())
            if geometrie is None or geometrie.isNull():
                avertir_utilisateur(
                    "La combinaison des géométries a échoué : aucune "
                    "modification n'a été faite."
                )
                _journal.warning("combine() a rendu une géométrie nulle")
                return False

        geometrie, motif = conformerGeometrie(couche, geometrie)
        if geometrie is None:
            avertir_utilisateur(motif)
            return False

        if not ouvrirEdition(couche):
            return False

        couche.beginEditCommand(
            "StereoPhoto : fusion de %d entités" % len(identifiants)
        )
        commandeOuverte = True
        if not couche.changeGeometry(identifiants[0], geometrie):
            couche.destroyEditCommand()
            commandeOuverte = False
            avertir_utilisateur("La géométrie fusionnée n'a pas pu être écrite.")
            _journal.warning("changeGeometry() refusé sur %s", couche.name())
            return False
        if not couche.deleteFeatures(identifiants[1:]):
            couche.destroyEditCommand()
            commandeOuverte = False
            avertir_utilisateur(
                "Les entités absorbées n'ont pas pu être supprimées : la "
                "fusion est abandonnée."
            )
            _journal.warning("deleteFeatures() refusé sur %s", couche.name())
            return False
        couche.endEditCommand()
        commandeOuverte = False
    except Exception:
        if commandeOuverte:
            couche.destroyEditCommand()
        _journal.exception("Échec de la fusion sur la couche %s", couche.name())
        avertir_utilisateur("La fusion a échoué. Voir le journal de l'extension.")
        return False

    couche.selectByIds([identifiants[0]])
    couche.triggerRepaint()
    _journal.info(
        "Fusion de %d entités de la couche %s dans l'entité %s",
        len(identifiants),
        couche.name(),
        identifiants[0],
    )
    avertir_utilisateur(
        "%d entités combinées en une seule." % len(identifiants), niveau=20
    )
    return True


def decouper(couche, sommets):
    """Découpe les entités traversées par la ligne de coupe.

    `sommets` est une liste de `QgsPoint`, portant l'altitude du curseur quand
    la couche a un Z. Ils sont réunis en `QgsLineString` et passés à la
    variante de `splitFeatures()` qui accepte une courbe : celle qui prend une
    liste de `QgsPointXY`, seule employée par l'ancien `cutPolygon()`, est
    dépréciée depuis QGIS 3.12 et sera retirée en QGIS 4, et elle perd
    l'altitude de la ligne de coupe. Mesuré sur QGIS 3.44 : la variante qui
    accepte une liste de `QgsPoint` n'est pas atteignable depuis Python, PyQt
    résolvant toute liste vers la variante `QgsPointXY`.

    La coupe ne s'applique qu'aux entités sélectionnées (D-30, #66).
    `splitFeatures()` limite d'elle-même la coupe à la sélection quand il y en
    a une ; le code d'origine vidait la sélection juste avant l'appel, ce qui
    faisait couper toutes les entités traversées, voisins compris. Sans
    sélection, StereoPhoto refuse le découpage, là où l'outil de QGIS coupe
    tout ce que la ligne traverse : en peuplements contigus, la ligne déborde
    souvent sur un polygone voisin.

    Les deux refus, sans sélection et sans entité sélectionnée traversée, sont
    rendus avant l'ouverture de l'édition : la couche n'entre pas en édition et
    la pile d'annulation n'est pas touchée. La sélection est conservée après
    la coupe, pour que la surbrillance des vues photo reste juste.

    Une coupe qui échoue après l'ouverture de l'édition (ligne qui touche la
    limite de l'entité ou s'arrête à l'intérieur, que la vérification préalable
    laisse passer) referme l'édition que la coupe a ouverte : sa commande est
    défaite, le tampon est vide, et la couche revient à l'état où
    l'utilisateur l'avait laissée. Une édition déjà ouverte par lui reste
    ouverte, avec ses modifications.
    """
    if len(sommets) < 2:
        avertir_utilisateur("Une ligne de coupe demande au moins deux sommets.")
        return False

    if couche.selectedFeatureCount() == 0:
        avertir_utilisateur(
            "Aucune entité sélectionnée : sélectionner l'entité à découper "
            "avant de tracer la ligne de coupe."
        )
        return False

    sommets = sommetsVersScrCouche(couche, sommets)
    if sommets is None:
        avertir_utilisateur(MOTIF_CONVERSION_SCR)
        return False

    ligne = QgsGeometry(QgsLineString(sommets))
    if not any(
        entite.geometry().intersects(ligne) for entite in couche.getSelectedFeatures()
    ):
        avertir_utilisateur(
            "La ligne de coupe ne traverse aucune entité sélectionnée : rien "
            "n'a été découpé."
        )
        return False

    editionOuverteIci = not couche.isEditable()
    if not ouvrirEdition(couche):
        return False

    def refermerEditionOuverteIci():
        if editionOuverteIci and couche.isEditable():
            couche.rollBack()

    commandeOuverte = False
    try:
        couche.beginEditCommand("StereoPhoto : découpage")
        commandeOuverte = True
        utils = QgsVectorLayerEditUtils(couche)
        resultat = utils.splitFeatures(QgsLineString(sommets), False, False)
        # La variante courbe rend un couple (résultat, points de topologie).
        if isinstance(resultat, tuple):
            resultat = resultat[0]

        if resultat != Qgis.GeometryOperationResult.Success:
            couche.destroyEditCommand()
            commandeOuverte = False
            # Le code d'origine ne laissait aucune trace de cet échec : ni
            # enregistrement, ni retour en arrière, ni message.
            if resultat == Qgis.GeometryOperationResult.NothingHappened:
                avertir_utilisateur(
                    "Le découpage n'a rien coupé : la ligne doit traverser "
                    "l'entité sélectionnée de part en part."
                )
            else:
                avertir_utilisateur(
                    "Le découpage a échoué (code %s). Voir le journal de "
                    "l'extension." % resultat
                )
            _journal.warning("splitFeatures() a rendu %s", resultat)
            refermerEditionOuverteIci()
            return False

        couche.endEditCommand()
        commandeOuverte = False
    except Exception:
        if commandeOuverte:
            couche.destroyEditCommand()
        _journal.exception("Échec du découpage sur la couche %s", couche.name())
        avertir_utilisateur("Le découpage a échoué. Voir le journal de l'extension.")
        refermerEditionOuverteIci()
        return False

    couche.triggerRepaint()
    _journal.info("Découpage appliqué sur la couche %s", couche.name())
    return True


def modificationsEnAttente(couche):
    """Dit si la couche porte des modifications non enregistrées, et combien."""
    try:
        if couche is None or not couche.isEditable() or not couche.isModified():
            return False, 0

        tampon = couche.editBuffer()
        if tampon is None:
            return True, 0

        nombre = (
            len(tampon.addedFeatures())
            + len(tampon.changedGeometries())
            + len(tampon.deletedFeatureIds())
            + len(tampon.changedAttributeValues())
        )
        return True, nombre
    except RuntimeError:
        # Couche déjà détruite par QGIS : cas du changement de projet, où cette
        # fonction est interrogée pendant la démolition.
        _journal.debug("Couche détruite : modifications en attente indéterminables")
        return False, 0


def enregistrer(couche):
    """Enregistre les modifications en attente. Seul `commitChanges()` du dépôt.

    La session d'édition est réouverte aussitôt : l'enregistrement est un point
    de sauvegarde, pas la fin du travail. Le photo-interprète continue de
    tracer sur la même couche sans avoir à rouvrir quoi que ce soit.
    """
    enAttente, nombre = modificationsEnAttente(couche)
    if not enAttente:
        avertir_utilisateur("Aucune modification à enregistrer.", niveau=logging.INFO)
        return False

    if not couche.commitChanges():
        erreurs = couche.commitErrors()
        _journal.error(
            "Échec de l'enregistrement de la couche %s : %s",
            couche.name(),
            " | ".join(erreurs),
        )
        avertir_utilisateur(
            "L'enregistrement de la couche « %s » a échoué : %s"
            % (couche.name(), erreurs[0] if erreurs else "cause inconnue")
        )
        return False

    _journal.info(
        "%d modification(s) enregistrée(s) sur la couche %s", nombre, couche.name()
    )
    avertir_utilisateur(
        "%d modification(s) enregistrée(s) sur « %s »." % (nombre, couche.name()),
        niveau=logging.INFO,
    )
    couche.startEditing()
    couche.triggerRepaint()
    return True


def annulerDernier(couche):
    """Défait le dernier geste d'édition, par la pile d'annulation de la couche.

    L'intercepteur clavier de la navigation avale tout `KeyPress` et tout
    `ShortcutOverride` : aucun raccourci natif de QGIS ne répond pendant la
    navigation synchronisée, y compris celui de l'annulation. Elle passe donc
    par cette fonction, appelée par le bouton de la barre d'outils et par
    `keyboardHandler()`, qui résout la touche par la table des raccourcis.
    """
    if couche is None or not couche.isEditable():
        return False

    pile = couche.undoStack()
    if not pile.canUndo():
        avertir_utilisateur("Aucun geste d'édition à annuler.", niveau=logging.INFO)
        return False

    libelle = pile.undoText()
    pile.undo()
    couche.triggerRepaint()
    _journal.info("Geste d'édition annulé : %s", libelle)
    return True


def entitesDansRectangle(couche, rectangle):
    """Entités de la couche dans un rectangle, tampon d'édition compris.

    `getFeatures()` traverse le tampon : une entité tout juste tracée et non
    encore enregistrée est donc sélectionnable, ce qui est la condition pour
    pouvoir la fusionner.
    """
    try:
        return list(couche.getFeatures(rectangle))
    except Exception:
        _journal.exception(
            "Lecture des entités impossible sur la couche %s", couche.name()
        )
        return []
