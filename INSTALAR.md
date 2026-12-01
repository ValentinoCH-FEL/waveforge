# Instalar Waveforge

## 1. Bajar el programa

La versión con el modo DJ está en la rama `funcion/modo-dj`.

- **Con git** (recomendado):
  ```
  git clone -b funcion/modo-dj https://github.com/ValentinoCH-FEL/waveforge.git
  ```
- **Sin git:** en GitHub, cambia a la rama `funcion/modo-dj` → botón **Code** → **Download ZIP**, y descomprímelo
  donde quieras dejarlo (por ejemplo en Documentos). No lo muevas después: la app apunta a esa carpeta.

## 2. Instalar

| | Mac | Windows |
|---|---|---|
| Doble clic en | `Instalar Waveforge (Mac).command` | `Instalar Waveforge (Windows).bat` |
| Qué instala | Herramientas de Apple, Python 3.13, ffmpeg (con Homebrew), dependencias, motor C++ | Python 3.13 (winget), dependencias, motor C++, ffmpeg |
| Queda | **Waveforge** en Aplicaciones, Launchpad y el Escritorio | **Waveforge** en el Escritorio y el menú Inicio |

- La primera vez tarda (PyTorch y los modelos de IA pesan cientos de MB). Necesita internet.
- **Mac, si dice que no se puede abrir** porque es de un desarrollador no identificado: clic derecho sobre
  `Instalar Waveforge (Mac).command` → **Abrir** → **Abrir**. Solo la primera vez.
  Si no se abre como programa, en la Terminal: `bash "Instalar Waveforge (Mac).command"`.
- Se puede volver a correr cuando quieras: lo que ya está hecho no se repite.
- Si algo falla en Mac, el detalle queda en `instalacion_mac.log` (instalación) o `~/.waveforge/mac.log` (la app).

## 3. Llevar las canciones ya preparadas (de Windows a la Mac)

El DJ analiza cada canción una vez (tempo, tonalidad, ritmo, instrumentos) y lo guarda en la computadora.
Para no repetirlo en la Mac:

1. En Windows, con el USB conectado: doble clic en **`Llevar lo preparado al USB.bat`** (copia unos MB al USB,
   en la carpeta `Waveforge - preparado`).
2. En la Mac, con el USB conectado: corre (o vuelve a correr) `Instalar Waveforge (Mac).command`. Lo copia solo.

Las canciones nuevas (por ejemplo, el reguetón que agregues) el DJ las analiza solo al abrir el USB, en segundo
plano. Si son muchas, conviene abrir el USB en el modo DJ un rato antes de la presentación.

## 4. En la Mac

- El USB aparece en `/Volumes/<nombre del USB>`; el modo DJ lo detecta solo, igual que en Windows.
- Los atajos de Moldear van con **⌘** (⌘Z deshacer, ⇧⌘Z rehacer, ⌘A todo).
- La IA corre en el procesador (en Windows usa la tarjeta gráfica si hay). El DJ mide la velocidad del equipo
  la primera vez y se adapta.
- Requisitos: macOS 11 o más nuevo. En Mac con chip Apple (M1, M2…) funciona todo; en Mac Intel PyTorch puede
  no instalarse.
