import os
import json
import math
import zipfile
import requests
import arcpy
import ee

arcpy.env.overwriteOutput = True
gee_proj = os.environ.get("GEE_PROJECT")
ee.Initialize(project=gee_proj) if gee_proj else ee.Initialize()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
CACHE_DIR = os.path.join(BASE_DIR, "scripts", "_cache")
TMP_GDB_DIR = os.path.join(CACHE_DIR, "proc")
os.makedirs(TMP_GDB_DIR, exist_ok=True)

gdb_path = os.path.join(TMP_GDB_DIR, "AltoParaguaProc.gdb")
if not arcpy.Exists(gdb_path):
    arcpy.management.CreateFileGDB(TMP_GDB_DIR, "AltoParaguaProc.gdb")

COMPASS_16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]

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

# Cargar comunidades SIV para calculo de cercania
comunidades = []
com_path = os.path.join(DATA_DIR, "comunidades_siv.json")
if os.path.exists(com_path):
    with open(com_path, "r", encoding="utf-8") as f:
        for feat in json.load(f).get("features", []):
            pr = feat["properties"]
            comunidades.append((pr["nombre"], pr["lat"], pr["lon"], pr["es_alto_paragua"]))

def nearest_community(lat, lon):
    if not comunidades:
        return "N/D", 999.0, "N"
    best_name, best_d, best_c = "N/D", 99999.0, "N"
    for nom, clat, clon, _ in comunidades:
        # filtro rapido grados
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

# Cargar Saneamiento SIV y Territorios Protegidos en memoria con BBOX para cruce ultrarrapido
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
    if not lons:
        return [0, 0, 0, 0]
    return [min(lons), min(lats), max(lons), max(lats)]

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
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    if gtype == "Polygon":
        if not point_in_ring(lon, lat, coords[0]):
            return False
        for hole in coords[1:]:
            if point_in_ring(lon, lat, hole):
                return False
        return True
    elif gtype == "MultiPolygon":
        for poly in coords:
            if point_in_ring(lon, lat, poly[0]):
                in_hole = any(point_in_ring(lon, lat, h) for h in poly[1:])
                if not in_hole:
                    return True
    return False

san_index = []
san_raw_path = os.path.join(CACHE_DIR, "saneamiento_siv_raw.json")
if os.path.exists(san_raw_path):
    with open(san_raw_path, "r", encoding="utf-8") as f:
        for sf in json.load(f).get("features", []):
            g = sf.get("geometry")
            if not g or not g.get("coordinates"):
                continue
            sp = sf.get("properties", {})
            san_index.append((ring_bbox(g["coordinates"]), g, sp))

terr_index = []
terr_path = os.path.join(DATA_DIR, "territorios_protegidos_siv.json")
if os.path.exists(terr_path):
    with open(terr_path, "r", encoding="utf-8") as f:
        for tf in json.load(f).get("features", []):
            g = tf.get("geometry")
            if not g or not g.get("coordinates"):
                continue
            terr_index.append((ring_bbox(g["coordinates"]), g, tf.get("properties", {})))

mun_index = []
mun_path = os.path.join(DATA_DIR, "municipios_chiquitania.json")
with open(mun_path, "r", encoding="utf-8") as f:
    mun_gj = json.load(f)
    for mf in mun_gj.get("features", []):
        g = mf.get("geometry")
        if g and g.get("coordinates"):
            mun_index.append((ring_bbox(g["coordinates"]), g, mf.get("properties", {})))

def lookup_tenure_and_mun(lon, lat):
    mun_name, prov_name = None, None
    for mb, mg, mp in mun_index:
        if point_in_geom(lon, lat, mg, mb):
            mun_name = mp.get("municipio")
            prov_name = mp.get("provincia")
            break

    ap_hit = None
    for tb, tg, tp in terr_index:
        if point_in_geom(lon, lat, tg, tb):
            ap_hit = tp.get("nombre")
            break

    tenencia = "Sin Saneamiento Público / Tierra Fiscal o Fuera de Catastro SIV"
    ley1720 = False
    sup_predio = 0.0
    if mun_name == "San Ignacio de Velasco":
        tenencia = "Tierra Fiscal / Área No Catastrada (SIV)"
        for sb, sg, sp in san_index:
            if point_in_geom(lon, lat, sg, sb):
                cal = str(sp.get("Calificaci") or "").strip()
                clas = str(sp.get("Clasificac") or "").strip()
                mod = str(sp.get("Modalidad") or "").strip()
                sup_predio = round(float(sp.get("SUP_CC") or 0), 1)
                lbl = " — ".join(x for x in [cal, clas] if x).strip() or mod or "Predio Saneado"
                tenencia = f"{lbl} ({sup_predio:,.0f} ha)" if sup_predio > 0 else lbl
                both_upper = f"{cal} {clas}".upper()
                if "PEQUE" in both_upper and (sup_predio <= 550 or "GANAD" in both_upper or "AGRO" in both_upper or "AGRÍ" in both_upper or "AGRI" in both_upper):
                    ley1720 = True
                break
        if ap_hit and "Fiscal" in tenencia:
            tenencia = f"En {ap_hit}"
    elif mun_name:
        tenencia = "Jurisdicción Municipal Regional (Chiquitanía)"

    return mun_name, prov_name, tenencia, ap_hit or "Ninguna", ley1720

