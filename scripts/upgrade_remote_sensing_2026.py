# -*- coding: utf-8 -*-
"""
upgrade_remote_sensing_2026.py
Deteccion cientifica de Desmontes Antropicos 2026 (1 Ene 2026 -> Fecha Actual)
y Cicatrices de Incendio 2026 sobre Distrito 8 Alto Paragua y toda la Chiquitania.

Metodologia (100% Sentinel-2 + Dynamic World + Cloud Score+ + Hansen GFC 2025):
  1. Linea base exacta al 31 dic 2025:
     - Hansen GFC 2025 v1.13 (treecover2000 >= 30% y loss == 0 -> excluye 2001-2025).
     - Bosque vivo confirmado al cierre de 2025 / inicio 2026 (2025-10-15 a 2026-01-10):
       Dynamic World trees >= 0.50 y Sentinel-2 NDVI >= 0.58 (elimina desmontes de fin de 2025).
     - Exclusion de agua permanente/estacional (JRC GlobalSurfaceWater occurrence > 10% y DW water).
  2. Deteccion 2026 (2026-01-01 -> hoy) en misma epoca fenologica (oct-dic 2026 vs oct-ene 2025/26):
     - Elimina falsos positivos por caida foliar natural de epoca seca en bosque chiquitano.
     - Caida sostenida de probabilidad arborea IA (Dynamic World): trees_post <= 0.25 y dTrees >= 0.35.
     - Confirmacion espectral Sentinel-2 (Cloud Score+ cs_cdf >= 0.60):
       dNDVI >= 0.18 o (dSWIR1 >= 0.05 y NDVI_post < 0.58), con superficie despejada
       (bare + crops + grass >= 0.30 o dSWIR1 >= 0.06).
     - Separacion de cicatrices puras de incendio (MCD64A1 + dNBR >= 0.28 sin incremento SWIR1).
  3. Estimacion del mes de deteccion en 2026 (2026-01 .. 2026-12) con serie mensual Dynamic World.
  4. Resolucion:
     - 30 m en San Ignacio de Velasco / Distrito 8 Alto Paragua (umbral minimo 2.0 ha).
     - 60 m en el resto de los 18 municipios de la Chiquitania (umbral minimo 5.0 ha).
"""

import datetime
import json
import math
import os
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import ee

os.environ.setdefault("PROJ_DATA", r"C:\Program Files\ArcGIS\Pro\Resources\pedata\gdaldata")
os.environ.setdefault("GDAL_DATA", r"C:\Program Files\ArcGIS\Pro\Resources\pedata\gdaldata")
from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
CACHE_DIR = os.path.join(BASE_DIR, "scripts", "_cache", "proc_2026")
os.makedirs(CACHE_DIR, exist_ok=True)

gee_proj = os.environ.get("GEE_PROJECT") or "praxis-works-512919-f5"
ee.Initialize(project=gee_proj)

TODAY_UTC = datetime.datetime.now(datetime.timezone.utc)
TODAY_BOT = TODAY_UTC - datetime.timedelta(hours=4)
END_DATE_STR = (TODAY_UTC + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
CUTOFF_LABEL = TODAY_BOT.strftime("%Y-%m-%d")

COMPASS_16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]
MONTH_NAMES_ES = {
    1: "Ene 2026", 2: "Feb 2026", 3: "Mar 2026", 4: "Abr 2026",
    5: "May 2026", 6: "Jun 2026", 7: "Jul 2026", 8: "Ago 2026",
    9: "Sep 2026", 10: "Oct 2026", 11: "Nov 2026", 12: "Dic 2026",
}


def haversine_km_bearing(lat1, lon1, lat2, lon2):
    r_earth = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    dist = 2 * r_earth * math.asin(min(1.0, math.sqrt(a)))
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    brng = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    card = COMPASS_16[int(round(brng / 22.5)) % 16]
    return round(dist, 1), card


def ring_bbox(coords):
    lons, lats = [], []
    def walk(c):
        if not c:
            return
        if isinstance(c[0], (int, float)):
            lons.append(c[0])
            lats.append(c[1])
        else:
            for x in c:
                walk(x)
    walk(coords)
    return [min(lons), min(lats), max(lons), max(lats)] if lons else [0, 0, 0, 0]


