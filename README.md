# YtDownload Pro

Aplicación de escritorio en Python (`CustomTkinter` + `Pillow` + `yt-dlp`) para descargar video y audio de YouTube con aceleración multi-segmento, cola concurrente e historial persistente.

## Características

- **Descargas por segmentos paralelos (1 a 16 conexiones)**: Motor `SegmentedHttpFD` para descargas HTTP Range en paralelo (con reanudación exacta mediante `.seg.json`, rotación automática de mirrors ante errores y bypass directo para flujos `.mp4`/`.m4a`/`.mp3`) y descarga concurrente de fragmentos HLS/DASH.
- **Video, Audio, Playlists, Subtítulos y SponsorBlock**: Soporta `mp4`, `mkv`, `webm`, `mp3`, `m4a`, `flac`, `opus` y `wav`, calidad de audio configurable (`Original`, `320`–`128` kbps), subtítulos dinámicos según idioma disponible, política de colisiones (`auto_rename`, `overwrite`, `skip`) y eliminación opcional de patrocinadores con SponsorBlock.
- **Gestor de cola concurrente**: Hasta 4 descargas simultáneas, barra de progreso global + barra visual por segmento, velocidad agregada, ETA, pausar, reanudar, cancelar, reordenar prioridad, reintentar y modal con el detalle completo de errores.
- **Historial SQLite paginado**: Búsqueda instantánea, filtros por tipo/error, paginación incremental ("Cargar más...") y acciones directas para abrir el archivo (`xdg-open`), mostrar en carpeta, copiar enlace, re-descargar, ver detalle de error o eliminar.
- **Interfaz moderna y Bandeja del sistema**: Tema oscuro/claro, barra inferior de estado (velocidad global + espacio libre), minimización a la bandeja del sistema (`AyatanaAppIndicator3` en Linux), caché LRU de miniaturas configurable (`Descargas/` dentro del proyecto por defecto) y diagnóstico de herramientas (`ffmpeg`, `ffprobe`, `node`, `yt-dlp`, `Pillow`).

## Requisitos e Instalación

Requiere Python 3.11+ (con `tkinter`), `ffmpeg` y `node` (opcional pero recomendado para formatos HD/4K de YouTube).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Ejecución y Pruebas

```bash
# Iniciar la aplicación
.venv/bin/python main.py

# Ejecutar la suite de pruebas
.venv/bin/python -m pytest -v
node --test tests/test_extension_rules.mjs
```

## Extensión de Navegador (estilo XDM)

La extensión detecta videos y música en reproducción incluso dentro de iframes embebidos (`all_frames`) mediante inspección de red y DOM (`ResizeObserver`), muestra un panel flotante adaptativo (claro/oscuro) con selector de formato/calidad de audio, botón para silenciar dominios, menú contextual de clic derecho ("Descargar con YtDownload Pro"), envío seguro en memoria de cookies de sesión para sitios autenticados, captura opcional de descargas del navegador y acceso rápido ("Abrir app") a **YtDownload Pro** por API local (`127.0.0.1:45871`) o Native Messaging (abriendo la app automáticamente si está cerrada o trayéndola al frente si ya está ejecutándose).

### Registrar puente nativo (ya configurado automáticamente o ejecutable manual)
```bash
.venv/bin/python scripts/install_extension_host.py
```

### Cargar la extensión
- **Google Chrome / Brave / Vivaldi**: abre `chrome://extensions` (o `brave://extensions` / `vivaldi://extensions`), activa **Modo de desarrollador** -> **Cargar descomprimida** y selecciona la carpeta `extension/`.
- **Mozilla Firefox**: abre `about:debugging#/runtime/this-firefox` -> **Cargar complemento temporal...** y selecciona `extension-firefox/manifest.json`.