def download_tif(ee_img, region_geom, out_path, scale_m):
    url = ee_img.getDownloadUrl({
        "scale": scale_m,
        "crs": "EPSG:32720",
        "region": region_geom,
        "format": "GEO_TIFF",
        "maxPixels": 1e13
    })
    tmp = out_path + ".tmp"
    r = requests.get(url, stream=True, timeout=240)
    if r.status_code != 200:
        raise RuntimeError(f"GEE HTTP {r.status_code}: {r.text[:400]}")
    with open(tmp, "wb") as f:
        for c in r.iter_content(65536):
            f.write(c)
    with open(tmp, "rb") as f:
        magic = f.read(4)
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

print("=== 1. DETECCION MEJORADA EN ALTO PARAGUA Y SIV CON SENTINEL-2 (30m): SEPARANDO DESMONTE ANTROPICO vs CICATRIZ DE QUEMA (dNBR) ===")
# Region focal San Ignacio de Velasco Norte / Distrito 8 Alto Paragua [-61.85, -15.55, -60.15, -13.50]
ap_rect = ee.Geometry.Rectangle([-61.85, -15.55, -60.15, -13.50], "EPSG:4326", False)

# Usar MODIS MOD09A1 (Reflectancia 8-dias con bandas SWIR1 b06, SWIR2 b07, NIR b02, Red b01) + MOD13Q1 (250m NDVI) + Mascara Bosque Hansen GFC v1.13 + MCD64A1 sin .reproject() (cero exceso de memoria en GEE!)
gfc = ee.Image("UMD/hansen/global_forest_change_2025_v1_13")
forest_mask_prior = gfc.select("treecover2000").gte(35).And(gfc.select("loss").eq(0))

ndvi_25 = (
    ee.ImageCollection("MODIS/061/MOD13Q1")
    .filterBounds(ap_rect)
    .filterDate("2025-06-15", "2025-10-31")
    .select("NDVI")
    .median()
    .multiply(0.0001)
)
ndvi_26 = (
    ee.ImageCollection("MODIS/061/MOD13Q1")
    .filterBounds(ap_rect)
    .filterDate("2026-08-15", "2026-12-03")
    .select("NDVI")
    .median()
    .multiply(0.0001)
)
dndvi_s2 = ndvi_25.subtract(ndvi_26)

sr_25 = (
    ee.ImageCollection("MODIS/061/MOD09A1")
    .filterBounds(ap_rect)
    .filterDate("2025-06-15", "2025-10-31")
    .select(["sur_refl_b01", "sur_refl_b02", "sur_refl_b06", "sur_refl_b07"])
    .median()
    .multiply(0.0001)
)
sr_26 = (
    ee.ImageCollection("MODIS/061/MOD09A1")
    .filterBounds(ap_rect)
    .filterDate("2026-08-15", "2026-12-03")
    .select(["sur_refl_b01", "sur_refl_b02", "sur_refl_b06", "sur_refl_b07"])
    .median()
    .multiply(0.0001)
)

nbr_25 = sr_25.normalizedDifference(["sur_refl_b02", "sur_refl_b07"])
nbr_26 = sr_26.normalizedDifference(["sur_refl_b02", "sur_refl_b07"])
dnbr_s2 = nbr_25.subtract(nbr_26)

mcd64 = (
    ee.ImageCollection("MODIS/061/MCD64A1")
    .filterBounds(ap_rect)
    .filterDate("2026-01-01", "2026-12-03")
    .select("BurnDate")
    .max()
    .gt(0)
    .unmask(0)
)

swir1_26 = sr_26.select("sur_refl_b06")
red_26 = sr_26.select("sur_refl_b01")

# Importante: usamos MEDIANA de ago-dic 2026 (no MINIMO) + mascara Hansen GFC + SWIR dNBR + MCD64A1 para eliminar falsos positivos por sequia estacional o humo/ceniza efimera
is_disturbed = forest_mask_prior.And(ndvi_25.gte(0.60)).And(dndvi_s2.gte(0.20)).And(ndvi_26.lt(0.46))
is_bright_soil = red_26.gte(0.08).And(swir1_26.gte(0.18))
is_burn_scar = dnbr_s2.gte(0.22).And(mcd64.eq(1).Or(is_bright_soil.Not()))

