# Geovisor Alto Paraguá & Chiquitanía — Sistema de Alerta Temprana y Monitoreo Territorial

Geovisor web ligero, instalable como aplicación móvil *offline* (PWA) y adaptado para el monitoreo comunitario de incendios forestales, propagación por viento y deforestación en el **Distrito 8 — Alto Paraguá (San Ignacio de Velasco, Santa Cruz, Bolivia)** y toda la región de la Chiquitanía.

## Mejoras técnicas y metodológicas implementadas

1. **Arquitectura Ultraligera y Modo Rural / Offline (PWA):**
   - `index.html` desacoplado de GeoJSON incrustados (~55 KB frente a 4.69 MB del visor regional original) y rásters comprimidos (-88% de peso, ahorrando ~14 MB).
   - Incluye **Modo Señal Débil** para conexiones rurales y `Service Worker` (`sw.js`) con caché local *offline*.
2. **Estandarización en Hora Oficial de Bolivia (`BOT, UTC-4`):**
   - Todos los popups, paneles, boletines y exportaciones CSV/GeoJSON operan en hora local boliviana (`UTC-4`).
3. **Separación Metodológica Desmonte Antrópico vs. Cicatriz de Quema + Alerta Ley 1720:**
   - Máscara de bosque previo (`Hansen Global Forest Change v1.13`) combinada con reflectancia óptica/SWIR (`ΔNDVI`, suelo expuesto brillante y `dNBR` + `MODIS MCD64A1`) para separar **desmontes antrópicos (desde 3 ha en Alto Paraguá)** de **cicatrices de incendio forestal**.
   - Cruce espacial automático con catastro INRA (`Saneamiento SIV`), identificando tenencia y marcando predios con **Alerta Ley 1720** (pequeñas propiedades ≤ 500 ha con desmonte activo).
4. **Capas Territoriales Oficiales de Alto Paraguá y San Ignacio de Velasco:**
   - 124 comunidades (destacando las **27 comunidades del sector Distrito 8 / Alto Paraguá**), **TIOC Bajo Paraguá**, tierras tituladas **CIBAPA**, **APM y Reserva Forestal Bajo Paraguá**, **PN Noel Kempff Mercado**, **179 fuentes de agua** (atajados y pozos) y predicción IA **Forest Foresight (WWF)**.
5. **Viento en Vivo (Open-Meteo) + Central de Alertas WhatsApp / Radio Handy / COEM:**
   - Actualización automática de velocidad, ráfagas y rumbo de empuje del fuego sobre los clusters activos del momento, calculando distancia y rumbo exactos hacia la comunidad indígena más cercana.
6. **Módulo de Verificación Comunitaria en Campo + GitHub Actions 24/7:**
   - Registro *offline* de hallazgos de brigadas con exportación directa a `.geojson` compatible con ArcGIS Pro / QGIS, y actualización automática en la nube cada 6 horas mediante `.github/workflows/update_satellite_feeds.yml`.
