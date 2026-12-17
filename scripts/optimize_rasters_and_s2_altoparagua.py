import os
import json
import requests
from PIL import Image

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG_DIR = os.path.join(BASE_DIR, "img")
DATA_DIR = os.path.join(BASE_DIR, "data")

print("=== 1. OPTIMIZANDO RASTERS PESADOS (JPEG PROGRESIVO + PNG INDEXADO TRANSPARENTE) ===")
# Los mosaicos Sentinel-2 son opacos -> JPEG progresivo reduce de ~6 MB a ~450 KB (-92%)
jpg_targets = [
    ("s2_rgb.png", "s2_rgb.jpg", 82),
    ("s2_swir.png", "s2_swir.jpg", 82),
    ("s2_detalle_concepcion.png", "s2_detalle_concepcion.jpg", 84),
]

saved_bytes = 0
for src_name, dst_name, qual in jpg_targets:
    src_p = os.path.join(IMG_DIR, src_name)
    dst_p = os.path.join(IMG_DIR, dst_name)
    if os.path.exists(src_p):
        im = Image.open(src_p)
        if im.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", im.size, (11, 15, 23))
            im_rgba = im.convert("RGBA")
            bg.paste(im_rgba, mask=im_rgba.split()[3])
            im = bg
        else:
            im = im.convert("RGB")
        # Redimensionar si supera 2000px para carga agil en celulares rurales
        if max(im.size) > 2000:
            ratio = 2000.0 / max(im.size)
            im = im.resize((int(im.size[0]*ratio), int(im.size[1]*ratio)), Image.Resampling.LANCZOS)
        im.save(dst_p, "JPEG", quality=qual, optimize=True, progressive=True)
        old_kb = os.path.getsize(src_p) / 1024.0
        new_kb = os.path.getsize(dst_p) / 1024.0
        saved_bytes += (os.path.getsize(src_p) - os.path.getsize(dst_p))
        print(f"  {src_name} ({old_kb:.1f} KB) -> {dst_name} ({new_kb:.1f} KB) [-{(1 - new_kb/old_kb)*100:.1f}%]")
        os.remove(src_p)

# Los rasters con fondo transparente (precip_gpm.png) se optimizan preservando canal alfa
for p_alpha in ["precip_gpm.png", "progresion_2026.png"]:
    sp = os.path.join(IMG_DIR, p_alpha)
    if os.path.exists(sp):
        old_s = os.path.getsize(sp)
        im = Image.open(sp).convert("RGBA")
        if max(im.size) > 1600:
            ratio = 1600.0 / max(im.size)
            im = im.resize((int(im.size[0]*ratio), int(im.size[1]*ratio)), Image.Resampling.BILINEAR)
        q_im = im.quantize(colors=64, method=Image.Quantize.FASTOCTREE)
        q_im.save(sp, "PNG", optimize=True)
        new_s = os.path.getsize(sp)
        saved_bytes += max(0, old_s - new_s)
        print(f"  {p_alpha}: {old_s/1024:.1f} KB -> {new_s/1024:.1f} KB")

print(f"Total ahorrado en imagenes raster: {saved_bytes / (1024*1024):.2f} MB")

