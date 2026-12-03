import os
import json
import math
import datetime
import urllib.request
import urllib.parse

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")

BBOX = "-64.85,-20.30,-57.35,-13.40"
VIIRS_URL = "https://services9.arcgis.com/RHVPKKiFTONKtxq3/arcgis/rest/services/Satellite_VIIRS_Thermal_Hotspots_and_Fire_Activity/FeatureServer/0/query"
MODIS_URL = "https://services9.arcgis.com/RHVPKKiFTONKtxq3/arcgis/rest/services/MODIS_Thermal_v1/FeatureServer/1/query"

COMPASS_16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]

def get_json(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "GeovisorAltoParagua-Bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))

def fetch_all_esri(base_url):
    all_feats = []
    offset = 0
    step = 2000
    while True:
        q = urllib.parse.urlencode({
            "where": "1=1",
            "geometry": BBOX,
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "outSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "resultOffset": offset,
            "resultRecordCount": step,
            "f": "json"
        })
        data = get_json(f"{base_url}?{q}")
        feats = data.get("features", [])
        all_feats.extend(feats)
        if len(feats) < step and not data.get("exceededTransferLimit"):
            break
        offset += len(feats)
        if not feats or offset >= 14000:
            break
    return all_feats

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
    j = len(ring) - 1
    for i in range(len(ring)):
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

def classify_int(frp):
    if not frp or frp < 15.0:
        return "Baja (< 15 MW)"
    if frp >= 100.0:
        return "Extrema (>= 100 MW)"
    if frp >= 50.0:
        return "Alta (50 - 100 MW)"
    return "Media (15 - 50 MW)"

def fmt_bot_and_utc(ms):
    if not ms:
        return "N/D", "N/D"
    dt_utc = datetime.datetime.fromtimestamp(ms / 1000.0, tz=datetime.timezone.utc)
    dt_bot = dt_utc - datetime.timedelta(hours=4)
    return dt_bot.strftime("%Y-%m-%d %H:%M"), dt_utc.strftime("%Y-%m-%d %H:%M")

def main():
    with open(os.path.join(DATA_DIR, "municipios_chiquitania.json"), "r", encoding="utf-8") as f:
        mun_gj = json.load(f)

    mun_idx = []
    for mf in mun_gj.get("features", []):
        g = mf.get("geometry")
        if g and g.get("coordinates"):
            mun_idx.append((ring_bbox(g["coordinates"]), g, mf["properties"]))

    def find_mun(lon, lat):
        for b, g, p in mun_idx:
            if point_in_geom(lon, lat, g, b):
                return p
        return None

    viirs_raw = fetch_all_esri(VIIRS_URL)
    modis_raw = fetch_all_esri(MODIS_URL)

    viirs_out = []
    mun_v_cnt, mun_m_cnt, mun_max_frp = {}, {}, {}

    for f in viirs_raw:
        a = f.get("attributes") or {}
        g = f.get("geometry") or {}
        lon = g.get("x", a.get("longitude"))
        lat = g.get("y", a.get("latitude"))
        if lon is None or lat is None:
            continue
        lon, lat = float(lon), float(lat)
        mp = find_mun(lon, lat)
        if not mp:
            continue
        mname = mp["municipio"]
        pname = mp["provincia"]
        frp = round(float(a.get("frp") or 0.0), 1)
        tk = round(float(a.get("bright_ti4") or 0.0), 1)
        dt_bot, dt_utc = fmt_bot_and_utc(a.get("acq_time") or a.get("acq_date"))
        mun_v_cnt[mname] = mun_v_cnt.get(mname, 0) + 1
        mun_max_frp[mname] = max(mun_max_frp.get(mname, 0.0), frp)
        viirs_out.append({
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "sat": str(a.get("satellite") or "VIIRS"),
            "dt_bot": dt_bot,
            "dt": dt_utc,
            "hrs": int(a.get("hours_old") or 0),
            "frp": frp,
            "tk": tk,
            "conf": str(a.get("confidence") or ""),
            "dn": str(a.get("daynight") or ""),
            "int": classify_int(frp),
            "mun": mname,
            "prov": pname
        })

    modis_out = []
    for f in modis_raw:
        a = f.get("attributes") or {}
        g = f.get("geometry") or {}
        lon, lat = g.get("x"), g.get("y")
        if lon is None or lat is None:
            continue
        lon, lat = float(lon), float(lat)
        mp = find_mun(lon, lat)
        if not mp:
            continue
        mname, pname = mp["municipio"], mp["provincia"]
        frp = round(float(a.get("FRP") or 0.0), 1)
        tk = round(float(a.get("BRIGHTNESS") or 0.0), 1)
        dt_bot, dt_utc = fmt_bot_and_utc(a.get("ACQ_DATE"))
        mun_m_cnt[mname] = mun_m_cnt.get(mname, 0) + 1
        modis_out.append({
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "sat": str(a.get("SATELLITE") or "MODIS"),
            "dt_bot": dt_bot,
            "dt": dt_utc,
            "hrs": int(a.get("HOURS_OLD") or 0),
            "frp": frp,
            "tk": tk,
            "conf": str(a.get("CONFIDENCE") or ""),
            "dn": str(a.get("DAYNIGHT") or ""),
            "int": classify_int(frp),
            "mun": mname,
            "prov": pname
        })

    if viirs_out:
        with open(os.path.join(DATA_DIR, "focos_viirs.json"), "w", encoding="utf-8") as f:
            json.dump(viirs_out, f, ensure_ascii=False, separators=(",", ":"))
        with open(os.path.join(DATA_DIR, "focos_modis.json"), "w", encoding="utf-8") as f:
            json.dump(modis_out, f, ensure_ascii=False, separators=(",", ":"))

        for mf in mun_gj["features"]:
            mn = mf["properties"]["municipio"]
            mf["properties"]["focos_viirs"] = mun_v_cnt.get(mn, 0)
            mf["properties"]["focos_modis"] = mun_m_cnt.get(mn, 0)
            mf["properties"]["frp_max_mw"] = mun_max_frp.get(mn, 0.0)
        with open(os.path.join(DATA_DIR, "municipios_chiquitania.json"), "w", encoding="utf-8") as f:
            json.dump(mun_gj, f, ensure_ascii=False, separators=(",", ":"))

        # Actualizar vectores de viento sobre los clusters activos usando Open-Meteo (GFS/IFS)
        clusters = {}
        for p in sorted(viirs_out, key=lambda x: (x["mun"] != "San Ignacio de Velasco", -x["frp"])):
            cs = 0.04 if p["frp"] >= 50.0 else 0.12
            k = (round(p["lat"] / cs), round(p["lon"] / cs))
            if k not in clusters:
                clusters[k] = {"foco": p, "cnt": 1, "max_frp": p["frp"]}
            else:
                clusters[k]["cnt"] += 1

        top_clusters = list(clusters.values())[:90]
        if top_clusters:
            lats = ",".join(str(round(c["foco"]["lat"], 4)) for c in top_clusters)
            lons = ",".join(str(round(c["foco"]["lon"], 4)) for c in top_clusters)
            om_url = f"https://api.open-meteo.com/v1/forecast?latitude={lats}&longitude={lons}&current=wind_speed_10m,wind_direction_10m,wind_gusts_10m&wind_speed_unit=kmh"
            try:
                om_res = get_json(om_url, timeout=45)
                if isinstance(om_res, dict):
                    om_res = [om_res]
                wind_out = []
                for c_info, w_item in zip(top_clusters, om_res):
                    cur = w_item.get("current") or {}
                    spd = round(float(cur.get("wind_speed_10m") or 0.0), 1)
                    gust = round(float(cur.get("wind_gusts_10m") or spd), 1)
                    deg_from = round(float(cur.get("wind_direction_10m") or 0.0), 1)
                    deg_to = round((deg_from + 180.0) % 360.0, 1)
                    to_card = COMPASS_16[int(round(deg_to / 22.5)) % 16]
                    from_card = COMPASS_16[int(round(deg_from / 22.5)) % 16]
                    riesgo = "Extremo (Propagación Rápida)" if spd >= 25 else ("Alto (Viento Moderado-Fuerte)" if spd >= 15 else ("Moderado (Brisa Activa)" if spd >= 8 else "Bajo (Viento Leve)"))
                    fp = c_info["foco"]
                    wind_out.append({
                        "lat": fp["lat"],
                        "lon": fp["lon"],
                        "mun": fp["mun"],
                        "prov": fp["prov"],
                        "spd": spd,
                        "gust": gust,
                        "deg_to": deg_to,
                        "deg_from": deg_from,
                        "to_card": to_card,
                        "from_card": from_card,
                        "riesgo": riesgo,
                        "frp": c_info["max_frp"],
                        "cnt": c_info["cnt"]
                    })
                if wind_out:
                    with open(os.path.join(DATA_DIR, "viento_focos.json"), "w", encoding="utf-8") as f:
                        json.dump(wind_out, f, ensure_ascii=False, separators=(",", ":"))
            except Exception as e:
                print("Aviso Open-Meteo:", e)

        cfg_p = os.path.join(DATA_DIR, "config.json")
        with open(cfg_p, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        now_bot = now_utc - datetime.timedelta(hours=4)
        cfg["updated_utc"] = now_utc.strftime("%Y-%m-%d %H:%M UTC")
        cfg["updated_bot"] = now_bot.strftime("%Y-%m-%d %H:%M BOT (UTC-4)")
        cfg["total_viirs"] = len(viirs_out)
        cfg["total_modis"] = len(modis_out)
        cfg["total_criticos"] = sum(1 for x in viirs_out if x["frp"] >= 50.0)
        with open(cfg_p, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print(f"Sync exitoso: {len(viirs_out)} VIIRS | {len(modis_out)} MODIS | {cfg['updated_bot']}")

if __name__ == "__main__":
    main()