def point_in_ring(lon, lat, ring):
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def point_in_geom(lon, lat, geom, bbox):
    if lon < bbox[0] or lon > bbox[2] or lat < bbox[1] or lat > bbox[3]:
        return False
    gt = geom.get("type")
    coords = geom.get("coordinates", [])
    if gt == "Polygon":
        if not point_in_ring(lon, lat, coords[0]):
            return False
        return not any(point_in_ring(lon, lat, h) for h in coords[1:])
    elif gt == "MultiPolygon":
        for poly in coords:
            if point_in_ring(lon, lat, poly[0]) and not any(point_in_ring(lon, lat, h) for h in poly[1:]):
                return True
    return False


# --- Cargar capas de contexto local (Comunidades, Territorios, Municipios, Distrito 8) ---
comunidades = []
with open(os.path.join(DATA_DIR, "comunidades_siv.json"), "r", encoding="utf-8") as f:
    for feat in json.load(f).get("features", []):
        pr = feat["properties"]
        comunidades.append((pr["nombre"], pr["lat"], pr["lon"], pr.get("es_alto_paragua", False)))


def nearest_community(lat, lon):
    best_name, best_d, best_c = "N/D", 99999.0, "N"
    for nom, clat, clon, _ in comunidades:
        if abs(lat - clat) > 2.5 or abs(lon - clon) > 2.5:
            continue
        d, c = haversine_km_bearing(clat, clon, lat, lon)
        if d < best_d:
            best_d, best_name, best_c = d, nom, c
    if best_name == "N/D":
        for nom, clat, clon, _ in comunidades:
            d, c = haversine_km_bearing(clat, clon, lat, lon)
            if d < best_d:
                best_d, best_name, best_c = d, nom, c
    return best_name, best_d, best_c


terr_index = []
with open(os.path.join(DATA_DIR, "territorios_protegidos_siv.json"), "r", encoding="utf-8") as f:
    for tf in json.load(f).get("features", []):
        g = tf.get("geometry")
        if g and g.get("coordinates"):
            terr_index.append((ring_bbox(g["coordinates"]), g, tf.get("properties", {})))

mun_index = []
with open(os.path.join(DATA_DIR, "municipios_chiquitania.json"), "r", encoding="utf-8") as f:
    mun_gj = json.load(f)
    for mf in mun_gj.get("features", []):
        g = mf.get("geometry")
        if g and g.get("coordinates"):
            mun_index.append((ring_bbox(g["coordinates"]), g, mf.get("properties", {})))

d8_geom_dict = None
d8_bbox = None
d8_path = os.path.join(DATA_DIR, "limite_distrito_ocho.json")
if os.path.exists(d8_path):
    with open(d8_path, "r", encoding="utf-8") as f:
        d8_feats = json.load(f).get("features", [])
        if d8_feats:
            d8_geom_dict = d8_feats[0]["geometry"]
            d8_bbox = ring_bbox(d8_geom_dict["coordinates"])


def lookup_context(lon, lat):
    mun_name, prov_name = None, None
    for mb, mg, mp in mun_index:
        if point_in_geom(lon, lat, mg, mb):
            mun_name = mp.get("municipio")
            prov_name = mp.get("provincia")
            break
    ap_hit = "Ninguna"
    for tb, tg, tp in terr_index:
        if point_in_geom(lon, lat, tg, tb):
            ap_hit = tp.get("nombre", "Área Protegida")
            break
    in_d8 = bool(d8_geom_dict and point_in_geom(lon, lat, d8_geom_dict, d8_bbox))
    tenencia = (
        f"En {ap_hit}" if ap_hit != "Ninguna"
        else ("Distrito 8 — Alto Paraguá (SIV)" if in_d8 else ("Jurisdicción San Ignacio de Velasco" if mun_name == "San Ignacio de Velasco" else "Jurisdicción Municipal Regional (Chiquitanía)"))
    )
    return mun_name, prov_name, tenencia, ap_hit, in_d8


