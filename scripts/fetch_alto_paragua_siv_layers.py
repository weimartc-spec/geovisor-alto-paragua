import os
import json
import urllib.parse
import requests

BASE_DIR = r"C:\Users\Weimar\.gemini\antigravity\scratch\geovisor-alto-paragua"
DATA_DIR = os.path.join(BASE_DIR, "data")
CACHE_DIR = os.path.join(BASE_DIR, "scripts", "_cache")
os.makedirs(CACHE_DIR, exist_ok=True)

SBDA_ROOT = "https://services6.arcgis.com/qLRgGlMLQWVPFPVS/arcgis/rest/services"
WWF_FF_ROOT = "https://services1.arcgis.com/RTK5Unh1Z71JKIiR/arcgis/rest/services"

# Bounding box de San Ignacio de Velasco / Alto Paragua
SIV_BBOX = "-62.05,-16.85,-59.80,-13.40"

def fetch_arcgis_geojson(service_url, where="1=1", bbox=None, max_Precision=4):
    feats = []
    offset = 0
    step = 1000
    while True:
        params = {
            "where": where,
            "outFields": "*",
            "outSR": "4326",
            "f": "geojson",
            "resultOffset": offset,
            "resultRecordCount": step,
        }
        if bbox:
            params["geometry"] = bbox
            params["geometryType"] = "esriGeometryEnvelope"
            params["inSR"] = "4326"
            params["spatialRel"] = "esriSpatialRelIntersects"
        r = requests.get(f"{service_url}/query", params=params, timeout=90)
        r.raise_for_status()
        data = r.json()
        batch = data.get("features", [])
        feats.extend(batch)
        props = data.get("properties", {})
        if len(batch) < step and not props.get("exceededTransferLimit"):
            break
        if len(batch) == 0:
            break
        offset += len(batch)

    def round_coords(c):
        if not c:
            return c
        if isinstance(c[0], (int, float)):
            return [round(c[0], max_Precision), round(c[1], max_Precision)]
        return [round_coords(x) for x in c]

    for f in feats:
        if f.get("geometry") and f["geometry"].get("coordinates"):
            f["geometry"]["coordinates"] = round_coords(f["geometry"]["coordinates"])
    return feats

print("1. Descargando Centros Poblados / Comunidades SIV...")
com_feats = fetch_arcgis_geojson(f"{SBDA_ROOT}/Centros_poblados_SIV/FeatureServer/0", max_Precision=5)
print(f"   Comunidades descargadas: {len(com_feats)}")

# Identificar comunidades del sector Alto Paragua / Bajo Paragua / Norte de SIV (Distrito 8 y zona de influencia)
ALTO_PARAGUA_KEYWORDS = [
    "piso firme", "porvenir", "florida", "bella vista", "campamento", "cachuela",
    "paragua", "remanso", "palmarito", "esperanza", "san martin", "espiritu",
    "santa clara", "peña", "tierra hermosa", "san roque", "candelaria", "asuncion",
    "mercedes", "villa", "puerto", "chiquitano"
]

clean_com = []
ap_count = 0
for f in com_feats:
    p = f.get("properties", {})
    g = f.get("geometry", {})
    if not g or not g.get("coordinates"):
        continue
    lon, lat = g["coordinates"][0], g["coordinates"][1]
    nom = str(p.get("nombre_c_1") or p.get("NOMBRE") or "Comunidad S/N").strip()
    pob = int(p.get("poblacion_") or 0)
    viv = int(p.get("viviendas_") or 0)
    tipo = str(p.get("TIPO") or "Comunidad").strip()
    # Distrito 8 / Cuenca Paragua en SIV se ubica principalmente al norte de lat -15.45 (cuenca del Rio Paragua / Bajo Paragua / Noel Kempff)
    es_alto_paragua = (lat >= -15.45)
    if es_alto_paragua:
        ap_count += 1
    clean_com.append({
        "type": "Feature",
        "properties": {
            "nombre": nom,
            "municipio": "San Ignacio de Velasco",
            "zona": "Distrito 8 / Alto Paraguá" if es_alto_paragua else "San Ignacio de Velasco (Otros Distritos)",
            "es_alto_paragua": es_alto_paragua,
            "poblacion": pob,
            "viviendas": viv,
            "tipo": tipo,
            "lat": round(lat, 5),
            "lon": round(lon, 5)
        },
        "geometry": {"type": "Point", "coordinates": [round(lon, 5), round(lat, 5)]}
    })

clean_com.sort(key=lambda x: (not x["properties"]["es_alto_paragua"], -x["properties"]["poblacion"]))
print(f"   Comunidades en sector Norte / Alto Paraguá (lat >= -15.45): {ap_count}")
for c in clean_com[:25]:
    cp = c["properties"]
    print(f"     - {cp['nombre']} | zona={cp['zona']} | pob={cp['poblacion']} | ({cp['lat']}, {cp['lon']})")

with open(os.path.join(DATA_DIR, "comunidades_siv.json"), "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": clean_com}, f, ensure_ascii=False, separators=(",", ":"))

