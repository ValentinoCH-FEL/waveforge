#!/bin/bash
# Instalador de Waveforge para Mac. Doble clic en Finder (la primera vez: clic derecho → Abrir).
# Deja todo listo y crea la app «Waveforge» en Aplicaciones y en el Escritorio:
#   1. herramientas de Apple (para compilar el motor de filtros en C++),
#   2. Python con Tkinter (la ventana del programa),
#   3. ffmpeg y libsamplerate (con Homebrew, si está o si aceptas instalarlo),
#   4. el entorno .venv con todas las dependencias (PyTorch, Demucs, Whisper...),
#   5. el motor nativo libfiltro.dylib,
#   6. lo preparado del USB en Windows, si lo trajiste (carpeta «Waveforge - preparado»),
#   7. la app Waveforge.app.
# Se puede volver a correr cuando quieras: lo que ya está hecho no se repite.

cd "$(dirname "$0")" || exit 1
CARPETA="$(pwd)"
LOG="$CARPETA/instalacion_mac.log"
exec > >(tee -a "$LOG") 2>&1

titulo() { printf '\n\033[1;35m== %s ==\033[0m\n' "$1"; }
falla() { printf '\n\033[1;31m%s\033[0m\n' "$1"; echo "El detalle quedó en: $LOG"; read -r -p "Enter para cerrar..." _; exit 1; }
pregunta() { local r; read -r -p "$1 [s/n] " r; [[ "$r" =~ ^[sSyY] ]]; }

echo "Instalando Waveforge en: $CARPETA"
echo "Mac: $(sw_vers -productVersion 2>/dev/null) · $(uname -m)"

# Lo bajado de internet trae la marca de «cuarentena» de macOS, que bloquea abrir los scripts.
xattr -dr com.apple.quarantine "$CARPETA" 2>/dev/null || true
chmod +x "$CARPETA"/iniciar.sh "$CARPETA"/native/*.sh "$CARPETA"/*.command 2>/dev/null || true

if [ "$(uname -m)" = "x86_64" ]; then
    echo "Aviso: esta Mac es Intel. PyTorch ya no publica versiones nuevas para Intel;"
    echo "se intentará con Python 3.12. Si falla la instalación de torch, esa es la causa."
fi

# ---------- 1. Herramientas de Apple (clang++) ----------
titulo "1/7 Herramientas de compilación de Apple"
if ! xcode-select -p >/dev/null 2>&1; then
    echo "Faltan las Command Line Tools de Xcode. Se abre el instalador de Apple."
    xcode-select --install 2>/dev/null || true
    echo "Cuando termine esa instalación, vuelve a abrir este instalador."
    read -r -p "Enter para cerrar..." _
    exit 0
fi
echo "OK: $(xcode-select -p)"

# ---------- Homebrew (opcional, para ffmpeg) ----------
if ! command -v brew >/dev/null 2>&1; then
    for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do
        [ -x "$b" ] && eval "$("$b" shellenv)" && break
    done
fi

# ---------- 2. Python con Tkinter ----------
titulo "2/7 Python"
python_sirve() {  # versión 3.11+ y con Tkinter
    "$1" -c 'import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}
buscar_python() {
    local orden=(3.13 3.12 3.14 3.11)
    [ "$(uname -m)" = "x86_64" ] && orden=(3.12 3.11 3.13)
    for v in "${orden[@]}"; do
        for p in "/Library/Frameworks/Python.framework/Versions/$v/bin/python$v" \
                 "/opt/homebrew/bin/python$v" "/usr/local/bin/python$v" "$(command -v "python$v")"; do
            if [ -n "$p" ] && [ -x "$p" ] && python_sirve "$p"; then echo "$p"; return 0; fi
        done
    done
    return 1
}

if [ -x .venv/bin/python ] && python_sirve .venv/bin/python; then
    PY=.venv/bin/python
    echo "OK: ya hay entorno ($(.venv/bin/python --version))"
else
    PY="$(buscar_python)"
    if [ -z "$PY" ] && command -v brew >/dev/null 2>&1; then
        echo "Instalando Python 3.13 con Homebrew..."
        brew install python@3.13 python-tk@3.13 || falla "No se pudo instalar Python con Homebrew."
        PY="$(buscar_python)"
    fi
    if [ -z "$PY" ]; then
        echo "No hay un Python 3.11+ con Tkinter."
        echo "Se abre la página oficial: descarga «macOS 64-bit universal2 installer» de Python 3.13,"
        echo "instálalo y vuelve a abrir este instalador."
        open "https://www.python.org/downloads/macos/"
        read -r -p "Enter para cerrar..." _
        exit 0
    fi
    echo "OK: $PY ($("$PY" --version))"
    rm -rf .venv
    echo "Creando el entorno .venv ..."
    "$PY" -m venv .venv || falla "No se pudo crear el entorno de Python."
fi

# ---------- 3. ffmpeg y libsamplerate ----------
titulo "3/7 ffmpeg (abrir MP3/M4A y descargar)"
if ! command -v brew >/dev/null 2>&1 && ! command -v ffmpeg >/dev/null 2>&1; then
    echo "ffmpeg se instala con Homebrew (https://brew.sh), que no está en esta Mac."
    if pregunta "¿Instalar Homebrew ahora? (te pedirá la contraseña de la Mac)"; then
        /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" \
            || echo "No se pudo instalar Homebrew; se sigue sin ffmpeg."
        for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do
            [ -x "$b" ] && eval "$("$b" shellenv)" && break
        done
    fi
fi
if command -v brew >/dev/null 2>&1; then
    command -v ffmpeg >/dev/null 2>&1 || brew install ffmpeg || echo "Aviso: no se pudo instalar ffmpeg."
    brew list libsamplerate >/dev/null 2>&1 || brew install libsamplerate || true
fi
if command -v ffmpeg >/dev/null 2>&1; then echo "OK: ffmpeg"; else echo "Aviso: sin ffmpeg (los MP3 igual abren; descargar no)."; fi

# ---------- 4. Dependencias ----------
titulo "4/7 Dependencias (la primera vez tarda: PyTorch pesa cientos de MB)"
if ! cmp -s requirements.txt .venv/requirements.instalado; then
    .venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip
    .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt \
        || falla "Falló la instalación de dependencias (revisa la conexión a internet)."
    .venv/bin/python -m pip install --disable-pip-version-check -q --no-deps audio-separator \
        || echo "Aviso: audio-separator no se instaló (el modelo karaoke no estará)."
    cp requirements.txt .venv/requirements.instalado
fi
.venv/bin/python -c "import numpy, sounddevice, soundfile, torch, librosa, sklearn, tkinter" \
    || falla "Faltan dependencias aunque pip terminó. Vuelve a correr el instalador."
echo "OK: dependencias"

# ---------- 5. Motor nativo ----------
titulo "5/7 Motor de filtros en C++"
if [ ! -f native/libfiltro.dylib ]; then
    bash native/build_mac.sh || echo "Aviso: no compiló el motor; la app abre, pero sin efectos en Moldear."
fi
[ -f native/libfiltro.dylib ] && echo "OK: native/libfiltro.dylib"

# ---------- 6. Lo preparado del USB (traído desde Windows) ----------
titulo "6/7 Canciones ya preparadas"
DATOS="$HOME/.waveforge"
mkdir -p "$DATOS"
for origen in /Volumes/*/"Waveforge - preparado"; do
    [ -d "$origen" ] || continue
    echo "Encontrado: $origen"
    if [ ! -f "$DATOS/dj_biblioteca.json" ]; then
        cp "$origen/dj_biblioteca.json" "$DATOS/" 2>/dev/null && echo "  biblioteca analizada copiada"
    else
        echo "  esta Mac ya tiene su propia biblioteca analizada; no se reemplaza"
    fi
    for sub in cache_analisis juez dj_perfiles; do
        [ -d "$origen/$sub" ] && mkdir -p "$DATOS/$sub" && cp -Rn "$origen/$sub/." "$DATOS/$sub/" 2>/dev/null
    done
    [ -f "$origen/dj_transiciones.jsonl" ] && [ ! -f "$DATOS/dj_transiciones.jsonl" ] \
        && cp "$origen/dj_transiciones.jsonl" "$DATOS/"
    echo "  listo: el DJ no vuelve a analizar esas canciones"