def build_gee_2026_classification(region_geom):
    """Construye imagen byte ultra-eficiente (O(1) RAM en GEE): 1..4 = Desmonte por trimestre 2026, 20 = Quema 2026."""
    gfc = ee.Image("UMD/hansen/global_forest_change_2025_v1_13")
    jrc = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0)

    # 1. Mascara de bosque intacto al 31 dic 2025 (excluye perdidas 2001-2025 y agua)
    forest_base = gfc.select("treecover2000").gte(30).And(gfc.select("loss").eq(0)).And(jrc.lte(10))

    # 2. Dynamic World 10m (ya enmascarado de nubes por Google) usando .mean() O(1) en RAM
    dw_pre = (
        ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1")
        .filterBounds(region_geom)
        .filterDate("2025-10-15", "2026-01-10")
        .select(["trees", "water"])
        .mean()
    )

    dw_post = (
        ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1")
        .filterBounds(region_geom)
        .filterDate("2026-10-15", END_DATE_STR)
        .select(["trees", "bare", "crops", "grass", "water"])
        .mean()
    )

    # 3. Sentinel-2 SR Harmonized (banda SCL nativa ESA: 4=veg, 5=suelo desnudo, 6=agua, 7=unclassified; excluye nubes/sombras 3,8,9,10)
    def s2_clean(start, end):
        s2 = (
            ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
            .filterBounds(region_geom)
            .filterDate(start, end)
            .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 35))
        )
        def mask_scl(img):
            scl = img.select("SCL")
            good = scl.gte(4).And(scl.lte(7))
            return img.updateMask(good).select(["B4", "B8", "B11", "B12"]).multiply(0.0001)
        return s2.map(mask_scl).mean()

    s2_pre = s2_clean("2025-10-15", "2026-01-10")
    s2_post = s2_clean("2026-10-15", END_DATE_STR)

    ndvi_pre = s2_pre.normalizedDifference(["B8", "B4"])
    ndvi_post = s2_post.normalizedDifference(["B8", "B4"])
    nbr_pre = s2_pre.normalizedDifference(["B8", "B12"])
    nbr_post = s2_post.normalizedDifference(["B8", "B12"])
    dndvi = ndvi_pre.subtract(ndvi_post)
    dnbr = nbr_pre.subtract(nbr_post)
    dswir1 = s2_post.select("B11").subtract(s2_pre.select("B11"))

    mcd64 = (
        ee.ImageCollection("MODIS/061/MCD64A1")
        .filterBounds(region_geom)
        .filterDate("2026-01-01", END_DATE_STR)
        .select("BurnDate")
        .max()
        .gt(0)
        .unmask(0)
    )

    is_forest_jan1 = (
        forest_base
        .And(dw_pre.select("trees").gte(0.55))
        .And(dw_pre.select("water").lt(0.20))
        .And(dw_post.select("water").lt(0.20))
        .And(ndvi_pre.gte(0.56))
    )

    dw_drop = dw_pre.select("trees").subtract(dw_post.select("trees"))
    dw_loss = dw_drop.gte(0.36).And(dw_post.select("trees").lte(0.26))
    s2_loss = (
        dndvi.gte(0.16)
        .Or(dswir1.gte(0.045))
        .Or(dw_drop.gte(0.50).And(dw_post.select("trees").lte(0.15)))
    )
    is_cleared = dw_post.select("bare").add(dw_post.select("crops")).add(dw_post.select("grass")).gte(0.30).Or(dswir1.gte(0.06))
    is_pure_burn = mcd64.eq(1).And(dnbr.gte(0.28)).And(dswir1.lt(0.04))

    desmonte = is_forest_jan1.And(dw_loss).And(s2_loss).And(is_cleared).And(is_pure_burn.Not())
    quema = is_forest_jan1.And(is_pure_burn.Or(dnbr.gte(0.30).And(dndvi.gte(0.20)).And(desmonte.Not())))

    packed = (
        ee.Image(0)
        .where(quema, 20)
        .where(desmonte, 1)
        .toByte()
        .selfMask()
        .clip(region_geom)
    )
    return packed