print("\n2. Descargando TIOC, Áreas Protegidas y Reservas Forestales de SIV / Alto Paraguá...")
ap_layers = []

def parse_ha(val, shape_area=0):
    if val is not None and str(val).strip() != "":
        s = str(val).strip().replace(".", "").replace(",", ".") if str(val).count(".") > 1 else str(val).strip().replace(",", ".")
        try:
            v = float(s)
            if v > 0:
                return round(v, 1)
        except Exception:
            pass
    try:
        return round(float(shape_area or 0) / 10000.0, 1)
    except Exception:
        return 0.0

# TIOC SIV
for f in fetch_arcgis_geojson(f"{SBDA_ROOT}/TIOC_SIV/FeatureServer/0", max_Precision=4):
    p = f.get("properties", {})
    ap_layers.append({
        "type": "Feature",
        "properties": {
            "nombre": str(p.get("name") or "TIOC San Ignacio de Velasco"),
            "categoria": "TIOC / Territorio Indígena",
            "subtipo": "TIOC",
            "area_ha": parse_ha(None, p.get("Shape__Area"))
        },
        "geometry": f["geometry"]
    })

# APM Bajo Paragua SIV
for f in fetch_arcgis_geojson(f"{SBDA_ROOT}/APM_Bajo_Paragua_SIV/FeatureServer/0", max_Precision=4):
    p = f.get("properties", {})
    ap_layers.append({
        "type": "Feature",
        "properties": {
            "nombre": str(p.get("AREA_PROTE") or "APM Bajo Paraguá"),
            "categoria": str(p.get("CATEGORIA") or "Área Protegida Municipal"),
            "subtipo": "AP_MUNICIPAL",
            "base_legal": str(p.get("BASE_LEGAL") or ""),
            "area_ha": parse_ha(p.get("SUPERFICIE"), p.get("Shape__Area"))
        },
        "geometry": f["geometry"]
    })

# APM Laguna Marfil
for f in fetch_arcgis_geojson(f"{SBDA_ROOT}/APM_Laguna_Marfil/FeatureServer/0", max_Precision=4):
    p = f.get("properties", {})
    ap_layers.append({
        "type": "Feature",
        "properties": {
            "nombre": str(p.get("AREA_PROTE") or p.get("NOMBRE") or "APM Laguna Marfil"),
            "categoria": "Área Protegida Municipal",
            "subtipo": "AP_MUNICIPAL",
            "area_ha": parse_ha(p.get("SUPERFICIE"), p.get("Shape__Area"))
        },
        "geometry": f["geometry"]
    })

# PN Noel Kempff Mercado
for f in fetch_arcgis_geojson(f"{SBDA_ROOT}/%C3%81reas_protegidas_nacionales/FeatureServer/0", bbox=SIV_BBOX, max_Precision=4):
    p = f.get("properties", {})
    ap_layers.append({
        "type": "Feature",
        "properties": {
            "nombre": str(p.get("NOMBRE") or p.get("nombre") or p.get("AREA_PROTE") or "PN Noel Kempff Mercado"),
            "categoria": "Área Protegida Nacional",
            "subtipo": "AP_NACIONAL",
            "area_ha": parse_ha(p.get("SUPERFICIE"), p.get("Shape__Area"))
        },
        "geometry": f["geometry"]
    })

# Reservas Forestales SIV
for f in fetch_arcgis_geojson(f"{SBDA_ROOT}/Reservas_Forestales_SIV/FeatureServer/0", max_Precision=4):
    p = f.get("properties", {})
    ap_layers.append({
        "type": "Feature",
        "properties": {
            "nombre": str(p.get("NOMBRE") or p.get("RESERVA") or p.get("Ley") or "Reserva Forestal Bajo Paraguá"),
            "categoria": "Reserva Forestal",
            "subtipo": "RESERVA_FORESTAL",
            "area_ha": parse_ha(p.get("SUPERFICIE"), p.get("Shape__Area"))
        },
        "geometry": f["geometry"]
    })

print(f"   Polígonos TIOC / Áreas Protegidas / Reservas: {len(ap_layers)}")
for a in ap_layers:
    print("    *", a["properties"]["subtipo"], "->", a["properties"]["nombre"])

print("\n3. Descargando Saneamiento SIV (Catastro INRA: Comunidades tituladas + Predios Ganaderos/Agrícolas)...")
san_feats = fetch_arcgis_geojson(f"{SBDA_ROOT}/Saneamiento_SIV/FeatureServer/0", max_Precision=4)
print(f"   Predios Saneamiento SIV: {len(san_feats)}")
with open(os.path.join(CACHE_DIR, "saneamiento_siv_raw.json"), "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": san_feats}, f, ensure_ascii=False)