print("\n=== 2. GENERANDO DETALLE SENTINEL-2 SWIR (B12-B8A-B4) SOBRE ALTO PARAGUA (GEE) ===")
ap_bounds = [[-15.42, -61.60], [-13.52, -60.25]]
try:
    import ee
    gee_proj = os.environ.get("GEE_PROJECT")
    ee.Initialize(project=gee_proj) if gee_proj else ee.Initialize()
    ap_geom = ee.Geometry.Rectangle([-61.60, -15.42, -60.25, -13.52], "EPSG:4326", False)
    s2_ap = (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(ap_geom)
        .filterDate("2026-08-15", "2026-12-03")
        .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 25))
        .median()
        .clip(ap_geom)
    )
    vis_ap = s2_ap.visualize(bands=["B12", "B8A", "B4"], min=[300, 800, 250], max=[4200, 4500, 2800], gamma=[1.1, 1.1, 1.05])
    thumb_url = vis_ap.getThumbURL({
        "region": ap_geom,
        "dimensions": 1600,
        "crs": "EPSG:4326",
        "format": "jpg"
    })
    r = requests.get(thumb_url, timeout=180)
    r.raise_for_status()
    out_ap_jpg = os.path.join(IMG_DIR, "s2_detalle_altoparagua.jpg")
    with open(out_ap_jpg, "wb") as f:
        f.write(r.content)
    im_ap = Image.open(out_ap_jpg).convert("RGB")
    im_ap.save(out_ap_jpg, "JPEG", quality=84, optimize=True, progressive=True)
    print(f"  [OK] Generado s2_detalle_altoparagua.jpg ({os.path.getsize(out_ap_jpg)/1024:.1f} KB)")
except Exception as e:
    print(f"  [AVISO] Miniatura GEE Alto Paragua: {e}")

# Simplificar ligeramente vertices redundantes en territorios_protegidos_siv.json y limpiar nombres individuales privados
terr_p = os.path.join(DATA_DIR, "territorios_protegidos_siv.json")
if os.path.exists(terr_p):
    with open(terr_p, "r", encoding="utf-8") as f:
        tgj = json.load(f)
    clean_t = []
    for feat in tgj.get("features", []):
        pr = feat.get("properties", {})
        sub = pr.get("subtipo", "")
        nom = pr.get("nombre", "")
        if sub == "COMUNIDAD_TITULADA":
            u = nom.upper()
            if not any(k in u for k in ["COMUNIDAD", "INDIGENA", "CENTRAL", "CIBAPA", "OTB", "TCO", "CAMPESINA", "ASOCIACION", "CABILDO"]):
                continue
        # Diezmado suave en anillos gigantes (> 400 vertices) para carga instantanea en movil
        def thin_ring(ring):
            if len(ring) <= 350:
                return [[round(pt[0], 4), round(pt[1], 4)] for pt in ring]
            step = max(2, len(ring) // 300)
            out = [[round(ring[i][0], 4), round(ring[i][1], 4)] for i in range(0, len(ring) - 1, step)]
            out.append([round(ring[-1][0], 4), round(ring[-1][1], 4)])
            if out[0] != out[-1]:
                out.append(out[0])
            return out
        g = feat.get("geometry", {})
        if g.get("type") == "Polygon":
            g["coordinates"] = [thin_ring(r) for r in g["coordinates"]]
        elif g.get("type") == "MultiPolygon":
            g["coordinates"] = [[thin_ring(r) for r in poly] for poly in g["coordinates"]]
        clean_t.append(feat)
    with open(terr_p, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": clean_t}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"  [OK] territorios_protegidos_siv.json optimizado: {len(clean_t)} territorios ({os.path.getsize(terr_p)/1024:.1f} KB)")

# Actualizar config.json
cfg_path = os.path.join(DATA_DIR, "config.json")
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

jpg_map = {
    "s2_rgb": "img/s2_rgb.jpg",
    "s2_swir": "img/s2_swir.jpg",
    "s2_detalle_concepcion": "img/s2_detalle_concepcion.jpg",
}
for k, v in cfg.get("rasters", {}).items():
    if k in jpg_map:
        v["url"] = jpg_map[k]
    full_f = os.path.join(BASE_DIR, v["url"].replace("/", os.sep))
    if os.path.exists(full_f):
        v["size_kb"] = round(os.path.getsize(full_f) / 1024.0, 1)

ap_jpg = os.path.join(IMG_DIR, "s2_detalle_altoparagua.jpg")
if os.path.exists(ap_jpg):
    cfg["rasters"]["s2_detalle_altoparagua"] = {
        "url": "img/s2_detalle_altoparagua.jpg",
        "bounds": ap_bounds,
        "size_kb": round(os.path.getsize(ap_jpg) / 1024.0, 1)
    }

with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
print("[OK] config.json actualizado.")