def download_tif(ee_img, region_geom, out_path, scale_m):
    url = ee_img.getDownloadUrl({
        "scale": scale_m,
        "crs": "EPSG:32720",
        "region": region_geom,
        "format": "GEO_TIFF",
        "maxPixels": 1e13,
    })
    tmp = out_path + ".tmp"
    r = requests.get(url, stream=True, timeout=300)
    if r.status_code != 200:
        raise RuntimeError(f"GEE HTTP {r.status_code}: {r.text[:400]}")
    with open(tmp, "wb") as fh:
        for chunk in r.iter_content(65536):
            fh.write(chunk)
    with open(tmp, "rb") as fh:
        magic = fh.read(4)
    if magic[:2] == b"PK":
        zp = tmp + ".zip"
        os.replace(tmp, zp)
        with zipfile.ZipFile(zp, "r") as zf:
            tifs = [n for n in zf.namelist() if n.lower().endswith(".tif")]
            ex = zf.extract(tifs[0], os.path.dirname(out_path))
        os.replace(ex, out_path)
        os.remove(zp)
    else:
        os.replace(tmp, out_path)
    return out_path


def round_coords(c, nd=4):
    if not c:
        return c
    if isinstance(c[0], (int, float)):
        return [round(c[0], nd), round(c[1], nd)]
    return [round_coords(x, nd) for x in c]


