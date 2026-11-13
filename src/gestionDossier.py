import os
import math
from osgeo import ogr, osr
from qgis.core import QgsApplication
from .config import (
    DONNEES_SCR_EPSG,
    PAR_CAMERA_ORIENTATION_TOLERANCE_DEG,
    PAR_PAIR_PROXIMITY_BUFFER_M,
    PAR_DIRECTION_BUFFER_M,
    PAR_MIN_OVERLAP_RATIO,
)
from .parFile import parse_par_file, PAR_REQUIRED_KEYWORDS
from .lectureRaster import ouvrir_raster
from .journal import obtenir_journal

_journal = obtenir_journal(__name__)


def getParDict(dossierImages):

    listpath = os.listdir(dossierImages)
    parDict = {}

    for i in listpath:
        # On traite seulement les fichiers PAR du dossier
        if not i.endswith(".par"):
            continue
        QgsApplication.processEvents()

        pathPAR = os.path.join(dossierImages, i)

        pathImg = os.path.join(dossierImages, i[:-4] + ".tif")
        # L'image associée n'existe pas, on rejète le PAR
        if not os.path.exists(pathImg):
            continue
        else:
            # ouvrir_raster() ramène à None les deux façons dont GDAL signale une
            # image illisible : retour None, ou RuntimeError selon l'état de
            # gdal.UseExceptions(), que QGIS active. On rejète alors le PAR comme
            # lorsque l'image est absente, plutôt que de laisser l'échec d'une
            # seule image interrompre la lecture de tout le dossier.
            imgDS = ouvrir_raster(pathImg)
            if imgDS is None:
                continue
            sizeImg = (imgDS.RasterXSize, imgDS.RasterYSize)
            imgDS = None
        # info = gdal.Info(pathImg, format='json')

        # with Image.open(pathImg) as img:
        #    sizeImg = img.size
        # sizeImg = (info['size'][0], info['size'][1])
        values = parse_par_file(pathPAR)

        # Vérification des paramètres obligatoires, le fichier PAR sera ignoré si un paramètre est absent
        if not all(key in values for key in PAR_REQUIRED_KEYWORDS):
            continue

        affine = [float(val) for val in values["$PARAFFINE00"][-6:]]
        AffineA, AffineB, AffineC, AffineD, AffineE, AffineF = affine

        Focal = float(values["$FOC00"][-1])

        X0, Y0, Z0 = [float(val) for val in values["$XYZ00"][-3:]]
        omega, phi, kappa = [float(val) for val in values["$OPK00"][-3:]]

        if "$PIXELSIZE" in values:
            pixelSize = float(values["$PIXELSIZE"][-1]) * 1e-3
        else:
            pixelSize = AffineA

        if "$FSCALE00" in values:
            fscale = float(values["$FSCALE00"][-1]) * 1e-3
        else:
            fscale = Z0 / Focal

        threshold_deg = PAR_CAMERA_ORIENTATION_TOLERANCE_DEG
        if (abs(kappa - 90) < threshold_deg) or (abs(kappa + 90) < threshold_deg):
            longSensor = abs(sizeImg[1] * pixelSize)
            hautSensor = abs(sizeImg[0] * pixelSize)
        else:
            longSensor = abs(sizeImg[0] * pixelSize)
            hautSensor = abs(sizeImg[1] * pixelSize)

        longGroundFscale = longSensor * fscale
        hautGroundFscale = hautSensor * fscale

        bbox = (
            X0,
            Y0,
            X0 - longGroundFscale / 2,
            Y0 - hautGroundFscale / 2,
            X0 + longGroundFscale / 2,
            Y0 + hautGroundFscale / 2,
        )  # xmin, ymin, xmax, ymax
        # save_bbox_to_gpkg(bbox,dossierImages+'/'+i[:-4]+'.gpkg')
        parDict[i[:-4]] = bbox
    return parDict


def numeroPhoto(identifiant):
    """Retourne le numéro de l'identifiant <ligne>_<numero>, ou None s'il n'en a pas.

    C'est le seul endroit du plugin qui dépend de la convention de nommage des
    fichiers PAR de la DIF. Un identifiant qui n'y répond pas ne doit pas
    interrompre la recherche : il est écarté du calcul des voisins.
    """

    champs = identifiant.split("_")
    if len(champs) < 2 or not champs[1].isdigit():
        _journal.debug(
            "Identifiant hors convention <ligne>_<numero>, voisins non calculés : %s",
            identifiant,
        )
        return None
    return int(champs[1])


