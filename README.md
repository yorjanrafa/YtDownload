# YtDownload Pro
ESTE PROYECTO HA SIDO REALIZADO NETAMENTE CON FINES EDUCATIVOS, NO HACER USO DE FORMA INAPROPIADA, NI PRETENDEMOS LUCRAR O INFIRGIR NORMAS DE LAS PLATAFORMAS.
Aplicación de escritorio en Python (`CustomTkinter` + `Pillow` + `yt-dlp`) para descargar video y audio de YouTube con aceleración multi-segmento, cola concurrente e historial persistente.

## Características

- **Descargas por segmentos paralelos (1 a 16 conexiones)**: Motor `SegmentedHttpFD` para descargas HTTP Range en paralelo (con reanudación exacta mediante `.seg.json`) y descarga concurrente de fragmentos HLS/DASH.
- **Video, Audio, Playlists y Subtítulos**: Soporta `mp4`, `mkv`, `webm`, `mp3`, `m4a`, `flac`, `opus` y `wav`, con detección previa de resoluciones reales, tamaño estimado, miniatura y selección de videos en playlists.
- **Gestor de cola concurrente**: Hasta 4 descargas simultáneas, barra de progreso global + barra visual por segmento, velocidad, ETA, pausar, reanudar, cancelar, reordenar prioridad y reintentar.
- **Historial SQLite**: Búsqueda instantánea, filtros por tipo/error y acciones directas para abrir el archivo (`xdg-open`), mostrar en carpeta, copiar enlace, re-descargar o eliminar.
- **Interfaz moderna**: Tema oscuro y claro, carpeta de descargas configurable (`Descargas/` dentro del proyecto por defecto) y diagnóstico de herramientas (`ffmpeg`, `ffprobe`, `node`, `yt-dlp`, `Pillow`).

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
```