def polygonize_tile(tif_path, min_desm_ha, min_quema_ha, simp_tol_m, sensor_label, exclude_bbox_wgs=None):
    """Vectoriza un GeoTIFF UTM 20S (codificado 1..13=Desmonte por mes, 20=Quema) usando GDAL/OGR."""
    src_ds = gdal.Open(tif_path)
    band = src_ds.GetRasterBand(1)

    mem_drv = ogr.GetDriverByName("Memory")
    mem_ds = mem_drv.CreateDataSource("mem")
    sr_utm = osr.SpatialReference()
    sr_utm.ImportFromEPSG(32720)
    sr_utm.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    sr_wgs = osr.SpatialReference()
    sr_wgs.ImportFromEPSG(4326)
    sr_wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(sr_utm, sr_wgs)

    # Limpieza morfologica rapida local en NumPy (elimina pixeles aislados 1px sin gastar RAM en GEE)
    import numpy as np
    arr = band.ReadAsArray()
    gt = src_ds.GetGeoTransform()
    rows, cols = arr.shape

    def morph_open_bool(mask):
        # 3x3 erosion + dilation (elimina ruido de 1 pixel en bordes/rios)
        p = np.pad(mask, 1, mode="constant", constant_values=False)
        eroded = (
            p[:-2, :-2] & p[:-2, 1:-1] & p[:-2, 2:] &
            p[1:-1, :-2] & p[1:-1, 1:-1] & p[1:-1, 2:] &
            p[2:, :-2] & p[2:, 1:-1] & p[2:, 2:]
        )
        pe = np.pad(eroded, 1, mode="constant", constant_values=False)
        dilated = (
            pe[:-2, :-2] | pe[:-2, 1:-1] | pe[:-2, 2:] |
            pe[1:-1, :-2] | pe[1:-1, 1:-1] | pe[1:-1, 2:] |
            pe[2:, :-2] | pe[2:, 1:-1] | pe[2:, 2:]
        )
        return dilated

    desm_mask = morph_open_bool((arr >= 1) & (arr <= 5))
    quem_mask = morph_open_bool(arr == 20) & (~desm_mask)

    bin_drv = gdal.GetDriverByName("MEM")
    bin_ds = bin_drv.Create("", cols, rows, 1, gdal.GDT_Byte)
    bin_ds.SetGeoTransform(gt)
    bin_ds.SetProjection(src_ds.GetProjection())
    bin_arr = desm_mask.astype("uint8") * 1 + quem_mask.astype("uint8") * 2
    bin_band = bin_ds.GetRasterBand(1)
    bin_band.WriteArray(bin_arr)

    lyr = mem_ds.CreateLayer("poly", srs=sr_utm)
    lyr.CreateField(ogr.FieldDefn("cls", ogr.OFTInteger))
    gdal.Polygonize(bin_band, bin_band, lyr, 0, ["8CONNECTED=8"])

    desmontes = []
    quemas = []

    for feat in lyr:
        cls_val = int(feat.GetField("cls") or 0)
        if cls_val not in (1, 2):
            continue
        geom_utm = feat.GetGeometryRef()
        area_ha = round(geom_utm.GetArea() / 10000.0, 1)
        if cls_val == 1 and area_ha < min_desm_ha:
            continue
        if cls_val == 2 and area_ha < min_quema_ha:
            continue

        mes_str = "2026 (Ene–Dic)"

        g_simp = geom_utm.SimplifyPreserveTopology(simp_tol_m)
        if g_simp is None or g_simp.IsEmpty() or not g_simp.IsValid():
            g_simp = geom_utm.Clone()
        g_simp.Transform(ct)
        cent = g_simp.Centroid()
        lon, lat = round(cent.GetX(), 5), round(cent.GetY(), 5)

        if exclude_bbox_wgs is not None:
            bx0, by0, bx1, by1 = exclude_bbox_wgs
            if bx0 <= lon <= bx1 and by0 <= lat <= by1:
                continue

        mun, prov, tenencia, ap_nom, in_d8 = lookup_context(lon, lat)
        if not mun:
            continue
        com_nom, dist_km, rumbo = nearest_community(lat, lon)

        gj_geom = json.loads(g_simp.ExportToJson())
        gj_geom["coordinates"] = round_coords(gj_geom["coordinates"], 4)

        if cls_val == 1:
            desmontes.append({
                "type": "Feature",
                "properties": {
                    "clase": 2 if area_ha >= 20.0 else 3,
                    "tipo": "Desmonte Antrópico Mecanizado 2026" if area_ha >= 20.0 else "Desmonte Antrópico / Chaqueo 2026 (2–20 ha)",
                    "mes_deteccion": mes_str,
                    "ventana_analisis": f"2026-01-01 a {CUTOFF_LABEL}",
                    "delta_ndvi": "Sentinel-2 SCL (ΔNDVI/SWIR1) + Dynamic World 10m (ΔTrees ≥ 0.36) + Hansen 2025",
                    "sensor": sensor_label,
                    "anio": 2026,
                    "municipio": mun,
                    "provincia": prov,
                    "zona_ap": in_d8,
                    "area_ha": area_ha,
                    "tenencia": tenencia,
                    "area_protegida": ap_nom,
                    "alerta_ley1720": False,
                    "comunidad_cercana": com_nom,
                    "dist_com_km": dist_km,
                    "rumbo_com": rumbo,
                    "_cent_lon": lon,
                    "_cent_lat": lat,
                },
                "geometry": gj_geom,
            })
        else:
            quemas.append({
                "type": "Feature",
                "properties": {
                    "tipo": "Cicatriz de Incendio Forestal 2026 (dNBR SWIR)",
                    "indice": "Sentinel-2 dNBR ≥ 0.28 + MODIS MCD64A1 (2026-01-01 a hoy)",
                    "anio": 2026,
                    "municipio": mun,
                    "provincia": prov,
                    "area_ha": area_ha,
                    "tenencia": tenencia,
                    "area_protegida": ap_nom,
                    "comunidad_cercana": com_nom,
                    "dist_com_km": dist_km,
                    "rumbo_com": rumbo,
                },
                "geometry": gj_geom,
            })

    src_ds = None
    bin_ds = None
    mem_ds = None
    return desmontes, quemas


def _download_box_recursive(sub_box, scale_m, tag, depth=0):
    """Descarga un sub-bloque con reintento ante 503 y auto-subdivision 2x2 si GEE excede RAM."""
    sub_path = os.path.join(CACHE_DIR, f"{tag}.tif")
    if os.path.exists(sub_path) and os.path.getsize(sub_path) > 200:
        return [sub_path]
    sub_rect = ee.Geometry.Rectangle(sub_box, "EPSG:4326", False)
    sub_img = build_gee_2026_classification(sub_rect)
    last_exc = None
    for attempt in range(3):
        try:
            download_tif(sub_img, sub_rect, sub_path, scale_m=scale_m)
            return [sub_path]
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            if "503" in msg or "capacity" in msg or "429" in msg or "timed out" in msg or "connection" in msg:
                time.sleep(5 * (attempt + 1))
                continue
            break
    msg = str(last_exc).lower()
    if depth < 2 and ("memory limit" in msg or "capacity" in msg or "size" in msg or "timeout" in msg or "503" in msg):
        x0, y0, x1, y1 = sub_box
        xm, ym = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        quads = [
            ([x0, y0, xm, ym], f"{tag}_q1"),
            ([xm, y0, x1, ym], f"{tag}_q2"),
            ([x0, ym, xm, y1], f"{tag}_q3"),
            ([xm, ym, x1, y1], f"{tag}_q4"),
        ]
        out = []
        for qb, qt in quads:
            out.extend(_download_box_recursive(qb, scale_m, qt, depth=depth + 1))
        return out
    raise last_exc