done
echo "OK"

# ---------- 7. La app ----------
titulo "7/7 App Waveforge"
DESTINO="/Applications"
[ -w "$DESTINO" ] || DESTINO="$HOME/Applications"
mkdir -p "$DESTINO"
APP="$DESTINO/Waveforge.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Waveforge</string>
  <key>CFBundleDisplayName</key><string>Waveforge</string>
  <key>CFBundleIdentifier</key><string>pe.utp.waveforge</string>
  <key>CFBundleExecutable</key><string>Waveforge</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleIconFile</key><string>Waveforge</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/Waveforge" <<LANZADOR
#!/bin/bash
# Abre Waveforge desde la carpeta donde se instaló. Si la moviste, vuelve a correr el instalador.
cd "$CARPETA" || { osascript -e 'display alert "Waveforge" message "No encuentro la carpeta del programa: $CARPETA. Vuelve a correr el instalador."'; exit 1; }
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"   # ffmpeg de Homebrew
mkdir -p "\$HOME/.waveforge"
exec "$CARPETA/.venv/bin/python" "$CARPETA/app/main.py" >> "\$HOME/.waveforge/mac.log" 2>&1
LANZADOR
chmod +x "$APP/Contents/MacOS/Waveforge"

# ícono: una onda dibujada con Python (instalador/icono.py)
.venv/bin/python instalador/icono.py icns "$APP/Contents/Resources/Waveforge.icns" || true

ln -sfn "$APP" "$HOME/Desktop/Waveforge" 2>/dev/null || true
touch "$APP"
echo "OK: $APP (y un acceso en el Escritorio)"

printf '\n\033[1;32mListo. Waveforge está instalado.\033[0m\n'
echo "Ábrelo desde Aplicaciones, Launchpad o el Escritorio."
echo "La primera vez que uses la IA se bajan sus modelos (necesita internet unos minutos)."
if pregunta "¿Abrir Waveforge ahora?"; then open "$APP"; fi