def findPairWithCoord(parDict, centerCoord):
    distDict = {}
    # math.inf plutôt qu'une sentinelle numérique : 9999999 agissait en seuil de
    # recherche, et laissait minID vide dès que la vue s'éloignait de plus de
    # 10 000 km des photos. L'appelant écarte déjà le cas trop éloigné.
    minDist = math.inf
    minID = ""
    for key, val in parDict.items():
        dist = math.sqrt(
            (centerCoord[0] - val[0]) ** 2 + (centerCoord[1] - val[1]) ** 2
        )
        distDict[key] = dist
        if dist < minDist:
            minID = key
            minDist = dist

    # Aucune photo retenue : dictionnaire vide, ou distances toutes indéfinies
    # (toute comparaison avec NaN étant fausse). L'appelant traite la distance
    # infinie comme un échec de recherche.
    if not minID:
        return ("", math.inf)

    buffer = PAR_PAIR_PROXIMITY_BUFFER_M
    nbPic = numeroPhoto(minID)
    # Photo la plus proche hors convention : elle reste le meilleur candidat,
    # mais ses voisins ne peuvent pas être départagés par numéro.
    if nbPic is None:
        return (minID, minDist)
    leftDist = 9999999
    leftName = ""
    rightDist = 9999998

    for key in distDict.keys():
        if key != minID and abs(parDict[minID][1] - parDict[key][1]) < buffer:
            idNb = numeroPhoto(key)
            if idNb is None:
                continue
            if idNb + 1 == nbPic or idNb - 1 == nbPic:
                if parDict[key][0] < parDict[minID][0]:
                    leftDist = distDict[key]
                    leftName = key
                elif parDict[key][0] > parDict[minID][0]:
                    rightDist = distDict[key]

    if leftDist < rightDist:
        minID = leftName
    return (minID, minDist)


def compute_overlap(bbox1, bbox2):
    xmin1, ymin1, xmax1, ymax1 = bbox1[2], bbox1[3], bbox1[4], bbox1[5]
    xmin2, ymin2, xmax2, ymax2 = bbox2[2], bbox2[3], bbox2[4], bbox2[5]

    overlap_xmin = max(xmin1, xmin2)
    overlap_ymin = max(ymin1, ymin2)
    overlap_xmax = min(xmax1, xmax2)
    overlap_ymax = min(ymax1, ymax2)

    x_overlap = max(0, overlap_xmax - overlap_xmin)
    y_overlap = max(0, overlap_ymax - overlap_ymin)
    overlap_area = x_overlap * y_overlap

    if overlap_area == 0:
        return 0.0, None

    area1 = (xmax1 - xmin1) * (ymax1 - ymin1)
    area2 = (xmax2 - xmin2) * (ymax2 - ymin2)

    overlap_ratio = overlap_area / min(area1, area2)
    overlap_bbox = (overlap_xmin, overlap_ymin, overlap_xmax, overlap_ymax)

    return overlap_ratio, overlap_bbox


def get_neighbors_and_pairs(parID, parDict, direction_buffer=PAR_DIRECTION_BUFFER_M):

    bbox_ref = parDict[parID]
    x0 = bbox_ref[0]
    y0 = bbox_ref[1]

    best_horizontal_pair = {"leftPic": (None, 0), "rightPic": (None, 0)}

    best_left = (None, 0, float("inf"))
    best_right = (None, 0, float("inf"))

    up_candidates = []
    down_candidates = []

    for key, bbox in parDict.items():
        if key == parID:
            continue

        x1 = bbox[0]
        y1 = bbox[1]

        dx = x1 - x0
        dy = y1 - y0

        dist = math.sqrt(dx**2 + dy**2)

        overlap_ratio, overlap_bbox = compute_overlap(bbox_ref, bbox)

        if abs(dy) < direction_buffer:
            if dx < 0:
                if overlap_ratio > best_left[1]:
                    best_left = (key, overlap_ratio, dist)
                elif overlap_ratio == 0 and dist < best_left[2]:
                    best_left = (key, overlap_ratio, dist)
            elif dx > 0:
                if overlap_ratio > best_right[1]:
                    best_right = (key, overlap_ratio, dist)
                elif overlap_ratio == 0 and dist < best_right[2]:
                    best_right = (key, overlap_ratio, dist)

        if overlap_ratio > PAR_MIN_OVERLAP_RATIO:
            if dy > direction_buffer:  # up
                up_candidates.append((key, overlap_ratio, dy))
            elif dy < -direction_buffer:  # down
                down_candidates.append((key, overlap_ratio, dy))

        if overlap_ratio == 0:
            continue

        if (
            dx < 0
            and overlap_ratio > best_horizontal_pair["leftPic"][1]
            and abs(dy) < direction_buffer
        ):
            best_horizontal_pair["leftPic"] = (key, overlap_ratio)

        elif (
            dx > 0
            and overlap_ratio > best_horizontal_pair["rightPic"][1]
            and abs(dy) < direction_buffer
        ):
            best_horizontal_pair["rightPic"] = (key, overlap_ratio)

    # Sort up/down candidates by descending overlap, then closest in dy
    up_sorted = sorted(up_candidates, key=lambda x: (-x[1], abs(x[2])))[:2]
    down_sorted = sorted(down_candidates, key=lambda x: (-x[1], abs(x[2])))[:2]

    return {
        "leftPic": best_horizontal_pair["leftPic"],
        "rightPic": best_horizontal_pair["rightPic"],
        "left": best_left,
        "right": best_right,
        "up": up_sorted,
        "down": down_sorted,
    }


