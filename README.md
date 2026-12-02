# Waveforge — Estudio de Audio

**Versión 2.0** (modo DJ). Novedades al final: [Versión 2.0](#versión-20).

Separa cualquier canción (archivo o enlace de YouTube) en voz principal,
coros e instrumentos con IA, y deja mezclarlos y aplicarles efectos en
tiempo real. Los efectos se calculan en un motor de filtros en C++
(compartido entre Windows/Mac/Linux), conectado por `ctypes` a una
interfaz Tkinter en Python. Proyecto del curso Programación de
Interfaces y Dispositivos Periféricos.

## Qué hace

Tres pestañas:

**1. Separación con IA** — primero se sube la canción: un archivo de audio o video (WAV, MP3,
M4A, OGG, FLAC...) o un enlace de YouTube, de hasta 10 minutos, y lo
separa:
- Demucs (modelo de 6 pistas) separa voz, batería, bajo, guitarra,
  piano y otros instrumentos.
- Donde hay voz, un modelo karaoke (MDX-Net) la parte en **voz
  principal** y **coros**. En Windows corre en la tarjeta gráfica
  (DirectML: NVIDIA, AMD o Intel, también las integradas), ~3 veces más
  rápido que en el procesador, y al mismo tiempo que Demucs.
- **Calidad alta**: la voz la saca Mel-Band RoFormer, bastante más
  limpia que Demucs. Sin tarjeta NVIDIA es lenta (varias veces lo que
  dura la canción); la primera vez descarga ~900 MB.
- **Modo concierto**: para videos en vivo donde el público canta, grita
  o aplaude. Un modelo entrenado para eso (UVR-MDX-NET Crowd HQ, en la
  tarjeta gráfica) saca al público de la voz: queda en su propia pista
  «Público» y la «Voz principal» queda con el cantante. Para dejar solo
  su voz: botón S de «Voz principal» en Moldear, y exportar. Si el
  público canta tan fuerte como el cantante, algo se cuela.
- Solo aparecen las pistas que realmente suenan. Al terminar, la
  canción se abre sola en Moldear. Las últimas 5 canciones separadas
  quedan en caché: volver a cargarlas es instantáneo.

**2. Moldear** — después se moldea, en un editor de pistas en línea de tiempo:
- Cada pista en su carril, con volumen, M (silenciar), S (solo), tamaño
  del carril y eliminar. Con un tramo elegido, el volumen de la pista
  cambia **solo ese tramo**, en vivo.
- Zoom animado (Ctrl+rueda o botones), moverse en el tiempo
  (Shift+rueda o la barra de abajo), cabezal de reproducción, reloj y
  vúmetro estéreo.
- Arrastrando sobre una o varias pistas se elige un **tramo**, y solo a
  ese tramo se le aplica: subir/bajar volumen, silenciar, fade in/out o
  un efecto: **ecualizador de graves, medios y agudos**, pasa-bajos,
  pasa-altos, normalización o limpiar ruido. Todos los efectos corren en
  el motor nativo en C++.
- **Identificador de voz**: en la pista de voz se marca un tramo donde
  se oye solo al cantante y se pulsa «🎤 Identificar voz». La app saca
  la huella de esa voz y, en cada momento de la pista, baja lo que no se
  parece (público, otras personas). Una «exigencia» ajustable, con vista
  previa en vivo, decide cuánto se quita. Lo que suena *al mismo tiempo*
  que el cantante no se puede quitar así: para eso está el Modo
  concierto, y los dos se combinan.
- Las ediciones no tocan el audio original: deshacer/rehacer (Ctrl+Z /
  Ctrl+Y) es exacto. Cada tramo editado queda marcado en su carril.
- A/B: escuchar la canción original en el mismo segundo, para comparar.
- Exporta la mezcla o cada pista (con sus ediciones) como WAV.

**3. DJ** — mezcla sola las canciones de una carpeta o un USB:
- Analiza cada canción una vez (BPM, compases y tonalidad en la rueda
  Camelot) y lo guarda en `~/.waveforge/`.
- Detecta el USB conectado y organiza la biblioteca por género (la
  carpeta de cada canción, o su etiqueta), artista y título.
- **Plan de la sesión**: una lista de géneros con su duración (por
  tiempo o por cantidad de canciones); al cumplirse, el DJ pasa solo al
  siguiente. En «Variado» el DJ decide: se queda de 3 a 5 canciones en
  un género y cambia al que mejor empalma.
- Mientras suena una canción, elige la siguiente (tempo que se pueda
  igualar, tonalidad compatible, energía parecida, opcionalmente el
  mismo artista, y algo de azar) y arma la mezcla en segundo plano.
- La transición intercambia pistas en 8 compases: cambio de bajo, quitar
  la batería, voz de una sobre el ritmo de la otra, o corte con eco. La
  canción que entra se alinea beat por beat y después vuelve a su tempo.
- Para gastar poco, la IA separa solo los segundos de la mezcla, y cada
  canción se descarta de la memoria cuando termina.
- 👍 / 👎 en cada mezcla: las recetas con más votos buenos se eligen más
  seguido, y el registro (`dj_transiciones.jsonl`) queda como datos para
  entrenar después un modelo con tu gusto.
- **Aprender de un DJ**: con el audio de una de sus mezclas (sin las
  canciones por separado) se estima cada cuánto cambia de canción,
  cuánto duran sus transiciones y qué técnica usa (corte, fundido o
  quitando los graves). Ese perfil se guarda y el DJ lo aplica al
  mezclar. Es una estimación: en mezclas de prueba con respuesta
  conocida encontró 26 de 36 cambios de canción, con 5 falsos.
- Pendiente: estructura de la canción (intro, coro, final), mezclas por
  palabras de la letra, medir lo que el DJ hace con cada canción (hacen
  falta las canciones originales), datos de Rekordbox y música en línea.

Guarda un registro (`registro.log`) de lo que se hizo y cuándo.

### Atajos de Moldear

| Tecla | Acción |
|---|---|
| Espacio | Reproducir / pausa |
| Arrastrar sobre las pistas | Elegir un tramo (hacia arriba/abajo abarca más pistas) |
| Doble click en una pista | Elegirla entera |
| Ctrl+A / Esc | Elegir todo / quitar la selección |
| Supr | Silenciar el tramo |
| Ctrl+Z / Ctrl+Y | Deshacer / rehacer |
| Ctrl+rueda, + / − | Zoom |
| Shift+rueda | Moverse en el tiempo |
| Click en la regla de tiempo (arriba) | Mover la reproducción ahí |
| Inicio | Volver al principio |

## Estructura

```
.
├── native/                  # motor en C++, mismo código para las 3 plataformas
│   ├── filtro.h              # contrato común que respeta cada filtro
│   ├── filtros/              # un archivo por filtro — así se agregan nuevos
│   ├── build_windows.bat     # genera filtro.dll
│   ├── build_mac.sh          # genera libfiltro.dylib
│   └── build_linux.sh        # genera libfiltro.so
├── app/                     # interfaz en Python
│   ├── main.py               # ventana y pestañas; Separación con IA
│   ├── editor.py             # pestaña Moldear: carriles, zoom, tramos, deshacer
│   ├── ediciones.py          # ediciones por tramo (sin Tk) + resumen de ondas
│   ├── identificador.py      # huella de voz del cantante (WeSpeaker, ONNX)
│   ├── dj_ui.py              # pestaña DJ: biblioteca, cabina y votos
│   ├── dj_aprender.py        # perfil de estilo a partir de la mezcla de un DJ
│   ├── dj_sesion.py          # sesión DJ: reproduce, prepara la siguiente mezcla, descarta lo usado
│   ├── dj_motor.py           # transiciones con stems (recetas, alineación beat a beat)
│   ├── dj_analisis.py        # BPM, grilla de beats y tonalidad de cada canción
│   ├── widgets.py            # botones animados, vúmetro, ayudas
│   ├── separador.py          # separación con IA por trozos + caché
│   ├── importador.py         # convertir archivos (ffmpeg) y descargar de YouTube (yt-dlp)
│   ├── reproductor.py        # mezclador en vivo (sounddevice)
│   ├── procesamiento.py      # aplicar filtros y mezclar pistas
│   ├── motor.py              # wrapper ctypes (carga la lib según el SO)
│   ├── filtros_registry.py   # catálogo de filtros disponibles
│   ├── audio_io.py           # cargar/guardar/validar WAV
│   └── tema.py               # colores y estilos de la interfaz
├── iniciar.bat / iniciar.sh  # doble clic: instala lo que falte y abre la app
├── requirements.txt
└── README.md
```

## Cómo correrlo

Por ahora no hay instalador (se quitó en la versión 2.0): **Windows** doble clic en `iniciar.bat`, **Mac/Linux** `./iniciar.sh`.

La primera vez prepara todo solo (tarda varios minutos) y después solo
abre la app:

1. Crea un entorno de Python en `.venv` dentro de la carpeta del proyecto.
2. Instala las dependencias de `requirements.txt`. Vuelve a hacerlo solo
   cuando ese archivo cambia (por ejemplo, tras un `git pull`).
3. Compila el motor de filtros en C++ si todavía no está compilado.
4. Si falta ffmpeg, ofrece instalarlo con `winget` (en Mac/Linux, avisa
   cómo instalarlo).

yt-dlp (descargas de YouTube) se mantiene al día solo: la app lo revisa
una vez al día en segundo plano, porque YouTube cambia seguido y las
versiones viejas dejan de descargar.

La primera vez que se separa una canción se descargan los modelos de
IA (~140 MB; ~900 MB más si usas la calidad alta) en
`~/.cache/estudio_audio_modelos`.

### Lo que el script no instala

- **Python 3.11 o más nuevo** (probado con 3.14):
  https://www.python.org/downloads/ o `winget install Python.Python.3.14`.
  En Linux puede hacer falta Tkinter aparte (`sudo apt install python3-tk`).
- **Compilador de C++**, solo para compilar el motor la primera vez. En
  Windows, MinGW vía [MSYS2](https://www.msys2.org/)
  (`pacman -S mingw-w64-ucrt-x86_64-gcc`), agregando `C:\msys64\ucrt64\bin`
  al PATH. En Mac viene con `xcode-select --install`; en Linux, `g++`.
  Sin compilador la app abre igual, pero sin efectos.

### A mano (sin los scripts)

```
python -m venv .venv
.venv\Scripts\activate          (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
pip install --no-deps audio-separator
native\build_windows.bat        (o native/build_mac.sh, native/build_linux.sh)
python app/main.py
```

`audio-separator` va con `--no-deps` porque sus dependencias declaradas
no instalan en Python 3.14 (`diffq-fixed` no compila y pide
`beartype<0.19`); `requirements.txt` ya lista las que de verdad necesita.

## Qué PC hace falta

Medido en un Ryzen 5 5600G (6 núcleos, gráficos Radeon integrados, sin
NVIDIA) con 16 GB de RAM:

| | Calidad rápida | Calidad alta (RoFormer) |
|---|---|---|
| Primeros segundos audibles | ~20 s | ~1-2 min |
| Canción de 4 min completa | ~3 min (0.7-0.8x) | ~25 min (~6x) |
| RAM usada por la IA | ~2.5 GB | ~3 GB |

- **Mínimo:** procesador de 4 núcleos, 8 GB de RAM, ~3 GB libres de
  disco (dependencias + modelos), Windows 10/11, macOS o Linux. Funciona,
  pero la separación tarda más que la canción.
- **Recomendado:** 6 núcleos o más y 16 GB de RAM; en Windows, cualquier
  tarjeta gráfica (aunque sea integrada) acelera el karaoke.
- **Ideal:** tarjeta NVIDIA con 6 GB o más de memoria y PyTorch con CUDA:
  la separación es varias veces más rápida que la canción y la calidad
  alta se vuelve práctica, sin cambiar nada del código.

Convertir el archivo no es lo lento: ffmpeg pasa una canción de 4 min a
WAV en ~0.2 s. El tiempo se va en la separación con IA.

## Modelos de IA que usa

| Modelo | Para qué | Licencia |
|---|---|---|
| Demucs `htdemucs_6s` (Meta) | Separar voz, batería, bajo, guitarra, piano y otros | MIT |
| UVR-MDX-NET Karaoke 2 | Voz principal / coros | Comunidad UVR |
| UVR-MDX-NET Crowd HQ (Aufr33) | Modo concierto: quitar al público | Comunidad UVR |
| Mel-Band RoFormer (Kimberley Jensen) | Calidad alta: sacar la voz | Revisar antes de uso comercial |
| [WeSpeaker ResNet34-LM](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM) | Identificador de voz (huella de quien canta) | CC-BY-4.0 |

## Cómo agregar un filtro nuevo (pensado para escalar)

1. Crea `native/filtros/tu_filtro.cpp` con la firma común
   `(float* entrada, float* salida, int cantidad, float parametro)` y
   decláralo en `native/filtro.h`.
2. Agrega una entrada en `app/filtros_registry.py` con su etiqueta,
   descripción, rango de parámetro y `funcion_nativa` (el nombre de la
   función en C++).
3. Vuelve a compilar con el `build_*` de tu sistema: compilan todos los
   `.cpp` de `native/filtros/` sin tener que anotarlos.

Nada en `main.py` ni en `motor.py` necesita cambiar — por eso esta estructura es la base
pensada para, más adelante, convertir esto en un motor de DJ
personalizado (más efectos, mezcla, detección de BPM, etc.) sin
reescribir lo que ya funciona.

## Versión 2.0

Modo DJ: arma una noche entera solo, con las canciones de un USB, y deja que el DJ elija.

- **Nunca queda sin voz (relevo de voces).** La intro de la canción nueva empieza debajo de la
  última estrofa de la que suena, calculada para que la nueva cante justo cuando la otra termina.
  El ritmo pasa de una a otra en 4 compases (el bajo se cambia en el «uno») y la voz de la que
  suena no se ecualiza ni se baja durante el cambio. Si la intro de la nueva trae una frase suelta
  y después música sola, se alinea con la estrofa de corrido.
- **«Mezclar ya»** no corta: espera el final de la estrofa que suena y ahí canta la nueva.
- **El punto elegido se obedece.** Si no alcanza a prepararse con la IA, mezcla por ecualizador en
  ese punto; si igual se pasó, cambia en el compás siguiente (nunca al final de la canción).
- **Créditos hablados al final** («…Flow Music, estás escuchando…»): el cambio termina antes.
- **Tempos que no se pueden igualar:** loop que se achica (el último compás se repite cada vez más
  corto, con filtro) y la nueva entra en el «uno». Ya no hay «corte con eco».
- **Reglas fijas medidas**, sin aprendizaje automático: la mezcla se decide por cómo calza el
  ritmo medido en las dos canciones, dónde canta cada una y la versión del edit (IO, Acapella,
  Coro, Break…).
- No repite canciones en la noche (ni otra versión de la misma).
- Sin instalador por ahora: se abre con `iniciar.bat` / `iniciar.sh`.
