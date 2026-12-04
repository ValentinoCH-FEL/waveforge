"""
dj_ui.py — pestaña "DJ": una cabina de DJ profesional que maneja la IA.

  - Arriba: los géneros que se detectaron en el USB (familias y subgéneros) y las opciones de la
    sesión (cuánto dura cada género, plan, mismo artista, estilo aprendido).
  - Decks A y B: la que suena y la que viene, con su onda en colores (graves, medios, agudos),
    BPM, tono, versión del edit y el tiempo que falta. En la onda de A se marcan los puntos de cambio.
  - Mezclador al centro: el cruce A ↔ B durante la mezcla, qué receta está usando la IA,
    «Mezclar ya», pre-escucha y los votos 👍 / 👎 (con eso la IA aprende tu gusto).
  - Navegador abajo: árbol con todo el USB por género, por versión del edit (IO, Acapella, Coro...)
    y por tempo; buscador; la tabla con todas las columnas; y el copiloto (qué poner y dónde cambiar).
"""

import os
import sys
import threading
import time
import tkinter as tk
import unicodedata
from tkinter import filedialog, messagebox, ttk

import numpy as np

import dj_aprender
import dj_sesion
import dj_versiones
import tema
from widgets import BotonAnimado, MedidorVolumen

MS_CUADRO = 100
VARIADO = "Variado (el DJ decide)"
# texto del desplegable -> límite del bloque en dj_sesion (None = sin límite)
DURACIONES = {"Sin límite": None, "15 minutos": ("min", 15), "30 minutos": ("min", 30), "45 minutos": ("min", 45),
              "1 hora": ("min", 60), "2 horas": ("min", 120), "3 canciones": ("canciones", 3),
              "5 canciones": ("canciones", 5), "10 canciones": ("canciones", 10)}
COLOR_A, COLOR_B = tema.AZUL, tema.ROJO
NEGRO = "#0d0d10"
# columnas del navegador: clave, título, ancho, alineación
COLUMNAS = (("titulo", "Canción", 230, "w"), ("artista", "Artista", 140, "w"), ("version", "Versión", 105, "w"),
            ("genero", "Género", 125, "w"), ("bpm", "BPM", 44, "e"), ("tono", "Tono", 44, "center"),
            ("dur", "Dur.", 44, "e"), ("estado", "IA", 28, "center"))
# atajos del árbol: versiones de los edits de DJ
VERSIONES_ARBOL = (("io", "IO · entra y sale con ritmo"), ("intro", "Intro"), ("acapella", "Acapella"),
                   ("coro", "Coro / Pre coro"), ("break", "Break · para cambiar a mitad"), ("hype", "Hype"),
                   ("direct", "Direct"), ("clean", "Clean"), ("short", "Short"), ("extended", "Extended"))
TEMPOS_ARBOL = ((0, 90, "Menos de 90"), (90, 100, "90 – 99 (reggaetón, salsa)"), (100, 115, "100 – 114"),
                (115, 135, "115 – 134 (house, pop)"), (135, 999, "135 o más"))


def unidad_extraible():
    """Primera unidad extraíble conectada: la letra en Windows (ej. "E:/") o, en Mac, el volumen
    montado en /Volumes que no sea el disco del sistema (ej. "/Volumes/USB/"). None si no hay."""
    if sys.platform == "darwin":
        try:
            for nombre in sorted(os.listdir("/Volumes")):
                ruta = os.path.join("/Volumes", nombre)
                # el disco del sistema aparece como enlace a "/"; los USB son puntos de montaje
                if (not nombre.startswith(".") and os.path.ismount(ruta)
                        and os.path.realpath(ruta) != "/" and os.access(ruta, os.R_OK)):
                    return ruta + "/"
        except OSError:
            pass
        return None
    try:
        import ctypes
        import string

        mascara = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letra in enumerate(string.ascii_uppercase):
            if mascara >> i & 1 and ctypes.windll.kernel32.GetDriveTypeW(f"{letra}:\\") == 2:  # 2 = extraíble
                return f"{letra}:/"
    except (AttributeError, OSError):
        pass
    return None


def _tiempo(segundos):
    segundos = int(max(0, segundos))
    return f"{segundos // 60}:{segundos % 60:02d}"


def _simple(texto):
    return unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()


def _etiqueta(padre, texto="", color=tema.TEXTO, tam=9, peso="normal", fondo=None, fuente="TkDefaultFont", **kw):
    return tk.Label(padre, text=texto, bg=fondo or padre.cget("bg"), fg=color, font=(fuente, tam, peso), **kw)


# ======================================================================================
#   Onda de un deck: graves (rojo), medios (verde) y agudos (azul), como las cabinas de DJ
# ======================================================================================