def identifiantsVoisins(infoNeighbors):
    """Identifiants des modèles adjacents, les quatre directions confondues.

    `left` et `right` portent un seul candidat, `up` et `down` jusqu'à deux.
    Les directions sans voisin donnent None, écarté ici.
    """
    identifiants = []

    for direction in ("left", "right"):
        candidat = infoNeighbors.get(direction)
        if candidat and candidat[0]:
            identifiants.append(candidat[0])

    for direction in ("up", "down"):
        for candidat in infoNeighbors.get(direction) or ():
            if candidat and candidat[0]:
                identifiants.append(candidat[0])

    return identifiants


def coordSurUnModele(parDict, identifiants, coord):
    """Vrai si la coordonnée tombe dans l'emprise d'un des modèles nommés.

    L'emprise est celle calculée par getParDict() : un rectangle axé, centré
    sur la caméra et dimensionné par la focale et la hauteur de vol. Elle suit
    donc la taille réelle des photos, là où une distance en mètres serait une
    approximation fixe.
    """
    x, y = coord

    for identifiant in identifiants:
        bbox = parDict.get(identifiant)
        if bbox is None:
            continue
        if bbox[2] <= x <= bbox[4] and bbox[3] <= y <= bbox[5]:
            return True

    return False


def save_bbox_to_gpkg(bbox, gpkg_path, layer_name="bbox", crs_epsg=DONNEES_SCR_EPSG):

    if os.path.exists(gpkg_path):
        os.remove(gpkg_path)

    driver = ogr.GetDriverByName("GPKG")
    datasource = driver.CreateDataSource(gpkg_path)

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(crs_epsg)

    layer = datasource.CreateLayer(layer_name, srs, ogr.wkbPolygon)

    field = ogr.FieldDefn("id", ogr.OFTInteger)
    layer.CreateField(field)

    _, _, xmin, ymin, xmax, ymax = bbox
    ring = ogr.Geometry(ogr.wkbLinearRing)
    ring.AddPoint(xmin, ymin)
    ring.AddPoint(xmax, ymin)
    ring.AddPoint(xmax, ymax)
    ring.AddPoint(xmin, ymax)
    ring.AddPoint(xmin, ymin)

    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)

    feature_defn = layer.GetLayerDefn()
    feature = ogr.Feature(feature_defn)
    feature.SetGeometry(poly)
    feature.SetField("id", 1)
    layer.CreateFeature(feature)

    feature = None
    datasource = None
    _journal.info("Emprise enregistrée dans %s, couche « %s »", gpkg_path, layer_name)


"""    
import time
t = time.time()
a= getParDict('E:/c24104/modeles_photos/rgb/Photo20rvb2023_20cm_Rvb/Mtm8/Tiff_Par')
print(time.time()-t)

a = getParDict('E:/Probleme_photos_paysage/fonctionne_pas_MTM6')
result = get_neighbors_and_pairs("Q24226_002_NIR", a)
print(result)
leftBbox = a["q18067_172_rgb"]
rightBbox = a[result["rightPic"][0]]
overlap, bboxOverlap = compute_overlap(leftBbox, rightBbox)

gpz = 0.199998

x1Start = (bboxOverlap[0] - leftBbox[2])/gpz
x1End = (bboxOverlap[2] - leftBbox[4])/gpz
y1Start = (bboxOverlap[1] - leftBbox[3])/gpz
y1End = (bboxOverlap[3] - leftBbox[5])/gpz
x2Start = (bboxOverlap[0] - rightBbox[2])/gpz
x2End = (bboxOverlap[2] - rightBbox[4])/gpz
y2Start = (bboxOverlap[1] - rightBbox[3])/gpz
y2End = (bboxOverlap[3] - rightBbox[5])/gpz

x1Startw = (bboxOverlap[0] - leftBbox[2])/gpz
x1Endw = (bboxOverlap[2] - leftBbox[2])/gpz
y1Startw = (bboxOverlap[1] - leftBbox[3])/gpz
y1Endw = (bboxOverlap[3] - leftBbox[3])/gpz

x2Startw = (bboxOverlap[0] - rightBbox[2])/gpz
x2Endw = (bboxOverlap[2] - rightBbox[2])/gpz
y2Startw = (bboxOverlap[1] - rightBbox[3])/gpz
y2Endw = (bboxOverlap[3] - rightBbox[3])/gpz


xStartL = int((bboxOverlap[0] - leftBbox[2]) / gpz)
yStartL = int((leftBbox[5] - bboxOverlap[3]) / gpz)

xEndL   = int((bboxOverlap[2] - leftBbox[2]) / gpz)
yEndL   = int((leftBbox[5] - bboxOverlap[1]) / gpz)

xStartR = int((bboxOverlap[0] - rightBbox[2]) / gpz)
yStartR = int((rightBbox[5] - bboxOverlap[3]) / gpz)

xEndR   = int((bboxOverlap[2] - rightBbox[2]) / gpz)
yEndR   = int((rightBbox[5] - bboxOverlap[1]) / gpz)

exit()
"""
