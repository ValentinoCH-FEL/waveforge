"""Ventana «Mixes para revisar»: crear mixes de 20-30 min, escucharlos y votar cada cambio.

Los votos (👍, o 👎 con su motivo) van a dj_gusto, que cambia lo que el DJ hace la próxima vez.
"""
import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import dj_analisis
import dj_gusto
import dj_mix
import tema
from dj_analisis import SR
from widgets import BotonAnimado

try:
    import sounddevice as sd
except Exception:  # noqa: BLE001
    sd = None


def _mmss(segundos):
    m, s = divmod(int(max(0, segundos)), 60)
    return f"{m:02d}:{s:02d}"


class VentanaMixes(tk.Toplevel):
    def __init__(self, padre, sesion, registrar_log=lambda t: None):
        super().__init__(padre)
        self.title("Mixes para revisar")
        self.configure(bg=tema.FONDO)
        self.geometry("1100x640")
        self.sesion = sesion
        self._log = registrar_log
        self.carpeta = dj_mix.carpeta_por_defecto()
        self._mixes = []            # [(ruta json, datos)]
        self._actual = None         # índice en self._mixes
        self._audio = {}            # ruta mp3 -> audio (se decodifica al escuchar)
        self._sonando = None        # (inicio en el mix, time.time() al empezar)
        self._creando = None        # threading.Event para cancelar
        self._avance = None         # texto de avance (lo pone el hilo, lo muestra _tick)
        self._construir()
        self._cargar_lista()
        self.protocol("WM_DELETE_WINDOW", self._cerrar)
        self._tick()

    # ---------- armado ----------

    def _construir(self):
        arriba = tk.Frame(self, bg=tema.PANEL)
        arriba.pack(fill="x")
        tk.Label(arriba, text="Crear un mix:", bg=tema.PANEL, fg=tema.TEXTO,
                 font=("TkDefaultFont", 9, "bold")).pack(side="left", padx=(10, 4), pady=8)
        self.var_minutos = tk.IntVar(value=25)
        ttk.Spinbox(arriba, from_=10, to=60, increment=5, width=4, textvariable=self.var_minutos).pack(side="left")
        tk.Label(arriba, text="min  ·  género", bg=tema.PANEL, fg=tema.TEXTO_SUAVE).pack(side="left", padx=4)
        familias = sorted(self.sesion.generos_por_familia()) if self.sesion.biblioteca else []
        self.var_genero = tk.StringVar(value="Todo variado")
        ttk.Combobox(arriba, textvariable=self.var_genero, values=["Todo variado"] + familias,
                     state="readonly", width=16).pack(side="left")
        self.boton_crear = BotonAnimado(arriba, "🎛  Crear mix", self._crear, alto=26,
                                        ayuda="El DJ arma un mix corrido igual que en vivo y lo guarda como MP3")
        self.boton_crear.pack(side="left", padx=8)
        self.etiqueta_avance = tk.Label(arriba, text="", bg=tema.PANEL, fg=tema.TEXTO_SUAVE, anchor="w")
        self.etiqueta_avance.pack(side="left", fill="x", expand=True)
        BotonAnimado(arriba, "📂 Carpeta…", self._cambiar_carpeta, alto=26, estilo="suave").pack(side="right", padx=8)

        cuerpo = tk.Frame(self, bg=tema.FONDO)
        cuerpo.pack(fill="both", expand=True, padx=8, pady=8)
        izquierda = tk.Frame(cuerpo, bg=tema.FONDO, width=300)
        izquierda.pack(side="left", fill="y")
        izquierda.pack_propagate(False)
        tk.Label(izquierda, text="MIXES", bg=tema.FONDO, fg=tema.AZUL, font=("TkDefaultFont", 8, "bold"),
                 anchor="w").pack(fill="x")
        self.lista = tk.Listbox(izquierda, bg=tema.PANEL, fg=tema.TEXTO, selectbackground=tema.AZUL,
                                highlightthickness=0, bd=0, activestyle="none")
        self.lista.pack(fill="both", expand=True)
        self.lista.bind("<<ListboxSelect>>", lambda e: self._elegir_mix())
        self.etiqueta_carpeta = tk.Label(izquierda, text="", bg=tema.FONDO, fg=tema.TEXTO_SUAVE,
                                         anchor="w", wraplength=290, justify="left", font=("TkDefaultFont", 8))
        self.etiqueta_carpeta.pack(fill="x", pady=(4, 0))

        derecha = tk.Frame(cuerpo, bg=tema.FONDO)
        derecha.pack(side="left", fill="both", expand=True, padx=(8, 0))
        tk.Label(derecha, text="CAMBIOS DEL MIX  (doble clic: escuchar ese cambio)", bg=tema.FONDO, fg=tema.AZUL,
                 font=("TkDefaultFont", 8, "bold"), anchor="w").pack(fill="x")
        columnas = [("n", "#", 30, "center"), ("t", "Minuto", 60, "center"), ("cambio", "Cambio", 420, "w"),
                    ("receta", "Cómo", 170, "w"), ("voto", "Tu voto", 190, "w")]
        marco = tk.Frame(derecha, bg=tema.FONDO)
        marco.pack(fill="both", expand=True)
        self.tabla = ttk.Treeview(marco, columns=[c[0] for c in columnas], show="headings", selectmode="browse")
        for c, texto, ancho, ancla in columnas:
            self.tabla.heading(c, text=texto)
            self.tabla.column(c, width=ancho, anchor=ancla, stretch=c == "cambio")
        desliz = ttk.Scrollbar(marco, orient="vertical", command=self.tabla.yview)
        self.tabla.configure(yscrollcommand=desliz.set)
        desliz.pack(side="right", fill="y")
        self.tabla.pack(side="left", fill="both", expand=True)
        self.tabla.tag_configure("bien", foreground="#5fd38d")
        self.tabla.tag_configure("mal", foreground=tema.ERROR)
        self.tabla.bind("<Double-Button-1>", lambda e: self._escuchar_cambio())

        escuchar = tk.Frame(derecha, bg=tema.FONDO)
        escuchar.pack(fill="x", pady=(6, 0))
        BotonAnimado(escuchar, "▶ Escuchar el cambio", self._escuchar_cambio, alto=28,
                     ayuda="Desde 20 s antes del cambio hasta 15 s después").pack(side="left")
        BotonAnimado(escuchar, "▶ Seguir desde aquí", self._escuchar_desde, alto=28, estilo="suave").pack(side="left", padx=6)
        BotonAnimado(escuchar, "■ Parar", self._parar, alto=28, estilo="suave").pack(side="left")
        self.etiqueta_tiempo = tk.Label(escuchar, text="", bg=tema.FONDO, fg=tema.TEXTO_SUAVE)
        self.etiqueta_tiempo.pack(side="left", padx=10)
        BotonAnimado(escuchar, "✔ Aprobar mix", self._aprobar, alto=28,
                     ayuda="Los cambios que no votaste cuentan como 👍").pack(side="right")
        BotonAnimado(escuchar, "Abrir MP3", self._abrir_mp3, alto=28, estilo="suave").pack(side="right", padx=6)

        votos = tk.Frame(derecha, bg=tema.FONDO)
        votos.pack(fill="x", pady=(6, 0))
        tk.Label(votos, text="Este cambio:", bg=tema.FONDO, fg=tema.TEXTO).pack(side="left", padx=(0, 6))
        for clave, texto in dj_gusto.MOTIVOS.items():
            BotonAnimado(votos, texto, lambda c=clave: self._votar(c), alto=28,
                         estilo="normal" if clave == "bien" else "suave").pack(side="left", padx=2)
        self.etiqueta_gusto = tk.Label(self, text="", bg=tema.FONDO, fg=tema.TEXTO_SUAVE, anchor="w")
        self.etiqueta_gusto.pack(fill="x", padx=10, pady=(0, 8))

    # ---------- lista de mixes ----------

    def _texto_mix(self, d):
        cambios = d.get("cambios", [])
        votados = sum(1 for c in cambios if c.get("motivo"))
        marca = "✔ " if d.get("aprobado") else ("• " if votados < len(cambios) else "")
        return (f"{marca}{d['nombre'][4:]} · {d.get('minutos', 0):.0f} min · "
                f"{d.get('genero', '')} · {votados}/{len(cambios)} votados")

    def _cargar_lista(self, elegir=None):
        self._mixes = dj_mix.listar(self.carpeta)
        self.lista.delete(0, "end")
        for _ruta, d in self._mixes:
            self.lista.insert("end", self._texto_mix(d))
        self.etiqueta_carpeta.config(text=f"Carpeta: {self.carpeta}")
        self.etiqueta_gusto.config(text="Lo aprendido de tus votos: " + dj_gusto.resumen())
        k = 0 if elegir is None else next((i for i, (r, _d) in enumerate(self._mixes) if r == elegir), 0)
        if self._mixes:
            self.lista.selection_set(k)
            self._elegir_mix()
        else:
            self.tabla.delete(*self.tabla.get_children())

    def _elegir_mix(self):
        sel = self.lista.curselection()
        if not sel:
            return
        self._actual = sel[0]
        self._llenar_tabla()

    def _llenar_tabla(self, seleccionar=None):
        self.tabla.delete(*self.tabla.get_children())
        if self._actual is None or self._actual >= len(self._mixes):
            return
        for c in self._mixes[self._actual][1]["cambios"]:
            motivo = c.get("motivo")
            self.tabla.insert("", "end", iid=str(c["n"]), tags=(("bien" if motivo == "bien" else "mal") if motivo else (),),
                              values=(c["n"], _mmss(c["t"]), f"{c['a']}  →  {c['b']}   (sonó {_mmss(c.get('a_sono_s', 0))})",
                                      c.get("receta") or "", dj_gusto.MOTIVOS.get(motivo, "")))
        if seleccionar is not None and self.tabla.exists(str(seleccionar)):
            self.tabla.selection_set(str(seleccionar))
            self.tabla.see(str(seleccionar))

    def _cambio_elegido(self):
        sel = self.tabla.selection()
        if not sel or self._actual is None:
            return None
        n = int(sel[0])
        return next((c for c in self._mixes[self._actual][1]["cambios"] if c["n"] == n), None)

    # ---------- votos ----------

    def _votar(self, motivo):
        cambio = self._cambio_elegido()
        if cambio is None:
            self.etiqueta_avance.config(text="Elige un cambio de la lista para votarlo.")
            return
        ruta, datos = self._mixes[self._actual]
        dj_gusto.votar(datos["nombre"], cambio, motivo)
        cambio["voto"], cambio["motivo"] = (1 if motivo == "bien" else -1), motivo
        dj_mix.guardar(ruta, datos)
        self._log(f"DJ: voto de mix «{dj_gusto.MOTIVOS[motivo]}» para {cambio['a']} → {cambio['b']}")
        siguiente = next((c["n"] for c in datos["cambios"] if c["n"] > cambio["n"] and not c.get("motivo")), cambio["n"])
        self._llenar_tabla(seleccionar=siguiente)
        self._refrescar_fila_lista()

    def _aprobar(self):
        if self._actual is None:
            return
        ruta, datos = self._mixes[self._actual]
        for c in datos["cambios"]:
            if not c.get("motivo"):
                dj_gusto.votar(datos["nombre"], c, "bien")
                c["voto"], c["motivo"] = 1, "bien"
        datos["aprobado"] = True
        dj_mix.guardar(ruta, datos)
        self._log(f"DJ: mix aprobado {datos['nombre']}")
        self._cargar_lista(elegir=ruta)

    def _refrescar_fila_lista(self):
        """Actualiza el texto del mix elegido (votados, aprobado) sin perder la selección de la tabla."""
        k = self._actual
        self.lista.delete(k)
        self.lista.insert(k, self._texto_mix(self._mixes[k][1]))
        self.lista.selection_set(k)
        self.etiqueta_gusto.config(text="Lo aprendido de tus votos: " + dj_gusto.resumen())

    # ---------- escuchar ----------

    def _audio_del_mix(self):
        ruta, datos = self._mixes[self._actual]
        mp3 = os.path.join(os.path.dirname(ruta), datos["mp3"])
        if mp3 not in self._audio:
            self.etiqueta_tiempo.config(text="Cargando el mix…")
            self.update_idletasks()
            self._audio = {mp3: dj_analisis.decodificar(mp3)}   # uno a la vez en memoria
        return self._audio[mp3]

    def _tocar(self, desde_s, hasta_s=None):
        if sd is None or self._actual is None:
            return
        audio = self._audio_del_mix()
        a = int(max(0.0, desde_s) * SR)
        b = len(audio) if hasta_s is None else min(len(audio), int(hasta_s * SR))
        sd.stop()
        sd.play(audio[a:b], SR, device=self.sesion.salida_auriculares or self.sesion.salida_publico)
        self._sonando = (a / SR, time.time(), b / SR)

    def _escuchar_cambio(self):
        cambio = self._cambio_elegido()
        if cambio is not None:
            self._tocar(cambio["t"] - 20.0, cambio["t"] + cambio["duracion"] + 15.0)

    def _escuchar_desde(self):
        cambio = self._cambio_elegido()
        self._tocar(cambio["t"] - 20.0 if cambio else 0.0)

    def _parar(self):
        if sd is not None:
            sd.stop()
        self._sonando = None

    def _abrir_mp3(self):
        if self._actual is None:
            return
        ruta, datos = self._mixes[self._actual]
        try:
            os.startfile(os.path.join(os.path.dirname(ruta), datos["mp3"]))   # noqa: S606 (Windows)
        except (OSError, AttributeError) as error:
            messagebox.showerror("Abrir MP3", str(error), parent=self)

    # ---------- crear ----------

    def _cambiar_carpeta(self):
        carpeta = filedialog.askdirectory(parent=self, initialdir=self.carpeta, title="Carpeta de los mixes")
        if carpeta:
            self.carpeta = carpeta
            dj_mix.guardar_carpeta(carpeta)
            self._cargar_lista()

    def _crear(self):
        if self._creando is not None:   # segundo clic: cancelar
            self._creando.set()
            self._avance = "Cancelando…"
            return
        if not self.sesion.biblioteca or not self.sesion.analizadas():
            messagebox.showinfo("Crear mix", "Primero carga la música (USB o carpeta) y espera que se analice.",
                                parent=self)
            return
        genero = self.var_genero.get()
        genero = None if genero == "Todo variado" else genero
        minutos = max(5, int(self.var_minutos.get() or 25))
        self._creando = threading.Event()
        self._avance = "Empezando… (tarda unos minutos; puedes seguir usando el programa)"

        def avance(fraccion, texto):
            self._avance = f"{100 * fraccion:.0f} %  ·  {texto}"

        def trabajo(parar=self._creando):
            try:
                ruta = dj_mix.generar(self.sesion, minutos=minutos, genero=genero, carpeta=self.carpeta,
                                      al_avance=avance, parar=parar)
            except Exception as error:  # noqa: BLE001
                self._avance, self._hecho = f"No se pudo crear el mix: {error}", None
            else:
                self._hecho = ruta
            self._creando = None

        self._hecho = None
        threading.Thread(target=trabajo, daemon=True).start()

    # ---------- refresco ----------

    def _tick(self):
        if not self.winfo_exists():
            return
        if self._avance is not None:
            self.etiqueta_avance.config(text=self._avance)
            self.boton_crear.texto = "✖  Cancelar" if self._creando is not None else "🎛  Crear mix"
            self.boton_crear._dibujar()
        if getattr(self, "_hecho", None):
            ruta, self._hecho = self._hecho, None
            self._cargar_lista(elegir=ruta)
        if self._sonando is not None:
            desde, t0, hasta = self._sonando
            pos = desde + time.time() - t0
            if pos >= hasta:
                self._sonando = None
                self.etiqueta_tiempo.config(text="")
            else:
                self.etiqueta_tiempo.config(text=f"▶ {_mmss(pos)}")
        self.after(300, self._tick)

    def _cerrar(self):
        self._parar()
        self.destroy()