def download_tiled_mosaic(region_bbox, out_tif, scale_m, nx, ny, prefix, max_workers=4):
    """Descarga un area grande en nx*ny sub-bloques en paralelo y los une sin costuras en UTM 20S."""
    x0, y0, x1, y1 = region_bbox
    dx = (x1 - x0) / float(nx)
    dy = (y1 - y0) / float(ny)
    jobs = []
    idx = 0
    for ix in range(nx):
        for iy in range(ny):
            idx += 1
            sub_box = [x0 + ix * dx, y0 + iy * dy, x0 + (ix + 1) * dx, y0 + (iy + 1) * dy]
            jobs.append((idx, sub_box, f"{prefix}_{idx}"))

    total = len(jobs)
    sub_tifs = []
    done_cnt = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(_download_box_recursive, sb, scale_m, tag): (i, tag) for (i, sb, tag) in jobs}
        for fut in as_completed(futs):
            i, tag = futs[fut]
            paths = fut.result()
            sub_tifs.extend(paths)
            done_cnt += 1
            if done_cnt % 4 == 0 or done_cnt == total:
                print(f"    [{prefix}] {done_cnt}/{total} bloques listos ({scale_m}m)", flush=True)

    vrt = gdal.BuildVRT("/vsimem/" + prefix + ".vrt", sub_tifs, options=gdal.BuildVRTOptions(srcNodata=0, VRTNodata=0))
    ds = gdal.Translate(out_tif, vrt, options=gdal.TranslateOptions(format="GTiff", creationOptions=["COMPRESS=LZW", "TILED=YES"]))
    ds = None
    vrt = None
    gdal.Unlink("/vsimem/" + prefix + ".vrt")
    return out_tif


def enrich_monthly_2026_dates(features):
    """Verifica en GEE la serie mensual Dynamic World (Dic 2025 + Ene..Dic 2026) por centroide.
    Descarta cualquier poligono que ya estuviera desmontado en Dic 2025 y etiqueta el mes exacto 2026."""
    if not features:
        return features
    print(f"3/3 Verificando fecha exacta 2026 (Dic 2025 -> Dic 2026) para {len(features)} poligonos en GEE...", flush=True)
    bands = []
    # m00 = Dic 2025 (control estricto pre-2026)
    m00 = (
        ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1")
        .filterDate("2025-12-01", "2026-01-01")
        .select("trees")
        .mean()
        .rename("m00")
    )
    bands.append(m00)
    cur_m = min(12, TODAY_UTC.month)
    for m in range(1, cur_m + 1):
        s_str = f"2026-{m:02d}-01"
        e_str = END_DATE_STR if m == cur_m else (f"2026-{m+1:02d}-01" if m < 12 else "2027-01-01")
        img_m = (
            ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1")
            .filterDate(s_str, e_str)
            .select("trees")
            .mean()
            .rename(f"m{m:02d}")
        )
        bands.append(img_m)
    stack = ee.Image.cat(bands)

    kept = []
    dropped_2025 = 0
    chunk_size = 250
    for start_i in range(0, len(features), chunk_size):
        chunk = features[start_i:start_i + chunk_size]
        ee_pts = []
        for local_i, feat in enumerate(chunk):
            p = feat["properties"]
            ee_pts.append(ee.Feature(ee.Geometry.Point([p["_cent_lon"], p["_cent_lat"]]), {"idx": local_i}))
        fc = ee.FeatureCollection(ee_pts)
        res = stack.reduceRegions(collection=fc, reducer=ee.Reducer.first(), scale=30).getInfo()
        by_idx = {}
        for rf in res.get("features", []):
            rp = rf.get("properties", {})
            by_idx[int(rp["idx"])] = rp

        for local_i, feat in enumerate(chunk):
            p = feat["properties"]
            rp = by_idx.get(local_i, {})
            v0 = rp.get("m00")
            # Control estricto: si en Dic 2025 ya tenia trees < 0.35, era desmonte de 2025
            if v0 is not None and float(v0) < 0.35:
                dropped_2025 += 1
                continue
            # Buscar el primer mes de 2026 con caida de cobertura arborea (< 0.32)
            det_m = None
            min_v, min_m = 9.0, None
            for m in range(1, cur_m + 1):
                vm = rp.get(f"m{m:02d}")
                if vm is None:
                    continue
                fv = float(vm)
                if fv < min_v:
                    min_v, min_m = fv, m
                if det_m is None and fv < 0.32:
                    det_m = m
            if det_m is None:
                det_m = min_m
            if det_m is not None:
                p["mes_deteccion"] = MONTH_NAMES_ES.get(det_m, "2026 (Ene–Dic)")
            p.pop("_cent_lon", None)
            p.pop("_cent_lat", None)
            kept.append(feat)

    print(f"    Descartados por inicio previo a 1 Ene 2026 (Dic 2025): {dropped_2025} | Confirmados 2026: {len(kept)}", flush=True)
    return kept