# Extraer propiedades comunitarias / indígenas / TCOs del saneamiento en Alto Paraguá y SIV
com_lands = []
modalidades = set()
calificaciones = set()
for sf in san_feats:
    sp = sf.get("properties", {})
    mod = str(sp.get("Modalidad") or "").strip()
    cal = str(sp.get("Calificaci") or "").strip()
    clas = str(sp.get("Clasificac") or "").strip()
    nom = str(sp.get("NombrePlan") or sp.get("Parcela") or "").strip()
    tco = str(sp.get("TCOs") or "").strip()
    agru = str(sp.get("AgruSocial") or "").strip()
    sup = float(sp.get("SUP_CC") or 0)
    modalidades.add(mod)
    calificaciones.add(f"{cal} | {clas}")
    is_com = ("COMUN" in cal.upper()) or ("TCO" in mod.upper()) or ("TIOC" in mod.upper()) or ("INDIG" in agru.upper()) or (tco not in ("", " ", "None", "0"))
    if is_com and sf.get("geometry"):
        com_lands.append({
            "type": "Feature",
            "properties": {
                "nombre": nom or agru or "Tierra Comunitaria",
                "categoria": f"Tierra Comunitaria / {cal or mod}",
                "subtipo": "COMUNIDAD_TITULADA",
                "area_ha": round(sup, 1),
                "agrupacion": agru
            },
            "geometry": sf["geometry"]
        })

print(f"   Modalidades encontradas: {sorted(list(modalidades))}")
print(f"   Calificaciones/Clasificaciones: {sorted(list(calificaciones))[:15]}")
print(f"   Tierras Comunitarias tituladas extraídas de Saneamiento: {len(com_lands)}")

# Guardar Áreas Protegidas + TIOC (y tierras comunitarias de zona norte lat >= -15.55 para mantener archivo ligero)
def geom_max_lat(geom):
    coords = geom.get("coordinates", [])
    best = -90.0
    def walk(c):
        nonlocal best
        if not c:
            return
        if isinstance(c[0], (int, float)):
            if c[1] > best:
                best = c[1]
        else:
            for x in c:
                walk(x)
    walk(coords)
    return best

com_lands_ap = [c for c in com_lands if geom_max_lat(c["geometry"]) >= -15.65]
print(f"   Tierras Comunitarias en Alto Paraguá / Norte SIV: {len(com_lands_ap)}")
for cl in com_lands_ap[:20]:
    print(f"     + {cl['properties']['nombre']} ({cl['properties']['area_ha']} ha)")

all_territorios = ap_layers + com_lands_ap
out_terr = os.path.join(DATA_DIR, "territorios_protegidos_siv.json")
with open(out_terr, "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": all_territorios}, f, ensure_ascii=False, separators=(",", ":"))
print(f"   -> Guardado territorios_protegidos_siv.json ({os.path.getsize(out_terr)/1024:.1f} KB)")

print("\n4. Descargando Forest Foresight (Predicción IA WWF de Riesgo de Deforestación en SIV)...")
ff_feats = []
for lvl_idx, lvl_name in [(0, "Muy Alto Riesgo (IA Forest Foresight)"), (1, "Alto Riesgo (IA Forest Foresight)")]:
    try:
        sub = fetch_arcgis_geojson(f"{WWF_FF_ROOT}/Forest_Foresight_predictions_zones/FeatureServer/{lvl_idx}", bbox=SIV_BBOX, max_Precision=4)
        for sf in sub:
            ff_feats.append({
                "type": "Feature",
                "properties": {
                    "riesgo_ia": lvl_name,
                    "nivel": 2 if lvl_idx == 0 else 1
                },
                "geometry": sf["geometry"]
            })
    except Exception as e:
        print(f"   Aviso Forest Foresight nivel {lvl_idx}: {e}")

out_ff = os.path.join(DATA_DIR, "forest_foresight_siv.json")
with open(out_ff, "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": ff_feats}, f, ensure_ascii=False, separators=(",", ":"))
print(f"   Polígonos Forest Foresight en SIV: {len(ff_feats)} ({os.path.getsize(out_ff)/1024:.1f} KB)")

print("\n5. Descargando Fuentes de Agua (Atajados y Pozos) para Brigadas Comunitarias...")
agua_feats = []
for src_name, tipo_lbl in [("Atajados", "Atajado / Reservorio"), ("Pozos", "Pozo de Agua")]:
    try:
        pts = fetch_arcgis_geojson(f"{SBDA_ROOT}/{src_name}/FeatureServer/0", max_Precision=5)
        for pf in pts:
            g = pf.get("geometry")
            if not g or g.get("type") != "Point":
                continue
            agua_feats.append({
                "type": "Feature",
                "properties": {"tipo": tipo_lbl},
                "geometry": g
            })
    except Exception as e:
        print(f"   Aviso {src_name}: {e}")

out_agua = os.path.join(DATA_DIR, "fuentes_agua_siv.json")
with open(out_agua, "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": agua_feats}, f, ensure_ascii=False, separators=(",", ":"))
print(f"   Fuentes de agua SIV: {len(agua_feats)} ({os.path.getsize(out_agua)/1024:.1f} KB)")