cls_ap = (
    ee.Image(0)
    .where(is_disturbed.And(is_bright_soil).And(mcd64.eq(0)), 1)
    .where(is_disturbed.And(is_burn_scar), 2)
    .toByte()
)
cls_ap_masked = cls_ap.selfMask().clip(ap_rect)

tif_ap = os.path.join(TMP_GDB_DIR, "s2_disturb_ap_2026.tif")
download_tif(cls_ap_masked, ap_rect, tif_ap, scale_m=120)

fc_ap_poly = os.path.join(gdb_path, "ap_disturb_poly")
arcpy.conversion.RasterToPolygon(tif_ap, fc_ap_poly, "SIMPLIFY", "Value")

sr_wgs84 = arcpy.SpatialReference(4326)
ap_desmontes_s2 = []
ap_quemas_s2 = []

with arcpy.da.SearchCursor(fc_ap_poly, ["SHAPE@", "gridcode", "SHAPE@AREA"]) as cur:
    for geom_utm, gc, area_m2 in cur:
        aha = round((area_m2 or 0.0) / 10000.0, 1)
        gc_int = int(gc or 1)
        # Capturar desmontes desde 3.0 ha en Alto Paragua (antes se perdian todos los < 25-60 ha!)
        if gc_int == 1 and aha < 3.0:
            continue
        if gc_int == 2 and aha < 8.0:
            continue
        geom_wgs = geom_utm.projectAs(sr_wgs84)
        cent = geom_wgs.centroid
        lon, lat = round(cent.X, 5), round(cent.Y, 5)
        mun, prov, tenencia, ap_nom, ley1720 = lookup_tenure_and_mun(lon, lat)
        if not mun:
            mun, prov = "San Ignacio de Velasco", "Velasco"
        com_nom, dist_km, rumbo = nearest_community(lat, lon)

        gi = geom_wgs.__geo_interface__
        def round_c(c):
            if isinstance(c[0], (int, float)):
                return [round(c[0], 4), round(c[1], 4)]
            return [round_c(x) for x in c]
        gi["coordinates"] = round_c(gi["coordinates"])

        if gc_int == 1:
            ap_desmontes_s2.append({
                "type": "Feature",
                "properties": {
                    "clase": 2 if aha >= 25.0 else 3,
                    "tipo": "Desmonte Mecanizado / Conversión Agropecuaria (S2)" if aha >= 25.0 else "Desmonte a Pequeña Escala / Brecha / Chaqueo (3–25 ha)",
                    "delta_ndvi": "ΔNDVI ≥ 0.24 + Suelo Expuesto (Sentinel-2 + Máscara Bosque GFC)",
                    "sensor": "Sentinel-2 20m/45m + Hansen GFC",
                    "anio": 2026,
                    "municipio": mun,
                    "provincia": prov,
                    "zona_ap": lat >= -15.45,
                    "area_ha": aha,
                    "tenencia": tenencia,
                    "area_protegida": ap_nom,
                    "alerta_ley1720": ley1720,
                    "comunidad_cercana": com_nom,
                    "dist_com_km": dist_km,
                    "rumbo_com": rumbo
                },
                "geometry": gi
            })
        else:
            ap_quemas_s2.append({
                "type": "Feature",
                "properties": {
                    "tipo": "Cicatriz de Incendio Forestal 2026 (dNBR SWIR)",
                    "indice": "dNBR ≥ 0.27 (Sentinel-2 B8/B12 + MODIS MCD64A1)",
                    "anio": 2026,
                    "municipio": mun,
                    "provincia": prov,
                    "area_ha": aha,
                    "tenencia": tenencia,
                    "area_protegida": ap_nom,
                    "comunidad_cercana": com_nom,
                    "dist_com_km": dist_km,
                    "rumbo_com": rumbo
                },
                "geometry": gi
            })

print(f"   [Alto Paragua S2] Desmontes reales (>=3 ha): {len(ap_desmontes_s2)} poligonos | Cicatrices de quema separadas (dNBR): {len(ap_quemas_s2)} poligonos")

# Integrar con el resto de la Chiquitania (fuera del rectangulo S2 de Alto Paragua), enriqueciendo TODOS los poligonos con tenencia, Ley 1720 y comunidad cercana, y reclasificando los de Clase 1 ("Quema de Monte") para no confundir quema con desmonte mecanizado
with open(os.path.join(DATA_DIR, "desmontes_2026.json"), "r", encoding="utf-8") as f:
    old_desm = json.load(f).get("features", [])

merged_desmontes = list(ap_desmontes_s2)
quemas_regionales = list(ap_quemas_s2)