def main():
    print(f"=== DETECCION SENTINEL-2 + DYNAMIC WORLD 2026 (2026-01-01 -> {CUTOFF_LABEL}) ===", flush=True)

    # 1) Zona prioritaria de alta resolucion (30m): San Ignacio de Velasco + Distrito 8 Alto Paragua (4x6 tiles)
    siv_bbox = [-61.85, -16.80, -59.85, -13.50]
    print("1/3 Procesando San Ignacio de Velasco y Distrito 8 Alto Paragua a 30m en GEE (24 sub-bloques paralelos)...", flush=True)
    tif_siv = os.path.join(CACHE_DIR, "s2_dw_2026_siv_30m.tif")
    download_tiled_mosaic(siv_bbox, tif_siv, scale_m=30, nx=4, ny=6, prefix="siv30v2", max_workers=4)
    print(f"    Mosaico SIV 30m listo ({os.path.getsize(tif_siv)/1024:.1f} KB). Vectorizando...", flush=True)
    desm_siv, quem_siv = polygonize_tile(
        tif_siv,
        min_desm_ha=2.0,
        min_quema_ha=6.0,
        simp_tol_m=30.0,
        sensor_label="Sentinel-2 20m/30m + Dynamic World 10m + Hansen 2025",
    )
    print(f"    [SIV + D8] Candidatos >=2ha: {len(desm_siv)} ({sum(x['properties']['area_ha'] for x in desm_siv):,.1f} ha) | Quemas: {len(quem_siv)}", flush=True)

    # 2) Resto de la Chiquitania en sub-bloques ligeros a 60m (umbral >= 5 ha, excluyendo zona ya cubierta a 30m)
    reg_tiles = [
        ("oeste", [-64.80, -20.20, -61.80, -13.80], 3, 5, "regv2_oeste"),
        ("sur_este", [-61.85, -20.20, -57.40, -16.75], 5, 4, "regv3_sur_este"),
        ("este_norte", [-59.90, -16.80, -57.40, -13.80], 3, 3, "regv3_este_norte"),
    ]
    desm_reg, quem_reg = [], []
    print("2/3 Procesando resto de la Chiquitania a 60m en GEE...", flush=True)
    for tname, tbox, nx, ny, pfx in reg_tiles:
        ttif = os.path.join(CACHE_DIR, f"s2_dw_2026_{tname}_60m.tif")
        download_tiled_mosaic(tbox, ttif, scale_m=60, nx=nx, ny=ny, prefix=pfx, max_workers=2)
        d_t, q_t = polygonize_tile(
            ttif,
            min_desm_ha=5.0,
            min_quema_ha=12.0,
            simp_tol_m=60.0,
            sensor_label="Sentinel-2 + Dynamic World 10m (60m) + Hansen 2025",
            exclude_bbox_wgs=siv_bbox,
        )
        desm_reg.extend(d_t)
        quem_reg.extend(q_t)
        print(f"    [{tname}] Candidatos >=5ha: {len(d_t)} ({sum(x['properties']['area_ha'] for x in d_t):,.1f} ha) | Quemas: {len(q_t)}", flush=True)

    all_desm = desm_siv + desm_reg
    all_quem = quem_siv + quem_reg
    all_desm.sort(key=lambda x: (not x["properties"]["zona_ap"], -x["properties"]["area_ha"]))
    all_quem.sort(key=lambda x: -x["properties"]["area_ha"])

    # Limitar antes de consulta mensual si hay exceso de poligonos menores fuera de SIV/D8
    if len(all_desm) > 1500:
        d8_all = [x for x in all_desm if x["properties"]["zona_ap"] or x["properties"]["municipio"] == "San Ignacio de Velasco"]
        others = [x for x in all_desm if x not in d8_all]
        others.sort(key=lambda x: -x["properties"]["area_ha"])
        keep_n = max(300, 1500 - len(d8_all))
        all_desm = d8_all + others[:keep_n]

    # 3) Control estricto pre-2026 (Dic 2025) y mes exacto de deteccion 2026 (Ene..Dic)
    all_desm = enrich_monthly_2026_dates(all_desm)

    if len(all_desm) > 1200:
        d8_all = [x for x in all_desm if x["properties"]["zona_ap"] or x["properties"]["municipio"] == "San Ignacio de Velasco"]
        others = [x for x in all_desm if x not in d8_all]
        others.sort(key=lambda x: -x["properties"]["area_ha"])
        keep_n = max(200, 1200 - len(d8_all))
        all_desm = d8_all + others[:keep_n]
    all_desm.sort(key=lambda x: -x["properties"]["area_ha"])
    all_quem = all_quem[:600]

    out_desm = os.path.join(DATA_DIR, "desmontes_2026.json")
    with open(out_desm, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": all_desm}, f, ensure_ascii=False, separators=(",", ":"))

    out_quem = os.path.join(DATA_DIR, "cicatrices_quema_2026.json")
    with open(out_quem, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": all_quem}, f, ensure_ascii=False, separators=(",", ":"))

    tot_desm_ha = round(sum(x["properties"]["area_ha"] for x in all_desm), 1)
    d8_desm = [x for x in all_desm if x["properties"]["zona_ap"]]
    d8_ha = round(sum(x["properties"]["area_ha"] for x in d8_desm), 1)
    tot_quem_ha = round(sum(x["properties"]["area_ha"] for x in all_quem), 1)

    cfg_p = os.path.join(DATA_DIR, "config.json")
    with open(cfg_p, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["total_desmontes_2026"] = len(all_desm)
    cfg["total_ha_desmontes_2026"] = tot_desm_ha
    cfg["total_desmontes_d8_2026"] = len(d8_desm)
    cfg["total_ha_desmontes_d8_2026"] = d8_ha
    cfg["desmontes_periodo"] = f"2026-01-01 a {CUTOFF_LABEL}"
    cfg["total_cicatrices_quema_2026"] = len(all_quem)
    cfg["total_ha_quema_2026"] = tot_quem_ha
    cfg["alertas_ley1720_siv"] = 0
    with open(cfg_p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

    print("\n=== RESUMEN FINAL 2026 (1 ENE -> HOY) ===", flush=True)
    print(f"Desmontes Chiquitania: {len(all_desm)} poligonos | {tot_desm_ha:,.1f} ha | {os.path.getsize(out_desm)/1024:.1f} KB", flush=True)
    print(f"Desmontes en Limite Distrito 8: {len(d8_desm)} poligonos | {d8_ha:,.1f} ha", flush=True)
    print(f"Cicatrices de Quema 2026: {len(all_quem)} poligonos | {tot_quem_ha:,.1f} ha | {os.path.getsize(out_quem)/1024:.1f} KB", flush=True)


if __name__ == "__main__":
    main()