def _perfil_de_onda(audio, columnas=700):
    """Por columna: volumen y cuánto es de graves, medios y agudos. Se calcula una vez por canción."""
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    n = len(mono) // columnas
    if n < 64:
        return None
    bloques = mono[:n * columnas].reshape(columnas, n)
    total = np.sqrt(np.mean(np.square(bloques, dtype=np.float32), axis=1)) + 1e-9
    # graves: promedio corto (filtro paso bajo barato); agudos: diferencia entre muestras
    paso = 32
    corto = mono[:n * columnas - (n * columnas) % paso].reshape(-1, paso).mean(axis=1)
    graves = np.sqrt(np.mean(np.square(corto[:len(corto) // columnas * columnas].reshape(columnas, -1)), axis=1))
    agudos = np.sqrt(np.mean(np.square(np.diff(bloques, axis=1)), axis=1))
    graves, agudos = graves / total.max(), agudos / (agudos.max() + 1e-9)
    total = total / total.max()
    medios = np.clip(total - 0.6 * graves - 0.4 * agudos, 0, None)
    return total, graves, medios, agudos


class OndaDeck(tk.Canvas):
    """La canción entera en colores, con la posición, el tramo de la mezcla y los puntos de cambio."""

    def __init__(self, padre, color, al_clic=None, alto=70):
        super().__init__(padre, height=alto, bg=NEGRO, highlightthickness=1, highlightbackground=tema.BORDE, bd=0)
        self.color, self.al_clic = color, al_clic
        self._clave, self._perfil, self._dur = None, None, 1.0
        self._con_audio = False
        self._resultado = None
        self._marcas = []
        self.bind("<Configure>", lambda e: self._dibujar_onda())
        self.bind("<Button-1>", self._clic)

    def poner(self, clave, audio, dur_s):
        """Cambia de canción (clave = índice). El perfil se calcula en otro hilo: la pantalla no se traba."""
        if clave == self._clave and (self._con_audio or audio is None):
            return
        self._clave, self._perfil, self._dur = clave, None, max(dur_s, 1.0)
        self._con_audio = audio is not None
        self._dibujar_onda()
        if audio is None:
            return

        def calcular():
            try:
                self._resultado = (clave, _perfil_de_onda(audio))
            except Exception:  # noqa: BLE001
                self._resultado = (clave, None)
        threading.Thread(target=calcular, daemon=True).start()

    def _listo(self, clave, perfil):
        if clave == self._clave:
            self._perfil = perfil
            self._dibujar_onda()

    def limpiar(self):
        self._clave, self._perfil, self._con_audio = None, None, False
        self.delete("all")

    def _dibujar_onda(self):
        self.delete("onda")
        w, h = max(self.winfo_width(), 10), max(self.winfo_height(), 10)
        medio = h / 2
        if self._perfil is None:
            self.create_line(0, medio, w, medio, fill=tema.BORDE, tags="onda")
            if self._clave is not None:
                self.create_text(w / 2, medio, text="cargando la onda…", fill=tema.TEXTO_SUAVE,
                                 font=("TkDefaultFont", 8), tags="onda")
            return
        total, graves, medios, agudos = self._perfil
        cols = len(total)
        paso = max(1, cols // w) if w < cols else 1
        for x in range(w):
            k = min(cols - 1, int(x * cols / w))
            amp = float(total[k:k + paso].max()) * (medio - 2)
            g, m, a = float(graves[k]), float(medios[k]), float(agudos[k])
            suma = g + m + a + 1e-9
            # color por banda dominante, como las cabinas: graves rojo, medios verde, agudos azul
            r, v, b = int(60 + 195 * g / suma), int(60 + 195 * m / suma), int(80 + 175 * a / suma)
            self.create_line(x, medio - amp, x, medio + amp, fill=f"#{r:02x}{v:02x}{b:02x}", tags="onda")
        self.tag_raise("marca")
        self.tag_raise("cursor")

    def posicion(self, pos_s, mezcla_desde_s=None, puntos=()):
        """Mueve el cursor y redibuja las marcas (barato: solo líneas)."""
        if self._resultado is not None:   # la onda terminó de calcularse en otro hilo
            clave, perfil = self._resultado
            self._resultado = None
            self._listo(clave, perfil)
        w, h = max(self.winfo_width(), 10), max(self.winfo_height(), 10)
        self.delete("cursor", "marca")
        if mezcla_desde_s is not None:
            x = w * mezcla_desde_s / self._dur
            self.create_rectangle(x, 0, w, h, outline="", fill="#ffffff", stipple="gray12", tags="marca")
            self.create_text(x + 3, 3, text="mezcla", anchor="nw", fill=tema.TEXTO, font=("TkDefaultFont", 7),
                             tags="marca")
        self._marcas = []
        for p in puntos:
            x = w * p["segundo"] / self._dur
            color = "#ffd54a" if p.get("recomendado") else tema.TEXTO_SUAVE
            self.create_line(x, 0, x, h, fill=color, width=2 if p.get("recomendado") else 1, tags="marca")
            self.create_text(x + 2, h - 2, text="★" if p.get("recomendado") else "▲", anchor="sw", fill=color,
                             font=("TkDefaultFont", 8), tags="marca")
            self._marcas.append((x, p["segundo"]))
        if pos_s is not None:
            x = w * pos_s / self._dur
            self.create_rectangle(0, 0, x, h, outline="", fill=NEGRO, stipple="gray50", tags="cursor")
            self.create_line(x, 0, x, h, fill="#ffffff", width=2, tags="cursor")

    def _clic(self, evento):
        if self.al_clic and self._marcas:
            x, segundo = min(self._marcas, key=lambda m: abs(m[0] - evento.x))
            if abs(x - evento.x) < 12:
                self.al_clic(segundo)


# ======================================================================================
#   Un deck (A o B)
# ======================================================================================

class Deck(tk.Frame):
    def __init__(self, padre, letra, color, al_clic_onda=None):
        super().__init__(padre, bg=tema.PANEL, highlightthickness=1, highlightbackground=tema.BORDE)
        self.color = color
        arriba = tk.Frame(self, bg=tema.PANEL)
        arriba.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(arriba, text=letra, bg=color, fg=NEGRO, font=("Segoe UI", 22, "bold"), width=2).pack(side="left")
        derecha = tk.Frame(arriba, bg=tema.PANEL)
        derecha.pack(side="right")
        textos = tk.Frame(arriba, bg=tema.PANEL)
        textos.pack(side="left", fill="x", expand=True, padx=10)
        self.titulo = _etiqueta(textos, "—", tema.TEXTO, 12, "bold", anchor="w", justify="left", wraplength=260)
        self.titulo.pack(fill="x")
        self.artista = _etiqueta(textos, "", color, 10, anchor="w")
        self.artista.pack(fill="x")
        self.version = _etiqueta(textos, "", tema.TEXTO_SUAVE, 8, anchor="w")
        self.version.pack(fill="x")
        self.bpm = _etiqueta(derecha, "--.-", color, 22, "bold", fuente="Consolas")
        self.bpm.grid(row=0, column=0, sticky="e")
        _etiqueta(derecha, "BPM", tema.TEXTO_SUAVE, 7).grid(row=1, column=0, sticky="e")
        self.tiempo = _etiqueta(derecha, "", tema.TEXTO, 18, "bold", fuente="Consolas")
        self.tiempo.grid(row=0, column=1, sticky="e", padx=(16, 0))
        self.tiempo_txt = _etiqueta(derecha, "QUEDA", tema.TEXTO_SUAVE, 7)
        self.tiempo_txt.grid(row=1, column=1, sticky="e")
        datos = tk.Frame(self, bg=tema.PANEL)
        datos.pack(fill="x", padx=10)
        self.tono = _etiqueta(datos, "", tema.TEXTO_SUAVE, 9)
        self.tono.pack(side="left")
        self.genero = _etiqueta(datos, "", tema.TEXTO_SUAVE, 9)
        self.genero.pack(side="right")
        self.onda = OndaDeck(self, color, al_clic=al_clic_onda)
        self.onda.pack(fill="x", padx=10, pady=(4, 10))

    def mostrar(self, cancion, extra_tiempo="", tiempo_texto="QUEDA"):
        if cancion is None:
            for w in (self.titulo, self.artista, self.version, self.tono, self.genero, self.tiempo):
                w.config(text="")
            self.titulo.config(text="—")
            self.bpm.config(text="--.-")
            return
        self.titulo.config(text=cancion["titulo"])
        self.artista.config(text=cancion.get("artista") or "")
        version = cancion.get("version") or ""
        self.version.config(text="" if version == "Original" else f"Versión: {version}")
        self.bpm.config(text=f"{cancion['bpm']:.1f}" if cancion.get("bpm") else "--.-")
        self.tono.config(text=f"Tono {cancion['camelot']} · {cancion['tono']}" if cancion.get("camelot") else "")
        self.genero.config(text=cancion.get("genero") or "")
        self.tiempo.config(text=extra_tiempo)
        self.tiempo_txt.config(text=tiempo_texto)


# ======================================================================================
#   La pestaña
# ======================================================================================

class PestanaDJ(ttk.Frame):
    def __init__(self, padre, registrar_log, antes_de_sonar=None):
        super().__init__(padre)
        self._registrar_log = registrar_log
        self._antes_de_sonar = antes_de_sonar or (lambda: None)   # p. ej. pausar el editor Moldear
        self.sesion = dj_sesion.SesionDJ(al_evento=self._evento_de_fondo)
        self._filas = {}           # índice de la biblioteca -> id de la fila en la tabla
        self._ultimo_indice = None
        self._filtro = ("todo", None)
        self._construir()
        self._tick()

    # ---------- interfaz ----------

    def _construir(self):
        self.configure(style="TFrame")
        raiz = tk.Frame(self, bg=tema.FONDO)
        raiz.pack(fill="both", expand=True)

        # ================= barra superior =================
        barra = tk.Frame(raiz, bg=NEGRO)
        barra.pack(fill="x")
        _etiqueta(barra, "WAVEFORGE DJ", tema.AZUL, 13, "bold", fondo=NEGRO).pack(side="left", padx=(14, 10), pady=6)
        _etiqueta(barra, "· la IA mezcla", tema.TEXTO_SUAVE, 9, fondo=NEGRO).pack(side="left")
        self.etiqueta_preparacion = _etiqueta(barra, "   Conecta un USB con música: se prepara solo.",
                                              tema.TEXTO_SUAVE, 9, fondo=NEGRO)
        self.etiqueta_preparacion.pack(side="left", padx=10)
        BotonAnimado(barra, "🎧  Mixes para revisar", self._abrir_mixes, alto=26, estilo="suave",
                     ayuda="El DJ arma mixes de 20-30 min; tú votas cada cambio y aprende de tus votos").pack(
            side="right", padx=(4, 10))
        BotonAnimado(barra, "⚙  Opciones", self._alternar_avanzado, alto=26, estilo="suave",
                     ayuda="Salidas de audio (público y auriculares) y estilo aprendido de un DJ").pack(
            side="right", padx=(4, 10))
        BotonAnimado(barra, "📂  Cambiar música…", self._elegir_carpeta, alto=26, estilo="suave",
                     ayuda="Otra carpeta de tu PC u otro USB").pack(side="right")
        BotonAnimado(barra, "↻", self._refrescar_salidas, alto=26, ancho=30, estilo="suave",
                     ayuda="Buscar parlantes de nuevo (por ejemplo, uno Bluetooth que acabas de conectar)").pack(
            side="right")
        self.var_salida = tk.StringVar()
        self.combo_salida = ttk.Combobox(barra, textvariable=self.var_salida, state="readonly", width=26)
        self.combo_salida.pack(side="right", padx=(4, 2))
        self.combo_salida.bind("<<ComboboxSelected>>", lambda e: self._salida_elegida())
        _etiqueta(barra, "🔊 Salida", tema.TEXTO_SUAVE, 8, fondo=NEGRO).pack(side="right", padx=(8, 0))
        self.reloj = _etiqueta(barra, "", tema.TEXTO, 11, "bold", fondo=NEGRO, fuente="Consolas")
        self.reloj.pack(side="right", padx=12)
        self.cpu = _etiqueta(barra, "", tema.TEXTO_SUAVE, 9, fondo=NEGRO, fuente="Consolas")
        self.cpu.pack(side="right", padx=6)
        self.medidor = MedidorVolumen(barra, ancho=150, alto=18)
        self.medidor.pack(side="right", padx=6)
        _etiqueta(barra, "MASTER", tema.TEXTO_SUAVE, 7, fondo=NEGRO).pack(side="right")

        # ================= géneros y opciones =================
        generos = tk.Frame(raiz, bg=tema.FONDO)
        generos.pack(fill="x", padx=10, pady=(8, 4))
        opciones = tk.Frame(generos, bg=tema.FONDO)
        opciones.pack(side="right", anchor="n")
        _etiqueta(opciones, "Cada género:", tema.TEXTO_SUAVE, 8).grid(row=0, column=0, sticky="e")
        self.var_duracion = tk.StringVar(value="Sin límite")
        ttk.Combobox(opciones, textvariable=self.var_duracion, values=list(DURACIONES), state="readonly",
                     width=11).grid(row=0, column=1, padx=4)
        self.var_artista = tk.BooleanVar(value=False)
        ttk.Checkbutton(opciones, text="Mismo artista", variable=self.var_artista,
                        command=lambda: setattr(self.sesion, "preferir_artista", self.var_artista.get())).grid(
            row=0, column=2, padx=4)
        self.var_agregar = tk.BooleanVar(value=False)
        ttk.Checkbutton(opciones, text="Armar plan (sumar géneros)", variable=self.var_agregar).grid(
            row=1, column=1, columnspan=2, sticky="w", padx=4)
        BotonAnimado(opciones, "Reiniciar plan", self._reiniciar_plan, alto=22, estilo="suave").grid(
            row=1, column=0, sticky="e")
        self.etiqueta_plan = _etiqueta(opciones, "", tema.AZUL, 8, wraplength=330, justify="left", anchor="w")
        self.etiqueta_plan.grid(row=2, column=0, columnspan=3, sticky="w")
        self.fila_familias = tk.Frame(generos, bg=tema.FONDO)
        self.fila_familias.pack(fill="x")
        self.fila_familias.bind("<Configure>", lambda e: self._acomodar(self.fila_familias))
        self.fila_sub = tk.Frame(generos, bg=tema.FONDO)
        self.fila_sub.pack(fill="x", pady=(2, 0))
        self.fila_sub.bind("<Configure>", lambda e: self._acomodar(self.fila_sub))
        self._familia_abierta = None
        self._unidad_usb = None
        self._fiesta_pendiente = None   # género elegido que espera tener canciones listas para empezar
        self._valores_mostrados = {}    # índice -> valores que muestra la tabla (para no redibujar de más)
        self._plan_inicial = True

        # ================= decks y mezclador =================
        cabina = tk.Frame(raiz, bg=tema.FONDO)
        cabina.pack(fill="x", padx=10, pady=4)
        cabina.columnconfigure(0, weight=1, uniform="deck")
        cabina.columnconfigure(2, weight=1, uniform="deck")
        self.deck_a = Deck(cabina, "A", COLOR_A, al_clic_onda=self._cambiar_en)
        self.deck_a.grid(row=0, column=0, sticky="nsew")
        self.deck_b = Deck(cabina, "B", COLOR_B)
        self.deck_b.grid(row=0, column=2, sticky="nsew")
        mixer = tk.Frame(cabina, bg=tema.PANEL_2, highlightthickness=1, highlightbackground=tema.BORDE, width=300)
        mixer.grid(row=0, column=1, sticky="ns", padx=8)
        mixer.grid_propagate(False)
        mixer.configure(width=300)
        _etiqueta(mixer, "MEZCLADOR · IA", tema.TEXTO_SUAVE, 8, "bold").pack(pady=(8, 2))
        self.etiqueta_receta = _etiqueta(mixer, "esperando", tema.TEXTO, 10, "bold", wraplength=280, justify="center")
        self.etiqueta_receta.pack(fill="x", padx=8)
        self.cruce = tk.Canvas(mixer, height=26, bg=tema.PANEL_2, highlightthickness=0)
        self.cruce.pack(fill="x", padx=14, pady=6)
        self.etiqueta_mensaje = _etiqueta(mixer, "", tema.TEXTO_SUAVE, 8, wraplength=280, justify="center")
        self.etiqueta_mensaje.pack(fill="x", padx=8)
        botones = tk.Frame(mixer, bg=tema.PANEL_2)
        botones.pack(pady=(8, 2))
        self.boton_mezclar = BotonAnimado(botones, "⏭  Mezclar ya", self._mezclar_ya, alto=34, estilo="acento",
                                          ayuda="La mezcla empieza en el próximo compás, con la elegida\n"
                                                "(o la que la IA tenía lista)")
        self.boton_mezclar.pack(side="left")
        BotonAnimado(botones, "■", self._detener, alto=34, ancho=38, ayuda="Detener la sesión").pack(side="left", padx=4)
        self.boton_preescucha = BotonAnimado(botones, "🎧", self._preescuchar, alto=34, ancho=38,
                                             ayuda="Escuchar la mezcla SOLO por los auriculares (el público no la oye).\n"
                                                   "La salida se elige en ⚙ Opciones.")
        self.boton_preescucha.pack(side="left")
        votos = tk.Frame(mixer, bg=tema.PANEL_2)
        votos.pack(pady=(6, 2))
        self.boton_bien = BotonAnimado(votos, "👍 Buena mezcla", lambda: self._votar(1), alto=26,
                                       ayuda="La IA aprende tu gusto (cada 10 votos se reentrena)")
        self.boton_bien.pack(side="left")
        self.boton_mal = BotonAnimado(votos, "👎", lambda: self._votar(-1), alto=26, ancho=38, estilo="peligro",
                                      ayuda="La IA aprende tu gusto (cada 10 votos se reentrena)")
        self.boton_mal.pack(side="left", padx=4)
        self.etiqueta_voto = _etiqueta(mixer, "", tema.TEXTO_SUAVE, 8, wraplength=280, justify="center")
        self.etiqueta_voto.pack(fill="x", padx=8, pady=(2, 8))

        # ================= navegador =================
        navegador = tk.Frame(raiz, bg=tema.FONDO)
        navegador.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        # --- árbol ---
        izquierda = tk.Frame(navegador, bg=tema.PANEL, width=230)
        izquierda.pack(side="left", fill="y")
        izquierda.pack_propagate(False)
        self.arbol = ttk.Treeview(izquierda, show="tree", selectmode="browse")
        self.arbol.pack(fill="both", expand=True, padx=2, pady=2)
        self.arbol.bind("<<TreeviewSelect>>", lambda e: self._elegir_nodo())
        # --- copiloto (derecha) ---
        self.panel_ia = tk.Frame(navegador, bg=tema.PANEL, width=380)
        self.panel_ia.pack(side="right", fill="y", padx=(8, 0))
        self.panel_ia.pack_propagate(False)
        lienzo = tk.Canvas(self.panel_ia, bg=tema.PANEL, highlightthickness=0)
        barra_ia = ttk.Scrollbar(self.panel_ia, orient="vertical", command=lienzo.yview)
        lienzo.configure(yscrollcommand=barra_ia.set)
        barra_ia.pack(side="right", fill="y")
        lienzo.pack(side="left", fill="both", expand=True)
        caja = tk.Frame(lienzo, bg=tema.PANEL)
        lienzo.create_window((6, 6), window=caja, anchor="nw", width=355)
        caja.bind("<Configure>", lambda e: lienzo.configure(scrollregion=lienzo.bbox("all")))
        rueda = lambda e: lienzo.yview_scroll(
            int(-e.delta / 120) if abs(e.delta) >= 120 else (-1 if e.delta > 0 else 1), "units")
        lienzo.bind("<Enter>", lambda e: lienzo.bind_all("<MouseWheel>", rueda))
        lienzo.bind("<Leave>", lambda e: lienzo.unbind_all("<MouseWheel>"))

        def titulo(texto, arriba=10):
            _etiqueta(caja, texto, tema.AZUL, 8, "bold", anchor="w").pack(fill="x", pady=(arriba, 2))

        titulo("COPILOTO IA · QUÉ PONER DESPUÉS  (clic: que siga esa)", 2)
        self.marco_recos = tk.Frame(caja, bg=tema.PANEL)
        self.marco_recos.pack(fill="x")
        titulo("¿DÓNDE CAMBIAR?  (también clic en la onda del deck A)")
        self.marco_puntos = tk.Frame(caja, bg=tema.PANEL)
        self.marco_puntos.pack(fill="x")
        titulo("CANCIÓN SELECCIONADA")
        self.marco_info = tk.Frame(caja, bg=tema.PANEL)
        self.marco_info.pack(fill="x")
        self._recos_mostradas = None
        self._puntos_mostrados = None
        self._elegida = None
        self._puntos_actuales = []
        # --- buscador y tabla ---
        centro = tk.Frame(navegador, bg=tema.FONDO)
        centro.pack(side="left", fill="both", expand=True, padx=(8, 0))
        fila_buscar = tk.Frame(centro, bg=tema.FONDO)
        fila_buscar.pack(fill="x", pady=(0, 4))
        _etiqueta(fila_buscar, "🔍", tema.TEXTO_SUAVE, 10).pack(side="left")
        self.var_buscar = tk.StringVar()
        self.entrada_buscar = ttk.Entry(fila_buscar, textvariable=self.var_buscar)
        self.entrada_buscar.pack(side="left", fill="x", expand=True, padx=6)
        self.entrada_buscar.bind("<KeyRelease>", lambda e: self._programar_busqueda())
        self.etiqueta_buscar = _etiqueta(fila_buscar, "", tema.TEXTO_SUAVE, 8)
        self.etiqueta_buscar.pack(side="left")
        self._busqueda_id = None
        marco_tabla = tk.Frame(centro, bg=tema.FONDO)
        marco_tabla.pack(fill="both", expand=True)
        self.tabla = ttk.Treeview(marco_tabla, columns=[c[0] for c in COLUMNAS], show="headings", selectmode="browse")
        for columna, texto, ancho, ancla in COLUMNAS:
            self.tabla.heading(columna, text=texto, command=lambda c=columna: self._ordenar(c))
            self.tabla.column(columna, width=ancho, anchor=ancla, stretch=columna == "titulo")
        desliz = ttk.Scrollbar(marco_tabla, orient="vertical", command=self.tabla.yview)
        self.tabla.configure(yscrollcommand=desliz.set)
        desliz.pack(side="right", fill="y")
        self.tabla.pack(side="left", fill="both", expand=True)
        self.tabla.tag_configure("sonando", foreground=COLOR_A)
        self.tabla.tag_configure("siguiente", foreground=COLOR_B)
        self.tabla.tag_configure("sono", foreground=tema.TEXTO_SUAVE)
        self.tabla.tag_configure("error", foreground=tema.ERROR)
        self.tabla.bind("<Double-Button-1>", lambda e: self._doble_clic_tabla())
        self.tabla.bind("<<TreeviewSelect>>", lambda e: self._mostrar_info())
        self._orden = ("titulo", False)

        self._construir_ventana_opciones()
        self._llenar_salidas()
        self._mostrar_plan()

    def _construir_ventana_opciones(self):
        """Lo que se toca una vez: salidas de audio y estilo aprendido de un DJ."""
        self._avanzado_abierto = False
        self.ventana_avanzada = tk.Toplevel(self)
        self.ventana_avanzada.title("Waveforge DJ · Opciones")
        self.ventana_avanzada.configure(bg=tema.FONDO)
        self.ventana_avanzada.withdraw()
        self.ventana_avanzada.protocol("WM_DELETE_WINDOW", self._alternar_avanzado)
        marco = ttk.Frame(self.ventana_avanzada)
        marco.pack(fill="both", expand=True, padx=14, pady=12)
        salidas = ttk.LabelFrame(marco, text="Salidas de audio (como en una cabina de DJ)")
        salidas.pack(fill="x", pady=(0, 6))
        fila_s = ttk.Frame(salidas)
        fila_s.pack(fill="x", padx=8, pady=8)
        self._salidas = [(None, "La del sistema")] + dj_sesion.salidas_de_audio()
        nombres = [n for _, n in self._salidas]
        ttk.Label(fila_s, text="Público:").pack(side="left")
        self.var_publico = tk.StringVar(value=nombres[0])
        combo_p = ttk.Combobox(fila_s, textvariable=self.var_publico, values=nombres, state="readonly", width=28)
        combo_p.pack(side="left", padx=(6, 14))
        ttk.Label(fila_s, text="Auriculares (pre-escucha):").pack(side="left")
        self.var_auriculares = tk.StringVar(value="Sin pre-escucha")
        combo_a = ttk.Combobox(fila_s, textvariable=self.var_auriculares, state="readonly", width=28,
                               values=["Sin pre-escucha"] + nombres[1:])
        combo_a.pack(side="left", padx=6)
        for combo in (combo_p, combo_a):
            combo.bind("<<ComboboxSelected>>", lambda e: self._elegir_salidas())

        estilo = ttk.LabelFrame(marco, text="Estilo aprendido de un DJ")
        estilo.pack(fill="x")
        fila_estilo = ttk.Frame(estilo)
        fila_estilo.pack(fill="x", padx=8, pady=8)
        self.boton_aprender = BotonAnimado(fila_estilo, "🎓  Aprender de una mezcla…", self._aprender, alto=28,
                                           ayuda="Elige el audio (MP3, WAV...) o el video de un DJ mezclando.\n"
                                                 "Se analiza cada cuánto cambia de canción, cuánto duran sus\n"
                                                 "transiciones y qué técnica usa.")
        self.boton_aprender.pack(side="left")
        self.var_estilo = tk.BooleanVar(value=False)
        self.check_estilo = ttk.Checkbutton(fila_estilo, text="Mezclar con este estilo", variable=self.var_estilo,
                                            command=self._aplicar_estilo)
        self.check_estilo.pack(side="left", padx=12)
        self.etiqueta_estilo = ttk.Label(estilo, text="", foreground=tema.TEXTO_SUAVE, wraplength=640,
                                         justify="left")
        self.etiqueta_estilo.pack(anchor="w", padx=8, pady=(0, 8))
        self._perfil = None
        guardados = dj_aprender.cargar_todos()
        self._mostrar_perfil(guardados[0] if guardados else None)

    # ---------- salida de audio (parlantes, Bluetooth) ----------

    def _llenar_salidas(self):
        self._salidas = [(None, "La del sistema")] + dj_sesion.salidas_de_audio()
        nombres = [n for _, n in self._salidas]
        self.combo_salida.config(values=nombres)
        actual = next((n for i, n in self._salidas if i == self.sesion.salida_publico), nombres[0])
        self.var_salida.set(actual)
        self.var_publico.set(actual)

    def _refrescar_salidas(self):
        if self.sesion.activa:
            # buscar dispositivos reinicia el audio: con música sonando se usa la lista que hay
            self.etiqueta_voto.config(text="Para buscar parlantes nuevos, detén la música un momento (■) y toca ↻.")
            return
        dj_sesion.salidas_de_audio(refrescar=True)
        self._llenar_salidas()
        self.etiqueta_voto.config(text=f"Salidas encontradas: {len(self._salidas) - 1}. Si es Bluetooth, "
                                       "primero conéctalo en Windows (Configuración → Bluetooth).")

    def _salida_elegida(self):
        por_nombre = {n: i for i, n in self._salidas}
        dispositivo = por_nombre.get(self.var_salida.get())
        self.var_publico.set(self.var_salida.get())
        error = self.sesion.cambiar_salida(dispositivo)
        if error:
            self.etiqueta_voto.config(text=f"No se pudo usar «{self.var_salida.get()}»: {error}. Sigue por la anterior.")
            self._llenar_salidas()
        else:
            self.etiqueta_voto.config(text=f"🔊 Sonando por «{self.var_salida.get()}»"
                                           + (" (Bluetooth: puede tener un poco de demora)"
                                              if "bt" in self.var_salida.get().lower() or "bluetooth" in self.var_salida.get().lower() else ""))

    def _elegir_salidas(self):
        por_nombre = {n: i for i, n in self._salidas}
        publico = por_nombre.get(self.var_publico.get())
        auriculares = por_nombre.get(self.var_auriculares.get())
        if auriculares is not None and auriculares == publico:
            messagebox.showinfo("Modo DJ", "Los auriculares tienen que ser otra salida que la del público.")
            self.var_auriculares.set("Sin pre-escucha")
            auriculares = None
        cambio_publico = publico != self.sesion.salida_publico
        self.sesion.salida_auriculares = auriculares
        if cambio_publico:
            self.var_salida.set(self.var_publico.get())
            self._salida_elegida()

    def _preescuchar(self):
        if self.sesion.salida_auriculares is None:
            self.etiqueta_voto.config(text="Elige la salida de los auriculares en ⚙ Opciones.")
        elif not self.sesion.preescuchar():
            self.etiqueta_voto.config(text="La mezcla todavía no está lista.")
        else:
            self.etiqueta_voto.config(text="🎧 Sonando en los auriculares: así va a quedar el cambio.")

    def _alternar_avanzado(self):
        self._avanzado_abierto = not self._avanzado_abierto
        if self._avanzado_abierto:
            self.ventana_avanzada.deiconify()
            self.ventana_avanzada.lift()
        else:
            self.ventana_avanzada.withdraw()

    # ---------- árbol del navegador ----------

    def _armar_arbol(self):
        a = self.arbol
        a.delete(*a.get_children())
        b = self.sesion.biblioteca
        a.insert("", "end", "todo", text=f"🎛  Todo el USB  ({len(b)})", open=True)
        a.insert("", "end", "recos", text="★  Recomendadas ahora (IA)")
        a.insert("", "end", "sonaron", text="🕘  Ya sonaron")
        a.insert("", "end", "generos", text="🎵  Géneros", open=True)
        for familia, subs in self.sesion.generos_por_familia().items():
            total = sum(subs.values())
            nodo = a.insert("generos", "end", f"f:{familia}", text=f"{familia}  ({total})")
            if len(subs) > 1 or list(subs)[0] != familia:
                for genero, n in subs.items():
                    nombre = genero.split(" · ", 1)[1] if " · " in genero else genero
                    a.insert(nodo, "end", f"g:{genero}", text=f"{nombre}  ({n})")
        a.insert("", "end", "versiones", text="🎚  Versiones del DJ (edits)", open=False)
        cuenta = {}
        for c in b:
            for e in c.get("etiquetas") or ():
                cuenta[e] = cuenta.get(e, 0) + 1
            if "pre_coro" in (c.get("etiquetas") or ()):
                cuenta["coro"] = cuenta.get("coro", 0) + 1
        for clave, nombre in VERSIONES_ARBOL:
            if cuenta.get(clave):
                a.insert("versiones", "end", f"v:{clave}", text=f"{nombre}  ({cuenta[clave]})")
        a.insert("", "end", "tempos", text="⏱  Por tempo (BPM)")
        for desde, hasta, nombre in TEMPOS_ARBOL:
            a.insert("tempos", "end", f"t:{desde}:{hasta}", text=nombre)

    def _elegir_nodo(self):
        sel = self.arbol.selection()
        if not sel:
            return
        nodo = sel[0]
        if nodo in ("generos", "versiones", "tempos"):
            nodo = "todo"
        self._filtro = (nodo.split(":", 1)[0], nodo.split(":", 1)[1] if ":" in nodo else None)
        self._buscar()

    def _pasa_filtro(self, i, recos):
        c = self.sesion.biblioteca[i]
        tipo, valor = self._filtro
        if tipo == "recos":
            return i in recos
        if tipo == "sonaron":
            return i in self.sesion._sonadas
        if tipo == "f":
            return dj_versiones.familia(c["genero"]) == valor.lower()
        if tipo == "g":
            return c["genero"] == valor
        if tipo == "v":
            etiquetas = set(c.get("etiquetas") or ())
            return valor in etiquetas or (valor == "coro" and "pre_coro" in etiquetas)
        if tipo == "t":
            desde, hasta = (int(x) for x in valor.split(":"))
            return c.get("bpm") is not None and desde <= c["bpm"] < hasta
        return True

    # ---------- buscador y tabla ----------

    def _programar_busqueda(self):
        if self._busqueda_id is not None:
            self.after_cancel(self._busqueda_id)
        self._busqueda_id = self.after(200, self._buscar)

    def _buscar(self):
        """Muestra solo las canciones del nodo elegido que coinciden con la búsqueda (sin tildes)."""
        self._busqueda_id = None
        palabras = _simple(self.var_buscar.get()).split()
        recos = {r["indice"] for r in (self.sesion.recomendar(30) if self._filtro[0] == "recos" else [])}
        visibles = []
        for i, fila in self._filas.items():
            if not self.tabla.exists(fila):
                continue
            c = self.sesion.biblioteca[i]
            texto = _simple(f"{c['titulo']} {c['artista']} {c['genero']} {c.get('version')}")
            if self._pasa_filtro(i, recos) and all(p in texto for p in palabras):
                visibles.append(i)
            else:
                self.tabla.detach(fila)
        for i in self._ordenados(visibles):
            self.tabla.reattach(self._filas[i], "", "end")
        self.etiqueta_buscar.config(text=f"{len(visibles)} canciones · doble clic: que siga esa")

    def _ordenar(self, columna):
        self._orden = (columna, not self._orden[1] if self._orden[0] == columna else False)
        self._buscar()

    def _ordenados(self, indices):
        columna, al_reves = self._orden
        b = self.sesion.biblioteca
        clave = {"bpm": lambda i: b[i].get("bpm") or 0, "dur": lambda i: b[i].get("dur") or 0,
                 "tono": lambda i: b[i].get("camelot") or ""}.get(
            columna, lambda i: _simple(self._valores(b[i])[[c[0] for c in COLUMNAS].index(columna)]))
        return sorted(indices, key=clave, reverse=al_reves)

    def _doble_clic_tabla(self):
        indice = self._seleccionada()
        if indice is None:
            return
        if self.sesion.activa:
            self._elegir_siguiente(indice)
        else:
            self._empezar(desde_seleccion=True)

    def _seleccionada(self):
        elegida = self.tabla.selection()
        return next((i for i, fila in self._filas.items() if elegida and fila == elegida[0]), None)

    def _mostrar_info(self):
        """La canción elegida en la tabla: sus datos y las otras versiones del mismo tema."""
        for hijo in self.marco_info.winfo_children():
            hijo.destroy()
        i = self._seleccionada()
        if i is None:
            return
        b = self.sesion.biblioteca
        c = b[i]
        _etiqueta(self.marco_info, c["titulo"], tema.TEXTO, 10, "bold", anchor="w", justify="left",
                  wraplength=340).pack(fill="x")
        datos = " · ".join(x for x in (c.get("artista"), c.get("genero"),
                                       f"{c['bpm']:.1f} BPM" if c.get("bpm") else None,
                                       c.get("camelot"), c.get("version")) if x)
        _etiqueta(self.marco_info, datos, tema.TEXTO_SUAVE, 8, anchor="w", justify="left", wraplength=340).pack(fill="x")
        entra = {"ritmo": "entra solo con ritmo", "voz": "entra con la voz sola (acapella)",
                 "coro": "entra directo al coro", "hype": "entra con intro hype"}.get(c.get("entrada"))
        sale = {"ritmo": "sale solo con ritmo", "voz": "sale con la voz sola"}.get(c.get("salida"))
        if entra or sale:
            _etiqueta(self.marco_info, "Edit: " + " · ".join(x for x in (entra, sale) if x), tema.AZUL, 8,
                      anchor="w").pack(fill="x")
        otras = [j for j, x in enumerate(b) if j != i and x.get("grupo") == c.get("grupo")]
        if otras:
            _etiqueta(self.marco_info, f"Otras versiones de este tema ({len(otras)}):", tema.TEXTO_SUAVE, 8,
                      anchor="w").pack(fill="x", pady=(4, 0))
            for j in otras[:10]:
                fila = _etiqueta(self.marco_info, f"   • {b[j].get('version')} — {b[j]['titulo'][:48]}", tema.TEXTO,
                                 8, anchor="w", cursor="hand2")
                fila.pack(fill="x")
                fila.bind("<Button-1>", lambda e, j=j: self._seleccionar(j))
        acciones = tk.Frame(self.marco_info, bg=tema.PANEL)
        acciones.pack(fill="x", pady=4)
        if self.sesion.activa:
            BotonAnimado(acciones, "⏭  Que siga esta", lambda: self._elegir_siguiente(i), alto=26).pack(side="left")
        else:
            BotonAnimado(acciones, "▶  Empezar con esta", lambda: self._empezar(desde_seleccion=True), alto=26,
                         estilo="acento").pack(side="left")

    def _seleccionar(self, indice):
        fila = self._filas.get(indice)
        if fila and self.tabla.exists(fila):
            if not self.tabla.parent(fila) and fila not in self.tabla.get_children():
                self.tabla.reattach(fila, "", 0)
            self.tabla.selection_set(fila)
            self.tabla.see(fila)

    # ---------- copiloto ----------

    def _elegir_siguiente(self, indice):
        if indice == self._ultimo_indice:
            return
        self._elegida = indice
        self.sesion.pedir(indice=indice)
        c = self.sesion.biblioteca[indice]
        self.etiqueta_voto.config(text=f"Preparando la mezcla con «{c['titulo']}»…")
        self._recos_mostradas = None  # se redibuja ya, con la elegida marcada
        self._copiloto_listo = None
        self._aviso_punto = indice    # el ★ recomendado se anuncia cuando el copiloto lo calcule
        self._actualizar_copiloto()

    def _anunciar_punto(self):
        """Cuando el copiloto termina de calcular para la canción elegida: dónde conviene cambiar."""
        indice = getattr(self, "_aviso_punto", None)
        listo = getattr(self, "_copiloto_listo", None)
        if indice is None or listo is None or listo[0] != indice:
            return
        self._aviso_punto = None
        c = self.sesion.biblioteca[indice]
        recomendado = next((p for p in listo[2] if p.get("recomendado")), None)
        if recomendado:
            self.etiqueta_voto.config(text=f"★ Con «{c['titulo']}» conviene cambiar en {_tiempo(recomendado['segundo'])}: "
                                           f"{recomendado['motivo'].split(': ', 1)[-1]}. Clic en ★ para usarlo.")
        elif self.sesion.activa:
            self.etiqueta_voto.config(text=f"«{c['titulo']}» entra al final de esta canción · "
                                           "para cambiar ahora, ⏭ Mezclar ya.")

    def _cambiar_en(self, segundo):
        if not self.sesion.activa:
            return
        self.sesion.pedir(indice=self._elegida, entrar_s=segundo)
        self.etiqueta_voto.config(text=f"✔ El cambio se hará en {_tiempo(segundo)} (inicio de frase más cercano).")

    def _limpiar_copiloto(self):
        for marco in (self.marco_recos, self.marco_puntos):
            for hijo in marco.winfo_children():
                hijo.destroy()
        self._recos_mostradas = self._puntos_mostrados = None
        self._elegida = None
        self._puntos_actuales = []
        self._copiloto_listo = None

    def _actualizar_copiloto(self):
        """Pide al copiloto sus recomendaciones y puntos EN OTRO HILO (calcular los puntos puede
        tardar más de medio segundo: frecuencias, energía, letra) y dibuja lo último que calculó."""
        if not self.sesion.activa:
            if self._recos_mostradas is not None:
                self._limpiar_copiloto()
            return
        apurado = getattr(self, "_copiloto_listo", None) is None   # recién elegida: ya mismo
        if not getattr(self, "_calculando", False) and (apurado or time.time() - getattr(self, "_ultimo_calculo", 0) > 2.0):
            self._calculando = True
            self._ultimo_calculo = time.time()
            elegida = self._elegida

            def calcular():
                try:
                    recos = self.sesion.recomendar(6)
                    destino = elegida if elegida is not None else (recos[0]["indice"] if recos else None)
                    self._copiloto_listo = (elegida, recos, self.sesion.puntos_de_cambio(destino))
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    self._calculando = False
            threading.Thread(target=calcular, daemon=True).start()
        listo = getattr(self, "_copiloto_listo", None)
        if listo is None:
            return
        elegida_calculo, recos, puntos = listo
        if elegida_calculo != self._elegida:
            return   # se calculó para otra elección: llega la nueva en el próximo refresco
        self._mostrar_copiloto(recos, puntos)

    def _mostrar_copiloto(self, recos, puntos):
        clave = [(r["indice"], tuple(r["razones"])) for r in recos] + [self._elegida]
        if clave != self._recos_mostradas:
            self._recos_mostradas = clave
            for hijo in self.marco_recos.winfo_children():
                hijo.destroy()
            for r in recos:
                c = self.sesion.biblioteca[r["indice"]]
                elegida = r["indice"] == self._elegida
                fondo = COLOR_B if elegida else tema.PANEL_2
                fila = tk.Frame(self.marco_recos, bg=fondo, cursor="hand2")
                fila.pack(fill="x", pady=1)
                cabeza = f"{c['titulo'][:46]}"
                detalle = " · ".join(x for x in (c.get("artista"), f"{c['bpm']:.0f} BPM" if c.get("bpm") else None,
                                                 None if c.get("version") == "Original" else c.get("version")) if x)
                nombre = _etiqueta(fila, cabeza, NEGRO if elegida else tema.TEXTO, 9, "bold", anchor="w")
                nombre.pack(fill="x", padx=6, pady=(3, 0))
                sub = _etiqueta(fila, detalle, NEGRO if elegida else COLOR_B, 8, anchor="w")
                sub.pack(fill="x", padx=6)
                razones = _etiqueta(fila, " · ".join(r["razones"][:3]), NEGRO if elegida else tema.TEXTO_SUAVE, 8,
                                    anchor="w", justify="left", wraplength=335)
                razones.pack(fill="x", padx=6, pady=(0, 3))
                for w in (fila, nombre, sub, razones):
                    w.bind("<Button-1>", lambda e, i=r["indice"]: self._elegir_siguiente(i))
        self._puntos_actuales = puntos
        clave_p = [(int(p["segundo"]), p["motivo"]) for p in puntos]
        if clave_p != self._puntos_mostrados:
            self._puntos_mostrados = clave_p
            for hijo in self.marco_puntos.winfo_children():
                hijo.destroy()
            if not puntos:
                _etiqueta(self.marco_puntos, "Ya no hay tiempo de preparar otro punto: cambia al final.",
                          tema.TEXTO_SUAVE, 8, anchor="w").pack(fill="x")
            for p in puntos:
                rec = p.get("recomendado")
                fondo = "#ffd54a" if rec else tema.PANEL_2
                fila = tk.Frame(self.marco_puntos, bg=fondo, cursor="hand2")
                fila.pack(fill="x", pady=1)
                hora = _etiqueta(fila, _tiempo(p["segundo"]), NEGRO if rec else COLOR_A, 10, "bold",
                                 fuente="Consolas", width=6, anchor="w")
                hora.pack(side="left", padx=(6, 2), pady=3)
                motivo = _etiqueta(fila, p["motivo"], NEGRO if rec else tema.TEXTO, 8, "bold" if rec else "normal",
                                   anchor="w", justify="left", wraplength=270)
                motivo.pack(side="left", fill="x", expand=True, pady=3)
                for w in (fila, hora, motivo):
                    w.bind("<Button-1>", lambda e, s=p["segundo"]: self._cambiar_en(s))

    # ---------- biblioteca ----------

    def _elegir_carpeta(self):
        carpeta = filedialog.askdirectory(title="Carpeta o USB con música")
        if carpeta:
            self.abrir_carpeta(carpeta)

    def abrir_carpeta(self, carpeta):
        self.sesion.detener()
        cantidad = self.sesion.cargar_carpeta(carpeta)
        self.tabla.delete(*self.tabla.get_children())
        self._filas = {}
        for i, cancion in enumerate(self.sesion.biblioteca):
            self._filas[i] = self.tabla.insert("", "end", values=self._valores(cancion))
        generos = self.sesion.generos()
        self._valores_mostrados = {}
        self._armar_generos()
        self._armar_arbol()
        self._filtro = ("todo", None)
        self._reiniciar_plan()
        self._registrar_log(f"DJ: carpeta {carpeta} ({cantidad} canciones, géneros: {', '.join(generos) or '—'})")
        self._actualizar_biblioteca()
        self._buscar()
        if cantidad == 0:
            messagebox.showinfo("Modo DJ", "No se encontraron archivos de audio en esa carpeta.")

    def _valores(self, cancion, indice=None):
        version = cancion.get("version") or ""
        dur = cancion.get("dur")
        base = (cancion["titulo"], cancion["artista"] or "", "" if version == "Original" else version,
                cancion["genero"])
        if cancion["error"]:
            return base + ("—", "no sirve", "", "✖")
        if cancion["bpm"] is None:
            return base + ("…", "…", _tiempo(dur) if dur else "", "…")
        estado = "✔" if cancion.get("instrumentos") is not None else "·"
        return base + (f"{cancion['bpm']:.0f}", cancion["camelot"] or "", _tiempo(dur) if dur else "", estado)

    # ---------- plan de la sesión ----------

    def _mostrar_plan(self):
        if len(self.sesion.plan) > 1 or self.sesion.plan[0]["genero"] is not None:
            self.etiqueta_plan.config(text="Plan: " + self.sesion.describir_plan())
        else:
            self.etiqueta_plan.config(text="")

    def _reiniciar_plan(self):
        self.sesion.plan = [{"genero": None, "limite": None}]
        self._plan_inicial = True
        self._mostrar_plan()

    # ---------- géneros: familias y subgéneros detectados en el USB ----------

    MINIMO_PARA_EMPEZAR = 6  # canciones preparadas del género para arrancar sin esperar al resto

    def _armar_generos(self):
        for fila in (self.fila_familias, self.fila_sub):
            for hijo in fila.winfo_children():
                hijo.destroy()
        BotonAnimado(self.fila_familias, "🎉  Todo variado", lambda: self._fiesta(None), estilo="acento", alto=36,
                     ayuda="La IA mezcla de todo y cambia de género cada tanto").pack(side="left")
        for familia, subs in self.sesion.generos_por_familia().items():
            total = sum(subs.values())
            BotonAnimado(self.fila_familias, f"{familia}  {total}", lambda f=familia: self._clic_familia(f), alto=36,
                         ayuda=f"{total} canciones · " + ", ".join(
                             (g.split(' · ', 1)[1] if ' · ' in g else g) for g in subs)).pack(side="left")
        self.after(50, lambda: self._acomodar(self.fila_familias))

    def _clic_familia(self, familia):
        """Un clic: suena toda la familia (antiguo, retro, actual... se mezclan entre sí) y debajo
        aparecen sus subgéneros por si quieres uno solo."""
        self._mostrar_subgeneros(familia)
        self._fiesta(familia)

    def _mostrar_subgeneros(self, familia):
        for hijo in self.fila_sub.winfo_children():
            hijo.destroy()
        subs = self.sesion.generos_por_familia().get(familia, {})
        if len(subs) <= 1:
            return
        _etiqueta(self.fila_sub, f"{familia}:", tema.TEXTO_SUAVE, 8).pack(side="left")
        for genero, n in subs.items():
            nombre = genero.split(" · ", 1)[1] if " · " in genero else genero
            BotonAnimado(self.fila_sub, f"{nombre} {n}", lambda g=genero: self._fiesta(g), alto=26, estilo="suave",
                         ayuda=f"Solo {genero}").pack(side="left")
        self.after(50, lambda: self._acomodar(self.fila_sub))

    def _acomodar(self, marco):
        """Los botones bajan a otra fila si no caben."""
        botones = marco.winfo_children()
        ancho = max(marco.winfo_width(), 300)
        x = fila = 0
        for b in botones:
            b.pack_forget()
        for b in botones:
            w = b.winfo_reqwidth() + 6
            if x and x + w > ancho:
                fila, x = fila + 1, 0
            b.grid(row=fila, column=0, sticky="w", padx=(x, 0), pady=2)
            x += w

    def _fiesta(self, genero):
        """Un clic y suena: la IA mezcla ese género (o variado). Con «Armar plan» se suma al plan."""
        if not self.sesion.biblioteca:
            messagebox.showinfo("Modo DJ", "Conecta un USB con música o elige una carpeta.")
            return
        bloque = {"genero": genero, "limite": DURACIONES[self.var_duracion.get()]}
        if self.var_agregar.get() and self.sesion.activa:
            if self._plan_inicial:
                self.sesion.plan = [bloque]
                self._plan_inicial = False
            else:
                self.sesion.plan.append(bloque)
            self._mostrar_plan()
            self.etiqueta_voto.config(text=f"Agregado al plan: {genero or 'Variado'}")
            return
        self.sesion.detener()
        self.sesion.genero_prioridad = genero          # se prepara primero lo que se va a escuchar
        self.sesion.plan = [bloque]
        self._plan_inicial = genero is None
        self._mostrar_plan()
        self.tabla.selection_remove(*self.tabla.selection())
        self._fiesta_pendiente = genero if genero is not None else VARIADO
        self._intentar_fiesta()

    def _intentar_fiesta(self):
        if self._fiesta_pendiente is None:
            return
        genero = None if self._fiesta_pendiente == VARIADO else self._fiesta_pendiente
        total = (len(self.sesion.biblioteca) if genero is None else
                 sum(1 for c in self.sesion.biblioteca if dj_sesion._del_genero(c, genero)))
        if self.sesion.listas_del_genero(genero) >= min(self.MINIMO_PARA_EMPEZAR, max(total, 1)):
            self._fiesta_pendiente = None
            self._empezar()

    def _mostrar_preparacion(self):
        total = len(self.sesion.biblioteca)
        if not total:
            return
        hechas = self.sesion.preparadas()
        equipo = self.sesion.equipo
        modo = "mezclas con IA" if equipo.get("separar_con_ia", True) else "mezclas por ecualizador"
        if hechas >= total:
            texto = f"✔ {self.sesion.analizadas()} canciones listas · {modo}"
            prof = self.sesion.profunda
            if prof and prof["hechas"] < prof["total"]:
                texto += (f" · instrumentos {100 * prof['hechas'] // prof['total']} %"
                          + (" (en pausa mientras suena)" if self.sesion.activa else ""))
        else:
            falta = self.sesion.segundos_restantes()
            estimado = f" · quedan ~{max(1, round(falta / 60))} min" if falta else ""
            texto = f"Preparando tu música… {100 * hechas // total} %{estimado}"
        if self._fiesta_pendiente is not None:
            texto = f"Preparando {self._fiesta_pendiente}: empieza en cuanto haya canciones listas…  " + texto
        if self.etiqueta_preparacion.cget("text") != texto:
            self.etiqueta_preparacion.config(text=texto)

    # ---------- estilo aprendido ----------

    def _mostrar_perfil(self, perfil):
        self._perfil = perfil if perfil and perfil.get("resumen") else None
        if self._perfil is None:
            self.etiqueta_estilo.config(text="Todavía no se aprendió ningún estilo." if perfil is None
                                        else "En esa mezcla no se detectaron cambios de canción.")
            self.check_estilo.state(["disabled"])
            self.var_estilo.set(False)
        else:
            self.etiqueta_estilo.config(text=f"«{perfil['nombre']}»\n{dj_aprender.describir(perfil)}")
            self.check_estilo.state(["!disabled"])
        self._aplicar_estilo()

    def _aplicar_estilo(self):
        self.sesion.estilo = self._perfil["resumen"] if self._perfil and self.var_estilo.get() else None

    def _aprender(self):
        ruta = filedialog.askopenfilename(title="Mezcla de un DJ (audio o video)", filetypes=[
            ("Audio y video", "*.mp3 *.wav *.m4a *.flac *.ogg *.aac *.mp4 *.mkv *.mov *.webm"),
            ("Todos los archivos", "*.*")])
        if ruta:
            self.aprender_de(ruta)

    def aprender_de(self, ruta):
        self.boton_aprender.habilitar(False)
        self.etiqueta_estilo.config(text="Analizando la mezcla...")

        def avance(fraccion, texto):
            try:
                self.after(0, lambda: self.etiqueta_estilo.config(text=f"{texto} {fraccion * 100:.0f}%"))
            except RuntimeError:
                pass

        def trabajo():
            try:
                perfil = dj_aprender.analizar_mezcla(ruta, al_avanzar=avance)
                dj_aprender.guardar(perfil)
                fin = lambda: self._aprendido(perfil, None)
            except Exception as error:
                mensaje = str(error)
                fin = lambda: self._aprendido(None, mensaje)
            try:
                self.after(0, fin)
            except RuntimeError:
                pass

        threading.Thread(target=trabajo, daemon=True).start()

    def _aprendido(self, perfil, error):
        self.boton_aprender.habilitar(True)
        if error:
            self.etiqueta_estilo.config(text="")
            messagebox.showerror("Aprender de una mezcla", error)
            return
        self.var_estilo.set(bool(perfil.get("resumen")))
        self._mostrar_perfil(perfil)
        self._registrar_log(f"DJ: estilo aprendido de «{perfil['nombre']}»: {perfil.get('resumen')}")

    # ---------- USB ----------

    def _buscar_usb(self):
        """Al conectar un USB, si no hay música cargada, se carga y se prepara solo."""
        unidad = unidad_extraible()
        if unidad != self._unidad_usb:
            self._unidad_usb = unidad
            if unidad and not self.sesion.biblioteca and not self.sesion.activa:
                self.abrir_carpeta(unidad)  # el usuario no tiene que hacer nada

    def _actualizar_biblioteca(self):
        biblioteca = self.sesion.biblioteca
        siguiente = getattr(self, "_indice_siguiente", None)
        for i, fila in self._filas.items():
            if i >= len(biblioteca):
                continue
            cancion = biblioteca[i]
            etiquetas = (("error",) if cancion["error"] else ("sonando",) if i == self._ultimo_indice else
                         ("siguiente",) if i == siguiente else ("sono",) if i in self.sesion._sonadas else ())
            clave = (tuple(self._valores(cancion)), etiquetas)
            if self._valores_mostrados.get(i) != clave and self.tabla.exists(fila):
                self.tabla.item(fila, values=clave[0], tags=etiquetas)
                self._valores_mostrados[i] = clave

    # ---------- controles ----------

    def _empezar(self, desde_seleccion=False):
        if not self.sesion.biblioteca:
            messagebox.showinfo("Modo DJ", "Primero elige una carpeta o un USB con música.")
            return
        indice = self._seleccionada()
        if indice is None and desde_seleccion:
            return
        self._antes_de_sonar()
        try:
            self.sesion.empezar(indice)
        except RuntimeError as error:
            messagebox.showerror("Modo DJ", str(error))
            return
        self.etiqueta_voto.config(text="")

    def _detener(self):
        self.sesion.detener()

    def _mezclar_ya(self):
        if not self.sesion.activa:
            return
        self._mezclando = True
        self.boton_mezclar.habilitar(False)
        self.etiqueta_voto.config(text="Cambiando en el próximo compás…")
        elegida = self._elegida

        def trabajo():
            try:
                titulo = self.sesion.mezclar_ahora(elegida)
            except Exception as error:  # noqa: BLE001
                titulo, elegida_error = None, str(error)
            else:
                elegida_error = None
            # la pantalla lo muestra en su próximo refresco (Tkinter no se toca desde otro hilo)
            self._resultado_ya = (f"⏭ Entra «{titulo}»" if titulo else
                                  f"No se pudo mezclar ahora{': ' + elegida_error if elegida_error else ''}.")
            self._mezclando = False

        threading.Thread(target=trabajo, daemon=True).start()

    def _abrir_mixes(self):
        import dj_ui_mix
        ventana = getattr(self, "_ventana_mixes", None)
        if ventana is not None and ventana.winfo_exists():
            ventana.lift()
            return
        self._ventana_mixes = dj_ui_mix.VentanaMixes(self, self.sesion, self._registrar_log)

    def _votar(self, voto):
        cual = self.sesion.calificar(voto)
        if cual is None:
            self.etiqueta_voto.config(text="Todavía no sonó ninguna mezcla nueva para calificar.")
            return
        self.etiqueta_voto.config(text=f"{'👍' if voto > 0 else '👎'} Guardado: {cual}")
        self._registrar_log(f"DJ: voto {voto:+d} para {cual}")

    def detener(self):
        """Para la sesión (al cerrar la app)."""
        self.sesion.detener()

    # ---------- avisos desde los hilos de fondo ----------

    def _evento_de_fondo(self, tipo, texto):
        if tipo == "recomendaciones":  # empezó otra canción: el copiloto recomienda de nuevo
            try:
                self.after(0, self._limpiar_copiloto)
                self.after(50, self._actualizar_copiloto)
            except RuntimeError:
                pass
        if tipo in ("error", "aviso"):
            try:
                self.after(0, lambda: self._mostrar_aviso(tipo, texto))
            except RuntimeError:
                pass  # la ventana se está cerrando

    def _mostrar_aviso(self, tipo, texto):
        self._registrar_log(f"DJ {tipo}: {texto}")
        if tipo == "error":
            messagebox.showerror("Modo DJ", texto)
        else:
            self.etiqueta_voto.config(text=texto)

    # ---------- refresco ----------

    def _dibujar_cruce(self, fraccion, color_a=COLOR_A, color_b=COLOR_B):
        """El crossfader: dónde va la mezcla entre A (izquierda) y B (derecha)."""
        c = self.cruce
        c.delete("all")
        w, h = max(c.winfo_width(), 50), 26
        c.create_rectangle(0, h / 2 - 3, w, h / 2 + 3, fill=NEGRO, outline=tema.BORDE)
        c.create_rectangle(0, h / 2 - 3, w * (1 - fraccion), h / 2 + 3, fill=color_a, outline="")
        c.create_rectangle(w * (1 - fraccion), h / 2 - 3, w, h / 2 + 3, fill=color_b, outline="") if fraccion else None
        x = 8 + (w - 16) * fraccion
        c.create_rectangle(x - 8, 1, x + 8, h - 1, fill=tema.TEXTO, outline=NEGRO)
        c.create_text(4, h / 2, text="A", anchor="w", fill=NEGRO if fraccion < 0.1 else tema.TEXTO,
                      font=("TkDefaultFont", 7, "bold"))
        c.create_text(w - 4, h / 2, text="B", anchor="e", fill=tema.TEXTO, font=("TkDefaultFont", 7, "bold"))

    def _tick(self):
        if not self.winfo_exists():
            return
        e = self.sesion.estado()
        b = self.sesion.biblioteca
        self._indice_siguiente = e.get("indice_siguiente") if e.get("sonando") else None
        if e["sonando"]:
            es_mezcla = e["tipo"] == "mezcla"
            indice = e["indice"]
            if es_mezcla:
                # durante la mezcla: A es la que se va, B la que entra (el tramo lleva el índice de B)
                fr = e["pos_s"] / max(e["total_s"], 1e-6)
                self._dibujar_cruce(fr)
                self.etiqueta_receta.config(text=f"🎛  {e['receta']}")
                self.deck_b.mostrar(b[indice], _tiempo(e["total_s"] - e["pos_s"]), "MEZCLANDO")
                self.deck_b.onda.posicion(None)
                self.deck_a.tiempo.config(text=_tiempo(e["total_s"] - e["pos_s"]))
            else:
                if indice != self._ultimo_indice:
                    self._ultimo_indice = indice
                    self._limpiar_copiloto()   # otra canción: lo elegido para la anterior ya no vale
                    self._actualizar_copiloto()
                    self._seleccionar(indice)
                    self.deck_a.onda.poner(indice, self.sesion.audio_en_memoria(indice), e["total_s"])
                falta = e["fin_s"] - e["pos_s"]
                self.deck_a.mostrar(b[indice], _tiempo(e["total_s"] - e["pos_s"]),
                                    f"QUEDA · mezcla en {_tiempo(falta)}" if e["mezcla_lista"] else "QUEDA")
                self.deck_a.onda.posicion(e["pos_s"], e.get("mezcla_desde_s"), self._puntos_actuales)
                self._dibujar_cruce(0.0)
                self.etiqueta_receta.config(text="sonando A · la IA prepara la siguiente")
                sig = self._indice_siguiente
                if sig is not None and sig < len(b):
                    self.deck_b.mostrar(b[sig], _tiempo(falta) if e["mezcla_lista"] else "",
                                        "ENTRA EN" if e["mezcla_lista"] else "")
                    audio_b = self.sesion.audio_en_memoria(sig)   # si se carga después, se dibuja entonces
                    self.deck_b.onda.poner(sig, audio_b, len(audio_b) / dj_sesion.SR if audio_b is not None
                                           else (b[sig].get("dur") or 180.0))
                    self.deck_b.onda.posicion(None)
                else:
                    self.deck_b.mostrar(None)
                    self.deck_b.onda.limpiar()
            self.medidor.actualizar(*self.sesion.nivel)
            self.boton_mezclar.habilitar(not getattr(self, "_mezclando", False))
            self.boton_preescucha.habilitar(bool(e["mezcla_lista"]) and self.sesion.salida_auriculares is not None)
        else:
            self.boton_preescucha.habilitar(False)
            if self._ultimo_indice is not None:
                self._ultimo_indice = None
                self.deck_a.onda.limpiar()
                self.deck_b.onda.limpiar()
            self.deck_a.mostrar(None)
            self.deck_b.mostrar(None)
            self._dibujar_cruce(0.0)
            self.etiqueta_receta.config(text="elige un género arriba y la IA empieza")
            self.medidor.actualizar(0.0, 0.0)
            self.boton_mezclar.habilitar(False)
        self.etiqueta_mensaje.config(text=e.get("mensaje") or "")
        self.boton_bien.habilitar(bool(e.get("puede_votar")))
        self.boton_mal.habilitar(bool(e.get("puede_votar")))
        resultado, self._resultado_ya = getattr(self, "_resultado_ya", None), None
        if resultado:
            self.etiqueta_voto.config(text=resultado)
        self._cuadros = getattr(self, "_cuadros", 0) + 1
        if self._cuadros % 10 == 1:  # una vez por segundo: tabla, preparación, reloj y ¿ya puede empezar?
            self._actualizar_biblioteca()
            self._mostrar_preparacion()
            self._intentar_fiesta()
            self.reloj.config(text=time.strftime("%H:%M:%S"))
            if self.sesion.activa and not self.sesion.salida_viva():
                # el parlante (Bluetooth) se desconectó: la música sigue por la salida del sistema
                self.sesion.cambiar_salida(None)
                self._llenar_salidas()
                self.etiqueta_voto.config(text="⚠ Se perdió el parlante: sigue sonando por la salida del sistema.")
            try:
                import psutil
                self.cpu.config(text=f"CPU {psutil.cpu_percent():.0f} %")
            except Exception:  # noqa: BLE001
                pass
        if self._cuadros % 5 == 3:  # cada 0,5 s: dibuja lo que el copiloto ya calculó (en otro hilo)
            self._actualizar_copiloto()
            self._anunciar_punto()
        if self._cuadros % 30 == 1:  # cada 3 s: ¿se conectó o se sacó un USB?
            self._buscar_usb()
        self.after(MS_CUADRO, self._tick)