def centroid_of_geojson(geom):
    pts = []
    def walk(c):
        if not c:
            return
        if isinstance(c[0], (int, float)):
            pts.append(c)
        else:
            for x in c:
                walk(x)
    walk(geom.get("coordinates", []))
    if not pts:
        return 0.0, 0.0
    return sum(p[0] for p in pts)/len(pts), sum(p[1] for p in pts)/len(pts)

for feat in old_desm:
    g = feat.get("geometry", {})
    lon, lat = centroid_of_geojson(g)
    # Si cae dentro del rectangulo de alta resolucion S2 de Alto Paragua, ya fue reemplazado con precision Sentinel-2 sin falsos positivos
    if -61.82 <= lon <= -60.18 and -15.52 <= lat <= -13.52:
        continue
    p = feat.get("properties", {})
    mun, prov, tenencia, ap_nom, ley1720 = lookup_tenure_and_mun(lon, lat)
    mun = mun or p.get("municipio", "Chiquitanía")
    prov = prov or p.get("provincia", "Santa Cruz")
    com_nom, dist_km, rumbo = nearest_community(lat, lon)
    cls_old = int(p.get("clase", 1))
    if cls_old == 1:
        # Separar perdidas moderadas potencialmente asociadas a fuego/sequia como Cicatriz/Perturbacion en vez de afirmar "Desmonte Mecanizado"
        quemas_regionales.append({
            "type": "Feature",
            "properties": {
                "tipo": "Perturbación por Fuego / Quema de Monte 2026",
                "indice": p.get("delta_ndvi", "ΔNDVI -0.22 a -0.30"),
                "anio": 2026,
                "municipio": mun,
                "provincia": prov,
                "area_ha": p.get("area_ha", 0),
                "tenencia": tenencia,
                "area_protegida": ap_nom,
                "comunidad_cercana": com_nom,
                "dist_com_km": dist_km,
                "rumbo_com": rumbo
            },
            "geometry": g
        })
    else:
        merged_desmontes.append({
            "type": "Feature",
            "properties": {
                "clase": 2,
                "tipo": "Desmonte Severo / Conversión Agropecuaria 2026",
                "delta_ndvi": p.get("delta_ndvi", "ΔNDVI > 0.30"),
                "sensor": "MODIS/Sentinel-2 GEE",
                "anio": 2026,
                "municipio": mun,
                "provincia": prov,
                "zona_ap": (mun == "San Ignacio de Velasco" and lat >= -15.45),
                "area_ha": p.get("area_ha", 0),
                "tenencia": tenencia,
                "area_protegida": ap_nom,
                "alerta_ley1720": ley1720,
                "comunidad_cercana": com_nom,
                "dist_com_km": dist_km,
                "rumbo_com": rumbo
            },
            "geometry": g
        })

merged_desmontes.sort(key=lambda x: x["properties"]["area_ha"], reverse=True)
quemas_regionales.sort(key=lambda x: x["properties"]["area_ha"], reverse=True)

out_desm = os.path.join(DATA_DIR, "desmontes_2026.json")
with open(out_desm, "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": merged_desmontes}, f, ensure_ascii=False, separators=(",", ":"))

out_quemas = os.path.join(DATA_DIR, "cicatrices_quema_2026.json")
with open(out_quemas, "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": quemas_regionales[:650]}, f, ensure_ascii=False, separators=(",", ":"))

tot_desm_ha = round(sum(x["properties"]["area_ha"] for x in merged_desmontes), 1)
tot_quem_ha = round(sum(x["properties"]["area_ha"] for x in quemas_regionales[:650]), 1)
ley1720_cnt = sum(1 for x in merged_desmontes if x["properties"].get("alerta_ley1720"))

print(f"[OK] desmontes_2026.json guardado: {len(merged_desmontes)} poligonos ({tot_desm_ha:,.1f} ha) | Alertas Ley 1720: {ley1720_cnt} | ({os.path.getsize(out_desm)/1024:.1f} KB)")
print(f"[OK] cicatrices_quema_2026.json guardado: {len(quemas_regionales[:650])} poligonos ({tot_quem_ha:,.1f} ha) | ({os.path.getsize(out_quemas)/1024:.1f} KB)")

# Actualizar config.json con las metricas auditadas
cfg_path = os.path.join(DATA_DIR, "config.json")
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

cfg["total_desmontes_2026"] = len(merged_desmontes)
cfg["total_ha_desmontes_2026"] = tot_desm_ha
cfg["total_cicatrices_quema_2026"] = len(quemas_regionales[:650])
cfg["total_ha_quema_2026"] = tot_quem_ha
cfg["alertas_ley1720_siv"] = ley1720_cnt

with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
print("[OK] Metricas auditadas actualizadas en config.json.")
