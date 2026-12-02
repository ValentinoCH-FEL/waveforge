"""
dj_sesion.py — la sesión del DJ: suena sin parar y prepara cada mezcla mientras tanto. Sin Tkinter.

  - Biblioteca: las canciones de una carpeta o USB, analizadas de a poco en segundo plano
    (BPM y tonalidad; cada una se analiza una sola vez, queda guardado).
  - Mientras suena A, un hilo elige la siguiente (tempo parecido, tonalidad compatible, algo
    de azar), la carga, y arma la transición con dj_motor. En memoria hay como mucho dos
    canciones: cuando A termina de sonar se descarta.
  - Cada transición queda registrada con tu voto (👍/👎) en ~/.waveforge/dj_transiciones.jsonl.
    Las recetas con más 👍 se eligen más seguido, y ese archivo es la base para entrenar
    después un modelo con tu gusto.
"""

import json
import os
import threading
import time

import numpy as np

import dj_analisis
import dj_equipo
import dj_juez
import dj_letra
import dj_motor
import dj_versiones
from dj_analisis import SR

try:
    import sounddevice as sd
except Exception:  # sin salida de audio: la interfaz avisa
    sd = None

RUTA_VOTOS = os.path.join(dj_analisis.CARPETA_DATOS, "dj_transiciones.jsonl")


def pesos_recetas():
    """Peso de cada receta según tus votos: (👍 + 1) / (votos + 2). Sin votos, todas pesan igual."""
    cuenta = {}
    try:
        with open(RUTA_VOTOS, encoding="utf-8") as f:
            for linea in f:
                try:
                    r = json.loads(linea)
                except ValueError:
                    continue
                buenas, total = cuenta.get(r.get("receta"), (0, 0))
                cuenta[r.get("receta")] = (buenas + (1 if r.get("voto", 0) > 0 else 0), total + 1)
    except OSError:
        pass
    return {receta: (buenas + 1) / (total + 2) for receta, (buenas, total) in cuenta.items()}


def registrar_error(donde, detalle):
    try:
        os.makedirs(dj_analisis.CARPETA_DATOS, exist_ok=True)
        with open(os.path.join(dj_analisis.CARPETA_DATOS, "errores.log"), "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} · {donde}" + chr(10) + detalle + chr(10))
    except OSError:
        pass


_RUTA_CREDITOS = os.path.join(os.path.expanduser("~"), ".waveforge", "dj_creditos.json")
_creditos = None


def _leer_creditos():
    """{ruta|largo: segundo donde empiezan los créditos (0 = no tiene)}."""
    global _creditos
    if _creditos is None:
        try:
            with open(_RUTA_CREDITOS, encoding="utf-8") as f:
                _creditos = json.load(f)
        except (OSError, ValueError):
            _creditos = {}
    return _creditos


def _guardar_creditos(datos):
    try:
        temporal = _RUTA_CREDITOS + ".tmp"
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        os.replace(temporal, _RUTA_CREDITOS)
    except OSError:
        pass


def _registrar_error(texto):
    """Los errores de los hilos del DJ van a errores.log (con pythonw no hay consola donde verlos)."""
    try:
        os.makedirs(dj_analisis.CARPETA_DATOS, exist_ok=True)
        with open(os.path.join(dj_analisis.CARPETA_DATOS, "errores.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%dT%H:%M:%S") + "  " + texto + "\n")
    except Exception:  # noqa: BLE001
        pass


def salidas_de_audio(refrescar=False):
    """[(id, nombre)] de las salidas de audio estéreo del equipo (sin repetirlas por cada driver).
    refrescar: vuelve a buscar dispositivos (un parlante Bluetooth que se conectó recién). Solo
    se puede si no hay nada sonando (reinicia el audio)."""
    if refrescar and sd is not None:
        try:
            sd._terminate()
            sd._initialize()
        except Exception:  # noqa: BLE001
            pass
    try:
        api = sd.query_hostapis(sd.default.hostapi)
        return [(i, sd.query_devices(i)["name"]) for i in api["devices"]
                if sd.query_devices(i)["max_output_channels"] >= 2
                and "sound mapper" not in sd.query_devices(i)["name"].lower()]  # virtual de Windows
    except Exception:  # noqa: BLE001
        return []


def _del_genero(cancion, genero):
    """El género elegido puede ser uno exacto («Reggaeton · Old school») o una familia entera
    («Reggaeton»: antiguo, retro, actual, dembow... los edits de DJ están hechos para pasar entre ellos)."""
    return cancion["genero"] == genero or dj_versiones.familia(cancion["genero"]) == genero.lower()


class SesionDJ:
    def __init__(self, al_evento=None):
        """al_evento(tipo, texto) se llama desde hilos de fondo: la interfaz debe pasarlo a su hilo."""
        self._al_evento = al_evento or (lambda tipo, texto: None)
        self.biblioteca = []          # [{ruta, titulo, bpm, tono, camelot, error}]
        self.carpeta = None
        self._rng = np.random.default_rng()
        self._candado = threading.Lock()
        self._tramos = []             # lo que va a sonar, en orden: canción, mezcla, canción...
        self._stream = None
        self._parar = threading.Event()
        self._hilo = None
        self._hilo_biblioteca = None
        self._generacion = 0          # sube al cambiar de carpeta: frena el análisis anterior
        self._sonadas = set()
        self.siguiente = None         # título de la que viene
        self.mensaje = ""
        self._ultima_mezcla = None    # registro de la última transición que empezó a sonar
        self._caracteristicas_de = {}  # id(registro) -> lo que vio el juez, para aprender del voto
        self.nivel = (0.0, 0.0)
        # Plan de la sesión: bloques en orden. genero None = variado (el DJ decide);
        # limite None = sin límite, ("min", 30) o ("canciones", 5). El último bloque no se termina.
        self.plan = [{"genero": None, "limite": None}]
        self.preferir_artista = False
        self.estilo = None            # resumen de un perfil aprendido de un DJ (dj_aprender), o None
        self._bloque = 0
        self._bloque_de = {}
        self._bloque_inicio = 0.0
        self._bloque_canciones = 0
        self._racha = 0               # modo variado: canciones seguidas del mismo género...
        self._racha_objetivo = 4      # ...y cuántas se quiere antes de cambiar
        self.genero_prioridad = None  # el género que el usuario eligió: se prepara primero
        self.profunda = None          # avance de la huella de instrumentos {total, hechas}
        self._pedido = None           # copiloto: {indice, entrar_s} que eligió el DJ
        self._actual = None           # (indice, audio, análisis, tramo) de la canción que suena
        # copiloto sin espera: ruta -> {audio, analisis, regiones: [(desde, hasta, pistas)]} que se
        # preparan en segundo plano (inicio de las recomendadas, tramos de la actual en cada punto)
        self._anticipado = {}
        self._tiempo_preparar = 70.0  # segundos que tarda una mezcla sin nada anticipado (se mide)
        self._anticipando = False
        self._cache_recos = (None, None)   # (clave, lista): las recomendaciones cambian poco
        self._cache_envolventes = {}       # (ruta, desde, hasta) -> energía por pista cada 0,5 s
        self._frases_disponibles = []
        self._sufijo_rapida = lambda t: ""
        self._ya = None                    # tramo de B puesto por «Mezclar ya» (el bucle lo adopta)
        self._energia_actual = (None, None)  # (id del tramo, RMS cada 0,5 s): para los puntos de cambio
        self.salida_publico = None      # id de la salida de audio para el público (None = la del sistema)
        self.salida_auriculares = None  # id de la salida para pre-escuchar la mezcla (None = sin pre-escucha)
        self._letra = {}              # ruta -> [(inicio_s, fin_s, palabra)] de la voz (Whisper)
        self._letra_hasta = {}        # ruta -> hasta qué segundo ya se escuchó la letra
        self._escala_timbre = None    # escala de la huella de percusión en esta biblioteca
        # el equipo del cliente: sin medir todavía se asume uno modesto; la medición real se hace
        # en segundo plano la primera vez y queda guardada
        self.equipo = dj_equipo.perfil(medir=False)
        if self.equipo.get("segundos_por_segundo") is None:
            threading.Thread(target=self._medir_equipo, daemon=True).start()

    # ---------- biblioteca ----------

    def cargar_carpeta(self, carpeta):
        self._generacion += 1
        self._sonadas = set()   # música nueva: nada sonó todavía
        self._tiene_subcarpetas = {}
        self._escala_timbre = None
        self.carpeta = carpeta
        rutas = dj_analisis.listar_canciones(carpeta)
        self.biblioteca = []
        try:  # las carpetas de primer nivel: para limpiar el prefijo común de un pack de DJ
            self._carpetas_raiz = [e.name for e in os.scandir(carpeta) if e.is_dir()]
        except OSError:
            self._carpetas_raiz = []
        for ruta in rutas:
            # El género sale de la carpeta donde está la canción (USB/Salsa/..., USB/Rock/...): es la
            # clasificación de quien armó el USB. Si está suelta en la raíz, se usa la etiqueta del archivo.
            relativa = os.path.relpath(os.path.dirname(ruta), carpeta)
            carpeta_genero = self._genero_de(carpeta, relativa)
            artista, titulo = dj_analisis.de_nombre(ruta)
            cancion = {"ruta": ruta, "titulo": titulo, "artista": artista, "genero": carpeta_genero or "Sin género",
                       "de_carpeta": carpeta_genero is not None, "bpm": None, "tono": None, "camelot": None,
                       "energia": None, "dur": None, "error": None}
            # lo que el DJ que armó el pack puso en el nombre: BPM, tipo de versión (IO, Acapella,
            # Coro...) y cómo entra y sale (ver dj_versiones)
            cancion.update(dj_versiones.leer(ruta))
            try:
                guardado = dj_analisis.en_cache(ruta)
                if guardado and guardado.get("v") == dj_analisis.VERSION_ANALISIS:
                    self._aplicar(cancion, guardado)
            except OSError:
                pass
            self.biblioteca.append(cancion)
        # misma canción en varias versiones: un grupo (no se repite en la sesión y se elige la versión)
        for cancion, grupo in zip(self.biblioteca, dj_versiones.agrupar([c["palabras"] for c in self.biblioteca])):
            cancion["grupo"] = grupo
        self._ordenar_artista_titulo()
        self._hilo_biblioteca = threading.Thread(target=self._analizar_biblioteca, args=(self._generacion,),
                                                 daemon=True)
        self._hilo_biblioteca.start()
        return len(rutas)

    def _ordenar_artista_titulo(self):
        """Los packs de DJ no siempre ponen «Artista - Título» (a veces «Título - Artista»). El artista
        es el que aparece en canciones distintas (Daddy Yankee, Wisin & Yandel...) o el que trae
        «Ft.», «&», «,»: si el «título» lo parece más que el «artista», se dan vuelta."""
        import re
        def plano(t):
            return re.sub(r"[\(\[].*", "", (t or "")).strip().lower()
        temas = {}
        for c in self.biblioteca:   # en cuántos temas distintos aparece cada nombre
            for parte in (c.get("artista"), c.get("titulo")):
                if parte:
                    temas.setdefault(plano(parte), set()).add(c.get("grupo"))
        def cara_de_artista(t):
            conectores = 2 if re.search(r"(?i)\b(ft|feat|featuring|vs)\b\.?|&|,|\by\b", plano(t)) else 0
            return conectores + len(temas.get(plano(t), ()))
        for c in self.biblioteca:
            if c.get("artista") and c.get("titulo") and cara_de_artista(c["titulo"]) > cara_de_artista(c["artista"]):
                c["artista"], c["titulo"] = c["titulo"], c["artista"]

    def _genero_de(self, carpeta, relativa):
        """El género sale de la carpeta. Con el USB ordenado como Género/Artista/canción, es la
        primera carpeta. Si se abre directamente la carpeta de un género (sus subcarpetas son
        artistas, con canciones sueltas adentro), el género es la carpeta abierta."""
        base = os.path.basename(os.path.normpath(carpeta)) or None   # E:/ no tiene nombre
        if base:
            base = dj_versiones.nombre_de_genero(base, [])   # «📁- Perù - ... - REGGAETON - ACTUAL» → «Reggaeton · Actual»
        if relativa == ".":
            return base
        primera = relativa.split(os.sep)[0]
        limpio = dj_versiones.nombre_de_genero(primera, getattr(self, "_carpetas_raiz", []))
        if primera not in self._tiene_subcarpetas:
            ruta = os.path.join(carpeta, primera)
            try:
                self._tiene_subcarpetas[primera] = any(e.is_dir() for e in os.scandir(ruta))
            except OSError:
                self._tiene_subcarpetas[primera] = False
        return limpio if self._tiene_subcarpetas[primera] or base is None else base

    @staticmethod
    def _aplicar(cancion, datos):
        """Pasa a la canción lo que dio el análisis (y las etiquetas del archivo, donde falte algo)."""
        for clave in ("bpm", "tono", "camelot", "energia", "dur", "patron", "timbre", "instrumentos"):
            cancion[clave] = datos.get(clave)
        cancion["bpm_medido"] = cancion["bpm"]
        cancion["bpm"] = dj_versiones.bpm_final(cancion.get("bpm_nombre"), cancion["bpm"])
        # El nombre del archivo («Artista - Título.mp3») manda: las etiquetas internas de los MP3
        # suelen venir mal (otro artista, «lyrics», «Official Music Video»). Solo se usan si el
        # nombre no trae el artista.
        if not cancion["artista"]:
            cancion["artista"] = datos.get("artista_tag")
            cancion["titulo"] = datos.get("titulo_tag") or cancion["titulo"]
        if not cancion["de_carpeta"] and datos.get("genero_tag"):
            cancion["genero"] = datos["genero_tag"]

    def generos(self):
        """{género: cantidad de canciones}, para armar el plan de la sesión."""
        cuenta = {}
        for c in self.biblioteca:
            if c["error"] is None:
                cuenta[c["genero"]] = cuenta.get(c["genero"], 0) + 1
        return dict(sorted(cuenta.items()))

    def _analizar_una(self, cancion):
        if cancion["bpm"] is None and cancion["error"] is None:
            try:
                self._aplicar(cancion, dj_analisis.analisis_rapido(cancion["ruta"]))
            except Exception as error:
                cancion["error"] = str(error)

    def _analizar_biblioteca(self, generacion):
        try:
            self._analizar_biblioteca_(generacion)
        except RuntimeError:
            pass   # el programa se está cerrando: ya no se pueden lanzar procesos nuevos

    def _analizar_biblioteca_(self, generacion):
        """Prepara la música en segundo plano, apenas se conecta el USB: varios procesos a la vez
        (según el equipo del cliente) y primero el género que se eligió, así la fiesta puede
        empezar sin esperar a que esté todo. Mientras se arma una mezcla, cede el procesador."""
        from concurrent.futures import ProcessPoolExecutor, wait

        self.preparacion = {"inicio": time.time(), "hechas": 0}
        procesos = max(1, int(self.equipo.get("procesos", 1)))
        try:
            pool = ProcessPoolExecutor(max_workers=procesos) if procesos > 1 else None
        except Exception:  # noqa: BLE001
            pool = None
        try:
            while generacion == self._generacion:
                pendientes = [c for c in self.biblioteca if c["bpm"] is None and c["error"] is None]
                if not pendientes:
                    break
                while self.mensaje.startswith("Preparando") and generacion == self._generacion:
                    time.sleep(0.5)
                # primero el género elegido (puede cambiar mientras tanto: se mira en cada tanda)
                pendientes.sort(key=lambda c: not (self.genero_prioridad and _del_genero(c, self.genero_prioridad)))
                tanda = pendientes[:procesos * 2]
                if pool is None:
                    for cancion in tanda:
                        self._analizar_una(cancion)
                else:
                    futuros = {pool.submit(dj_analisis.analizar_seguro, c["ruta"]): c for c in tanda}
                    wait(futuros)
                    for futuro, cancion in futuros.items():
                        datos, error = futuro.result()
                        if datos:
                            dj_analisis.recordar(cancion["ruta"], datos)
                            self._aplicar(cancion, datos)
                        else:
                            cancion["error"] = error
                self.preparacion["hechas"] += len(tanda)
                dj_analisis.guardar_cache()
                self._al_evento("biblioteca", "")
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
        dj_analisis.guardar_cache()
        self._escala_timbre = None  # con toda la biblioteca analizada, la escala es más fiel
        if generacion == self._generacion:
            self._al_evento("biblioteca", "lista")
            self._preparacion_profunda(generacion)

    def _preparacion_profunda(self, generacion):
        """La huella de instrumentos de cada canción (la IA separa 20 s de cada una). Es lenta, así
        que va después de todo, con pocos procesos, y se pausa mientras suena la fiesta: el
        copiloto también usa la IA y la mezcla tiene prioridad."""
        from concurrent.futures import ProcessPoolExecutor, wait

        if not self.equipo.get("separar_con_ia", True):
            return  # en equipos modestos llevaría horas: el copiloto funciona igual sin ella
        faltan = [c for c in self.biblioteca if c["bpm"] is not None and not c.get("instrumentos")]
        if not faltan:
            return
        procesos = max(1, min(3, int(self.equipo.get("nucleos", 2)) // 2))
        self.profunda = {"total": len(faltan), "hechas": 0}
        try:
            pool = ProcessPoolExecutor(max_workers=procesos)
        except Exception:  # noqa: BLE001
            return
        try:
            faltan.sort(key=lambda c: not (self.genero_prioridad and _del_genero(c, self.genero_prioridad)))
            for k in range(0, len(faltan), procesos):
                while self.activa and generacion == self._generacion:
                    time.sleep(1.0)
                if generacion != self._generacion:
                    return
                tanda = faltan[k:k + procesos]
                futuros = {pool.submit(dj_analisis.perfil_seguro, c["ruta"]): c for c in tanda}
                wait(futuros)
                cache = dj_analisis._leer_cache()
                for futuro, cancion in futuros.items():
                    perfil, _error = futuro.result()
                    if perfil:
                        cancion["instrumentos"] = perfil
                        guardado = cache.get(dj_analisis._clave(cancion["ruta"]))
                        if guardado is not None:
                            guardado["instrumentos"] = perfil
                self.profunda["hechas"] += len(tanda)
                if self.profunda["hechas"] % (procesos * 5) == 0:
                    dj_analisis.guardar_cache()
                self._al_evento("biblioteca", "")
        finally:
            dj_analisis.guardar_cache()
            pool.shutdown(wait=False, cancel_futures=True)

    def analizadas(self):
        return sum(1 for c in self.biblioteca if c["bpm"] is not None)

    def preparadas(self):
        """Canciones ya revisadas (analizadas o descartadas por estar dañadas)."""
        return sum(1 for c in self.biblioteca if c["bpm"] is not None or c["error"] is not None)

    def listas_del_genero(self, genero):
        return sum(1 for c in self.biblioteca if c["bpm"] is not None and (genero is None or _del_genero(c, genero)))

    def segundos_restantes(self):
        """Estimación de lo que falta para tener todo el USB preparado (None si aún no se sabe)."""
        p = getattr(self, "preparacion", None)
        faltan = len(self.biblioteca) - self.preparadas()
        if not p or p["hechas"] < 4 or faltan <= 0:
            return None if faltan > 0 else 0
        return faltan * (time.time() - p["inicio"]) / p["hechas"]

    def _medir_equipo(self):
        """Mide una vez cuánto tarda este equipo en separar pistas (se guarda para las próximas)."""
        try:
            self.equipo = dj_equipo.perfil()
            self._al_evento("equipo", self.equipo.get("detalle", ""))
        except Exception:  # noqa: BLE001
            pass

    # ---------- elegir la siguiente ----------

    def _avanzar_bloque(self):
        self._bloque += 1
        self._bloque_inicio, self._bloque_canciones = time.time(), 0

    def _genero_del_plan(self):
        """Género del bloque actual (None = variado). Si el bloque ya cumplió su tiempo o su cantidad
        de canciones, pasa al siguiente."""
        while self._bloque < len(self.plan) - 1:
            limite = self.plan[self._bloque]["limite"]
            if limite is None:
                break
            tipo, cantidad = limite
            cumplido = ((time.time() - self._bloque_inicio) / 60.0 >= cantidad if tipo == "min"
                        else self._bloque_canciones >= cantidad)
            if not cumplido:
                break
            self._avanzar_bloque()
        return self.plan[self._bloque]["genero"]

    @staticmethod
    def _aplicar_version(plan, receta, motivo, ligero):
        """Si las versiones de los archivos piden una receta (acapella que entra, IO con IO...), se
        usa esa, siempre que el ritmo calce (mezcla sincronizada) y el equipo pueda separar."""
        if receta is None or not plan["sincronizada"]:
            return
        if ligero and receta not in dj_motor.RECETAS_LIGERAS:
            return
        plan["receta"], plan["forzada"], plan["motivo_version"] = receta, True, motivo
        plan["receta_version"] = receta
        plan["edit"] = True
        # la nueva entra solo con ritmo: si esta está cantando, su voz sigue hasta que la nueva cante
        plan["permite_voz_continua"] = receta in ("mezcla_larga", "cambio_al_uno")

    @staticmethod
    def _situacion(plan, a, b, a_mitad):
        """Cómo fue el cambio, para que un modelo aprenda después qué funciona en cada situación
        (se guarda con cada transición y con tu voto: ver calificar)."""
        return {"entrada_b": b.get("entrada"), "salida_a": a.get("salida"),
                "etiquetas_a": a.get("etiquetas"), "etiquetas_b": b.get("etiquetas"),
                "a_mitad": bool(a_mitad), "receta_final": plan.get("receta"), "forzada": bool(plan.get("forzada")),
                "corte_voz": plan.get("corte_voz"), "beats_plan": plan.get("beats"),
                "bpm_a": a.get("bpm"), "bpm_b": b.get("bpm"), "igualar_volumen": plan.get("igualar_volumen")}

    def _libres(self, actual):
        """Qué canciones pueden sonar todavía: ninguna versión de una canción que ya sonó (ni de
        la que suena) se repite en la sesión."""
        grupo = lambda i: self.biblioteca[i].get("grupo", ("i", i))
        sonadas = set(tuple(self._sonadas))   # copia: otro hilo (copiloto, «Mezclar ya») la cambia
        usados = {grupo(i) for i in sonadas if i < len(self.biblioteca)}
        if actual is not None:
            usados.add(grupo(actual))
        return lambda i: i != actual and i not in sonadas and grupo(i) not in usados

    def _elegir(self, actual, bpm_actual):
        """La siguiente canción, con criterio de DJ: respeta el plan (género y duración), y dentro
        de lo permitido prefiere tempo que se pueda igualar, tonalidad compatible, energía
        parecida y (si se pidió) el mismo artista. Algo de azar hace cada sesión distinta."""
        libre = self._libres(actual)
        pendientes = [i for i, c in enumerate(self.biblioteca) if libre(i) and c["error"] is None]
        if not pendientes:
            return None
        cancion_actual = self.biblioteca[actual] if actual is not None else None
        genero_actual = cancion_actual["genero"] if cancion_actual else None

        genero = self._genero_del_plan()
        if genero is not None:
            del_genero = [i for i in pendientes if _del_genero(self.biblioteca[i], genero)]
            while not del_genero and self._bloque < len(self.plan) - 1:  # se acabó ese género: al siguiente bloque
                self._avanzar_bloque()
                genero = self.plan[self._bloque]["genero"]
                del_genero = [i for i in pendientes if genero is None or _del_genero(self.biblioteca[i], genero)]
            pendientes = del_genero or pendientes
        if genero is None and genero_actual is not None:
            # Variado: unas canciones seguidas del mismo género y después cambia a otro, para que
            # la sesión tenga tramos con sentido y no salte de género en cada canción.
            fam = dj_versiones.familia(genero_actual)
            mismo = [i for i in pendientes if dj_versiones.familia(self.biblioteca[i]["genero"]) == fam]
            otros = [i for i in pendientes if dj_versiones.familia(self.biblioteca[i]["genero"]) != fam]
            if self._racha < self._racha_objetivo and mismo:
                pendientes = mismo
            elif otros:
                pendientes = otros

        # analizar candidatas hasta tener de dónde elegir (la biblioteca puede estar a medio analizar)
        con_datos = [i for i in pendientes if self.biblioteca[i]["bpm"] is not None]
        faltan = [i for i in pendientes if self.biblioteca[i]["bpm"] is None]
        for i in self._rng.permutation(faltan)[:max(0, 14 - len(con_datos))]:
            self._analizar_una(self.biblioteca[int(i)])
        con_datos = [i for i in pendientes if self.biblioteca[i]["bpm"] is not None]
        if not con_datos:
            return None
        if bpm_actual is None:  # primera canción de la sesión
            return int(self._rng.choice(con_datos))

        recomendadas = self._puntuar(actual, bpm_actual, con_datos, azar=True)
        return recomendadas[0]["indice"]

    def _puntuar(self, actual, bpm_actual, candidatas, azar=False):
        """Ordena las candidatas con criterio de DJ y explica cada puntaje en palabras:
        tempo que se pueda igualar, tonalidad compatible, batería parecida (huella de percusión),
        energía parecida y, si se pidió, el mismo artista. Devuelve [{indice, puntaje, razones}]."""
        cancion_actual = self.biblioteca[actual]
        if cancion_actual.get("bpm_salida"):  # el edit termina a otro tempo («096 - 085 - ...»)
            bpm_actual = cancion_actual["bpm_salida"]
        if self._escala_timbre is None:
            self._escala_timbre = dj_analisis.escala_timbre(self.biblioteca)
        lista = []
        for i in candidatas:
            c = self.biblioteca[i]
            razones = []
            paso_a, paso_b, diferencia = dj_motor.relacion_tempo(bpm_actual, c["bpm"])
            puntaje = -10.0 * abs(np.log1p(diferencia))                                 # tempo parecido
            if dj_motor.compatibles(bpm_actual, c["bpm"]):
                puntaje += 1.0                                                          # se puede sincronizar
                cambio = 100.0 * (c["bpm"] * (paso_a / paso_b) / bpm_actual - 1.0)
                razones.append(f"{c['bpm']:.0f} BPM ({cambio:+.0f} %)" +
                               (" · doble/mitad de tempo" if paso_a != paso_b else ""))
            else:
                puntaje -= 4.0                                                          # no se puede encimar: casi nunca
                razones.append(f"{c['bpm']:.0f} BPM: tempo muy distinto (corte con eco)")
            if dj_analisis.camelot_compatibles(cancion_actual["camelot"] or "", c["camelot"] or ""):
                puntaje += 0.6                                                          # tonalidad compatible
                razones.append(f"tonalidad compatible ({cancion_actual['camelot']} → {c['camelot']})")
            parecido = dj_analisis.parecido_percusion(cancion_actual, c, self._escala_timbre)
            if parecido is not None:
                puntaje += 3.0 * (parecido - 0.5)                                       # batería parecida
                if parecido >= 0.6:
                    razones.append(f"batería {100 * parecido:.0f} % parecida: buena para mezclar por la batería")
            if c["genero"] == cancion_actual["genero"]:
                puntaje += 1.5                                                          # mismo género: la pista sigue
            comunes = dj_analisis.instrumentos_en_comun(cancion_actual, c)
            if comunes:
                puntaje += 0.4 * len(comunes)                                           # instrumentos en común
                nombres = " y ".join(dj_analisis.NOMBRE_INSTRUMENTO[k] for k in comunes)
                razones.append(f"comparten {nombres}: buena para un puente de instrumento")
            if cancion_actual["energia"] is not None and c["energia"] is not None:
                delta = c["energia"] - cancion_actual["energia"]
                puntaje -= 0.06 * abs(delta)                                            # energía parecida
                razones.append("misma energía" if abs(delta) < 2 else
                               ("sube la energía" if delta > 0 else "baja la energía"))
            if c["artista"] and c["artista"] == cancion_actual["artista"]:
                razones.append("mismo artista")
                if self.preferir_artista:
                    puntaje += 1.0
            extra, razon = dj_versiones.puntaje_de_version(cancion_actual, c)
            if not dj_motor.compatibles(bpm_actual, c["bpm"]):
                # con tempos que no calzan no se enciman: la versión ayuda poco (corte con eco igual)
                extra, razon = min(extra, 0.2 * extra), None
            puntaje += extra                                                            # versión de DJ (IO, Acapella...)
            if razon:
                razones.insert(0, razon)
            if dj_versiones.familia(c["genero"]) == dj_versiones.familia(cancion_actual["genero"])                     and c["genero"] != cancion_actual["genero"]:
                puntaje += 0.75                                                         # género hermano (Reggaeton · X)
            if azar:
                puntaje += self._rng.uniform(0.0, 0.5)                                  # cada sesión, distinta
            lista.append({"indice": i, "puntaje": puntaje, "razones": razones, "parecido": parecido})
        lista.sort(key=lambda r: -r["puntaje"])
        # de cada canción, solo su mejor versión para este cambio (la lista no se llena de la misma)
        vistos, unica = set(), []
        for r in lista:
            g = self.biblioteca[r["indice"]].get("grupo", ("i", r["indice"]))
            if g not in vistos:
                vistos.add(g)
                unica.append(r)
        return unica

    def recomendar(self, cuantas=5):
        """Las mejores canciones para seguir a la que suena, con sus razones (el copiloto).
        Respeta el plan de géneros. Lista vacía si no suena nada."""
        with self._candado:
            actual = next((t for t in self._tramos if t["tipo"] == "cancion"), None)
        if actual is None:
            return []
        indice = actual["indice"]
        bpm = (actual.get("analisis") or {}).get("bpm") or self.biblioteca[indice]["bpm"]
        if bpm is None:
            return []
        libre = self._libres(indice)
        pendientes = [i for i, c in enumerate(self.biblioteca)
                      if libre(i) and c["error"] is None and c["bpm"] is not None]
        genero = self._genero_del_plan()
        if genero is not None:
            pendientes = [i for i in pendientes if _del_genero(self.biblioteca[i], genero)] or pendientes
        clave = (indice, len(self._sonadas), genero, self.analizadas())
        if self._cache_recos[0] == clave:
            return self._cache_recos[1][:cuantas]
        lista = self._puntuar(indice, bpm, pendientes)[:max(cuantas, 5)]
        self._cache_recos = (clave, lista)
        return lista[:cuantas]

    def _anotar_eleccion(self, anterior, nueva):
        """Lleva la cuenta del bloque y de la racha de género tras elegir una canción."""
        self._bloque_canciones += 1
        self._bloque_de[nueva] = self._bloque  # a qué parte del plan pertenece esta canción
        if anterior is not None and self.biblioteca[anterior]["genero"] == self.biblioteca[nueva]["genero"]:
            self._racha += 1
        else:
            self._racha, self._racha_objetivo = 1, int(self._rng.integers(3, 6))

    def describir_plan(self):
        partes = []
        for k, bloque in enumerate(self.plan):
            limite = bloque["limite"]
            cuanto = ("sin límite" if limite is None else
                      f"{limite[1]:g} min" if limite[0] == "min" else f"{limite[1]} canciones")
            partes.append(f"{k + 1}) {bloque['genero'] or 'Variado'} · {cuanto}")
        return "   →   ".join(partes)

    # ---------- reproducción ----------

    def empezar(self, indice=None):
        if sd is None:
            raise RuntimeError("Falta el paquete sounddevice para reproducir.")
        self.detener()
        if not self.biblioteca:
            raise RuntimeError("Primero elige una carpeta o USB con música.")
        self._parar = threading.Event()
        if self.equipo.get("separar_con_ia", True):
            import dj_trabajador
            dj_trabajador.precargar()  # la IA se carga en su propio proceso mientras empieza a sonar
        # lo que ya sonó esta noche NO se olvida al cambiar de género o reiniciar: solo al cambiar de música
        self._bloque, self._bloque_inicio, self._bloque_canciones = 0, time.time(), 0
        self._bloque_de = {}
        self._racha, self._racha_objetivo = 0, int(self._rng.integers(3, 6))
        if indice is None:  # sin canción elegida: una del primer género del plan
            indice = self._elegir(None, None)
            if indice is None:
                raise RuntimeError("No hay canciones que se puedan reproducir con ese plan.")
        self._anotar_eleccion(None, indice)
        self._hilo = threading.Thread(target=self._trabajo_seguro, args=(indice, self._parar), daemon=True)
        self._hilo.start()

    def detener(self):
        self._parar.set()
        flujo, self._stream = self._stream, None
        if flujo is not None:
            try:
                flujo.stop()
                flujo.close()
            except Exception:
                pass
        with self._candado:
            self._tramos = []
        self.siguiente, self.mensaje, self.nivel = None, "", (0.0, 0.0)

    @property
    def activa(self):
        return self._stream is not None

    def _trabajo_seguro(self, indice, parar):
        """El DJ nunca se muere en silencio: si algo falla, queda escrito (con el detalle) en
        ~/.waveforge/errores.log y se avisa en pantalla."""
        try:
            self._trabajo(indice, parar)
        except Exception as error:  # noqa: BLE001
            import traceback
            registrar_error("trabajo del DJ", traceback.format_exc())
            self._al_evento("aviso", f"El DJ tuvo un problema: {error}")

    def _abrir_salida(self, dispositivo):
        # 0,5 s de colchón: aunque la PC esté ocupada un momento, el sonido no se corta (y alcanza
        # para la demora propia de un parlante Bluetooth)
        flujo = sd.OutputStream(samplerate=SR, channels=2, dtype="float32", callback=self._callback,
                                blocksize=2048, latency=0.5, device=dispositivo)
        flujo.start()
        return flujo

    def cambiar_salida(self, dispositivo):
        """Cambia la salida del público AL INSTANTE, aunque esté sonando (por ejemplo a un parlante
        Bluetooth). Si el dispositivo no abre, sigue por la salida que había. Devuelve None o el error."""
        self.salida_publico = dispositivo
        viejo = self._stream
        if viejo is None:
            return None
        try:
            viejo.stop()       # primero se para (si no, los dos pedirían audio y la canción saltaría)
            self._stream = self._abrir_salida(dispositivo)
        except Exception as error:  # noqa: BLE001
            try:
                viejo.start()
                self._stream = viejo
            except Exception:  # noqa: BLE001
                pass
            return str(error)
        try:
            viejo.close()
        except Exception:  # noqa: BLE001
            pass
        return None

    def salida_viva(self):
        """False si la salida se cayó (el parlante Bluetooth se desconectó o se apagó)."""
        flujo = self._stream
        return flujo is None or bool(getattr(flujo, "active", True))

    def audio_en_memoria(self, indice):
        """El audio de una canción si ya está cargado (sonando, en cola o anticipado), para dibujar
        su onda en la pantalla. None si no está: no se decodifica nada por esto."""
        if indice is None or indice >= len(self.biblioteca):
            return None
        with self._candado:
            for t in self._tramos:
                if t["tipo"] == "cancion" and t["indice"] == indice:
                    return t["audio"]
        return (self._anticipado.get(self.biblioteca[indice]["ruta"]) or {}).get("audio")

    def generos_por_familia(self):
        """{familia: {subgénero: cantidad}}: «Reggaeton» → {«Reggaeton · Actual»: 66, ...}."""
        familias = {}
        for genero, n in self.generos().items():
            nombre = genero.split(" · ")[0]
            familias.setdefault(nombre, {})[genero] = n
        return familias

    def _cargar(self, indice):
        cancion = self.biblioteca[indice]
        anticipada = self._anticipado.get(cancion["ruta"])
        if anticipada and anticipada.get("audio") is not None and anticipada.get("analisis") is not None:
            return anticipada["audio"], anticipada["analisis"]
        audio = dj_analisis.decodificar(cancion["ruta"])
        analisis = dj_analisis.analisis_completo(audio, cancion.get("bpm_nombre"))
        # (el BPM de la biblioteca NO se pisa: el del análisis completo viene en escalones y el de
        # la biblioteca es el fino, el mismo con que se eligió la canción)
        return audio, analisis

    def _tramo_cancion(self, indice, audio, desde=0):
        return {"tipo": "cancion", "indice": indice, "titulo": self.biblioteca[indice]["titulo"],
                "audio": audio, "pos": int(desde), "fin": len(audio), "desde_s": desde / SR}

    def _trabajo(self, indice, parar):
        try:
            self.mensaje = "Cargando la primera canción..."
            self._al_evento("estado", "")
            audio_a, ana_a = self._cargar(indice)
        except Exception as error:
            self.biblioteca[indice]["error"] = str(error)
            self.mensaje = ""
            self._al_evento("error", f"No se pudo cargar «{self.biblioteca[indice]['titulo']}»:\n{error}")
            return
        if parar.is_set():
            return
        tramo_a = self._tramo_cancion(indice, audio_a, desde=int(ana_a["inicio_s"] * SR))
        tramo_a["analisis"] = ana_a
        with self._candado:
            self._tramos = [tramo_a]
        self._sonadas.add(indice)
        try:
            self._stream = self._abrir_salida(self.salida_publico)
        except Exception as error:
            self._stream = None
            self._al_evento("error", f"No se pudo abrir la salida de audio:\n{error}")
            return

        while not parar.is_set():
            try:
                seguir = self._una_cancion(indice, audio_a, ana_a, tramo_a, parar)
            except Exception:  # noqa: BLE001
                import traceback
                _registrar_error("DJ: error en la sesión (se sigue con lo que suena)\n" + traceback.format_exc())
                time.sleep(1.0)
                seguir = self._lo_que_suena(parar)
            if seguir is None:
                break
            indice, audio_a, ana_a, tramo_a = seguir
            self.siguiente, self.mensaje = None, ""  # ya sonó: lo de la mezcla anterior no sigue en pantalla
        self.siguiente = None
        if not parar.is_set():
            self.mensaje = "No quedan más canciones para mezclar."
            self._al_evento("estado", "")

    def _lo_que_suena(self, parar):
        """Tras un error: la canción que está sonando (o la que viene en cola) pasa a ser «la actual».
        Si no suena nada, arranca la siguiente recomendada para que la fiesta no se corte."""
        with self._candado:
            tramo = next((t for t in self._tramos if t["tipo"] == "cancion" and t.get("analisis") is not None), None)
        if tramo is None and not parar.is_set():
            ultimo = self._actual[0] if self._actual else None
            indice = self._elegir(ultimo, self.biblioteca[ultimo]["bpm"] if ultimo is not None else None)
            if indice is None:
                return None
            audio, ana = self._cargar(indice)
            tramo = self._tramo_cancion(indice, audio, desde=int(ana["inicio_s"] * SR))
            tramo["analisis"] = ana
            with self._candado:
                self._tramos.append(tramo)
            self._sonadas.add(indice)
        if tramo is None:
            return None
        return tramo["indice"], tramo["audio"], tramo["analisis"], tramo

    def _una_cancion(self, indice, audio_a, ana_a, tramo_a, parar):
        """Una vuelta del DJ: mientras suena A, prepara el cambio (automático o el que pidas) y espera
        a que entre la siguiente. Devuelve (indice, audio, analisis, tramo) de la nueva, o None."""
        if True:
            self._actual = (indice, audio_a, ana_a, tramo_a)
            self._al_evento("recomendaciones", "")
            # solo se guarda lo de la canción actual; lo de las demás se vuelve a anticipar
            actual_ruta = self.biblioteca[indice]["ruta"]
            self._anticipado = {r: v for r, v in list(self._anticipado.items()) if r == actual_ruta}
            self._anticipando = True
            threading.Thread(target=self._anticipar, args=(tramo_a, parar), daemon=True).start()
            # primero se anticipa (recomendadas y puntos); la mezcla automática espera, salvo que
            # se acerque el final de la canción o el DJ elija algo
            while (self._anticipando and not parar.is_set() and self._pedido is None and self._ya is None and
                   (min(tramo_a["fin"], ana_a["fin_s"] * SR) - tramo_a["pos"]) / SR > self._tiempo_preparar + 45.0):
                # (fin_s, no el fin del archivo: si termina con créditos hablados, el cambio va antes)
                time.sleep(0.5)
            tramo_b = None
            if self._ya is not None:  # «Mezclar ya» antes de que empezara la automática
                tramo_b, self._ya = self._ya, None
            elif self._pedido is None:
                tramo_b = self._preparar_siguiente(indice, audio_a, ana_a, tramo_a, parar)
                if self._ya is not None:  # «Mezclar ya» mientras se preparaba: manda lo del DJ
                    tramo_b, self._ya = self._ya, None
            while tramo_b is None and self._pedido and not parar.is_set():
                # el DJ eligió mientras se preparaba: se atiende su última elección (si vuelve a
                # cambiar de idea, esa interrumpe a esta y se atiende la nueva)
                pedido, self._pedido = self._pedido, None
                tramo_b = self._preparar_siguiente(indice, audio_a, ana_a, tramo_a, parar,
                                                   indice_b=pedido.get("indice"), entrar_s=pedido.get("entrar_s"))
            if tramo_b is None:
                return None
            # esperar a que B sea lo que suena; ahí A ya no se necesita y se descarta. Mientras
            # tanto, si el DJ elige otra canción o dónde cambiar (copiloto), la mezcla se rehace.
            while not parar.is_set():
                with self._candado:
                    actual = self._tramos[0] if self._tramos else None
                if actual is tramo_b:
                    break
                if actual is None:   # se acabó todo lo que había en cola: que B suene igual
                    with self._candado:
                        if not self._tramos:
                            self._tramos = [tramo_b]
                    break
                if actual is not tramo_a and actual["tipo"] == "cancion" and actual.get("analisis") is not None:
                    tramo_b = actual   # entró otra (la cola cambió mientras tanto): se sigue con esa
                    break
                if self._ya is not None:  # «Mezclar ya» puso otra canción en cola: esa es la que sigue
                    tramo_b, self._ya, self._pedido = self._ya, None, None
                    continue
                pedido, self._pedido = self._pedido, None
                if pedido and actual is tramo_a:
                    anterior = tramo_b["indice"]
                    nuevo = self._preparar_siguiente(indice, audio_a, ana_a, tramo_a, parar,
                                                     indice_b=pedido.get("indice", anterior),
                                                     entrar_s=pedido.get("entrar_s"))
                    if nuevo is not None:
                        if nuevo["indice"] != anterior:
                            self._sonadas.discard(anterior)
                        tramo_b = nuevo
                time.sleep(0.3)
            self._pedido = None
            if parar.is_set():
                return None
            return tramo_b["indice"], tramo_b["audio"], tramo_b["analisis"], tramo_b

    def _anticipar(self, tramo_a, parar):
        """Mientras suena una canción, deja hecho lo lento (decodificar, analizar y separar con
        la IA) para las 3 primeras recomendadas y para los tramos de la actual en cada punto de
        cambio. Así, si el DJ elige una de esas, la mezcla queda lista en segundos.
        Cede el procesador mientras se arma una mezcla de verdad."""
        if not self.equipo.get("separar_con_ia", True):
            self._anticipando = False
            return  # en modo ligero separar es instantáneo: no hace falta anticipar
        try:  # la IA de fondo deja procesador libre para el audio y la pantalla
            import torch
            torch.set_num_threads(max(1, int(self.equipo.get("nucleos", 4)) - 2))
        except Exception:  # noqa: BLE001
            pass

        def sigue():
            return not parar.is_set() and self._actual is not None and self._actual[3] is tramo_a

        def esperar_turno():
            while sigue() and self.mensaje.startswith("Preparando"):
                time.sleep(0.5)
            return sigue()

        def separar(ruta, audio, desde_s, hasta_s):
            a, b = max(0, int(desde_s * SR)), min(len(audio), int(hasta_s * SR))
            entrada = self._anticipado.setdefault(ruta, {"audio": None, "analisis": None, "regiones": []})
            if b - a < SR or any(r0 <= a and b <= r1 for r0, r1, _ in entrada["regiones"]):
                return
            if not esperar_turno():
                return
            pistas = dj_motor.separar_tramo(audio[a:b])
            entrada["regiones"].append((a, b, pistas))

        try:
            self._anticipar_todo(tramo_a, sigue, esperar_turno, separar)
        finally:
            self._anticipando = False

    def _quitar_creditos(self, indice, audio, ana):
        """Si la canción termina con créditos hablados («J Álvarez, el dueño del sistema… Flow
        Music»), la mezcla termina antes: fin_s pasa al último «uno» de compás antes de que hablen.
        Whisper escucha solo los últimos 55 s, una vez por canción (queda guardado)."""
        if not dj_letra.disponible():
            return
        c = self.biblioteca[indice]
        clave = f"{c['ruta']}|{len(audio)}"
        guardados = _leer_creditos()
        inicio = guardados.get(clave)
        if inicio is None:
            fin = len(audio) / SR
            desde = max(ana["inicio_s"] + 60.0, fin - 55.0)
            if desde >= fin - 5.0:
                return
            lista = dj_letra.palabras(audio[int(desde * SR):].mean(axis=1), SR, desde)
            inicio = dj_letra.inicio_de_creditos(lista, fin, (c.get("artista"),)) or 0.0
            if lista:   # sin palabras pudo fallar Whisper: no se guarda, se vuelve a intentar
                guardados[clave] = inicio
                _guardar_creditos(guardados)
        if inicio and inicio > ana["inicio_s"] + 60.0:
            beats = np.asarray(ana["beats"])
            unos = beats[ana["fase"] % 4::4]
            antes = unos[unos <= inicio - 0.3]
            corte = float(antes[-1]) if len(antes) else float(inicio)
            if corte < ana["fin_s"]:
                ana["fin_s"], ana["creditos_s"] = corte, float(inicio)

    def _anticipar_todo(self, tramo_a, sigue, esperar_turno, separar):
        time.sleep(3.0)  # que arranque bien la canción
        indice, audio_a, ana_a = tramo_a["indice"], tramo_a["audio"], tramo_a["analisis"]
        try:   # primero: si termina con créditos hablados, el cambio va antes (ver _quitar_creditos)
            self._quitar_creditos(indice, audio_a, ana_a)
        except Exception as error:  # noqa: BLE001
            _registrar_error(f"créditos: {error}")
        ruta_a = self.biblioteca[indice]["ruta"]
        largo_max = 2.0 * dj_motor.BEATS * 60.0 / ana_a["bpm"]  # con doble tempo, el doble de beats
        try:
            recomendadas = [r["indice"] for r in self.recomendar(3)]
            # 1) el inicio de las recomendadas (donde entran) y 2) la actual en el punto más cercano
            for i in recomendadas:
                if not esperar_turno():
                    return
                ruta = self.biblioteca[i]["ruta"]
                entrada = self._anticipado.setdefault(ruta, {"audio": None, "analisis": None, "regiones": []})
                if entrada["audio"] is None or entrada["analisis"] is None:
                    audio = dj_analisis.decodificar(ruta)
                    analisis = dj_analisis.analisis_completo(audio, self.biblioteca[i].get("bpm_nombre"))
                    entrada["analisis"], entrada["audio"] = analisis, audio  # los dos juntos, ya listos
                inicio = entrada["analisis"]["inicio_s"]
                separar(ruta, entrada["audio"], inicio - 2.0, inicio + largo_max + 6.0)
                self._envolventes(ruta)  # listo de antemano: elegirla no espera este cálculo
            self._al_evento("recomendaciones", "listo")
            # 3) la canción actual, separada de corrido y por delante de lo que suena: así cualquier
            #    punto de cambio futuro ya tiene hecho lo lento. Tramos de 30 s que se empalman con
            #    2 s de fundido; si la reproducción lo alcanza, se reinicia más adelante.
            entrada = self._anticipado.setdefault(ruta_a, {"audio": audio_a, "analisis": ana_a, "regiones": []})
            region = None
            fin_musica = int(ana_a["fin_s"] * SR)
            while sigue():
                ahora = tramo_a["pos"]
                if region is not None and region[1] > ahora + 90 * SR:
                    time.sleep(1.0)  # ya va 90 s por delante: no hace falta más (menos carga)
                    continue
                if region is None or region[1] < ahora + 20 * SR:
                    region = None
                    desde = min(ahora + 20 * SR, fin_musica)
                else:
                    desde = region[1] - 2 * SR
                if desde >= fin_musica - 5 * SR:
                    break
                hasta = min(len(audio_a), desde + 32 * SR)
                if not esperar_turno():
                    return
                pistas = dj_motor.separar_tramo(audio_a[desde:hasta])
                if region is None:
                    region = (desde, hasta, pistas)
                else:
                    r0, r1, viejas = region
                    solapa = r1 - desde
                    rampa = np.linspace(0.0, 1.0, solapa, dtype=np.float32)[:, None]
                    unidas = {}
                    for k in pistas:
                        cola = viejas[k][-solapa:] * (1.0 - rampa) + pistas[k][:solapa] * rampa
                        unidas[k] = np.concatenate([viejas[k][:-solapa], cola, pistas[k][solapa:]])
                    region = (r0, hasta, unidas)
                entrada["regiones"] = [region]
                self._envolventes(ruta_a)
                # la letra de este tramo (Whisper sobre la voz ya separada): dónde termina cada verso
                if dj_letra.disponible() and sigue():
                    nuevo_desde = max(desde, int(self._letra_hasta.get(ruta_a, 0.0) * SR))
                    if hasta - nuevo_desde > 2 * SR:
                        voz = region[2]["voz"][nuevo_desde - region[0]:hasta - region[0]]
                        self._letra.setdefault(ruta_a, []).extend(dj_letra.palabras(voz, SR, nuevo_desde / SR))
                        self._letra_hasta[ruta_a] = hasta / SR
                self._al_evento("recomendaciones", "")
        except Exception:  # noqa: BLE001  (anticipar es una ayuda: si falla, se prepara como siempre)
            pass

    def anticipada(self, indice):
        """True si lo lento de esta canción ya está hecho (para marcarla en el copiloto)."""
        entrada = self._anticipado.get(self.biblioteca[indice]["ruta"])
        return bool(entrada and entrada.get("regiones"))

    def pedir(self, indice=None, entrar_s=None):
        """El copiloto: el DJ elige la siguiente canción (indice) y/o dónde cambiar (entrar_s,
        segundo de la canción que suena). La mezcla se rehace con eso mientras suena la actual."""
        self._pedido = {k: v for k, v in (("indice", indice), ("entrar_s", entrar_s)) if v is not None}

    def _envolventes(self, ruta):
        """Energía cada 0,5 s de cada pista de lo ya separado de una canción: (inicio_s, {pista: rms}).
        Se calcula una vez por tramo separado (no en cada refresco de la pantalla)."""
        entrada = self._anticipado.get(ruta) or {}
        regiones = entrada.get("regiones") or []
        if not regiones:
            return None
        r0, r1, pistas = regiones[0]
        clave = (ruta, r0, r1)
        guardada = self._cache_envolventes.get(clave)
        if guardada is None:
            paso = SR // 2
            env = {}
            for k, v in pistas.items():
                n = len(v) // paso
                if n:
                    env[k] = np.sqrt(np.square(v[:n * paso], dtype=np.float32).mean(axis=1).reshape(n, paso).mean(axis=1))
            guardada = (r0 / SR, env)
            self._cache_envolventes = {kk: vv for kk, vv in self._cache_envolventes.items() if kk[0] != ruta}
            self._cache_envolventes[clave] = guardada
        return guardada

    @staticmethod
    def _fracciones_en(env, desde_s, hasta_s):
        """Qué parte del sonido es voz y batería entre dos segundos (None si no está separado)."""
        if env is None:
            return None
        inicio, pistas = env
        a, b = int((desde_s - inicio) * 2), int((hasta_s - inicio) * 2)
        if a < 0 or not pistas or b > len(next(iter(pistas.values()))) or b <= a:
            return None
        energia = {k: float(np.square(v[a:b]).mean()) for k, v in pistas.items()}
        total = sum(energia.values()) + 1e-12
        return {"voz": energia.get("voz", 0) / total, "bateria": energia.get("bateria", 0) / total,
                "rms": float(np.sqrt(total))}

    def _como_entra(self, indice_b):
        """Cómo empieza la canción B: si entra cantando, con batería, y con qué intensidad."""
        c = self.biblioteca[indice_b]
        env = self._envolventes(c["ruta"])
        analisis = (self._anticipado.get(c["ruta"]) or {}).get("analisis")
        if env is not None and analisis is not None:
            inicio = analisis["inicio_s"]
            f = self._fracciones_en(env, inicio, inicio + 12.0)
            if f is not None:
                return f
        inst = c.get("instrumentos") or {}
        return {"voz": inst.get("voz", 0.3), "bateria": inst.get("bateria", 0.2), "rms": None}

    def puntos_de_cambio(self, indice_b=None):
        """Igual que antes, y si se sabe con qué canción B se va a mezclar, marca el momento que
        más le conviene a ESA canción («recomendado»): si B entra cantando, cuando la voz de A
        descansa; si B entra con música, mientras A canta (voz continua); si B empieza sin batería,
        donde la batería de A la sostiene; y con intensidades parecidas."""
        puntos = self._puntos_de_cambio()
        if not puntos or indice_b is None or self._actual is None:
            return puntos
        try:
            return self._recomendar_punto(puntos, indice_b)
        except Exception:  # noqa: BLE001  (si falta algún dato, quedan los puntos de siempre)
            return puntos

    def _bandas(self, audio, desde_s, hasta_s):
        """Cuánto de graves (<250 Hz), medios (250 Hz–4 kHz) y agudos (>4 kHz) tiene ese tramo,
        como fracciones. Se guarda: el copiloto lo pide seguido."""
        clave = (id(audio), round(desde_s, 1), round(hasta_s, 1))
        cache = self.__dict__.setdefault("_cache_bandas", {})
        if clave in cache:
            return cache[clave]
        a, b = int(max(0.0, desde_s) * SR), int(hasta_s * SR)
        tramo = audio[a:b]
        if len(tramo) < SR:
            return None
        mono = tramo.mean(axis=1)[::4] if tramo.ndim == 2 else tramo[::4]   # 11 kHz alcanza
        espectro = np.abs(np.fft.rfft(mono * np.hanning(len(mono)))) ** 2
        f = np.fft.rfftfreq(len(mono), 4.0 / SR)
        bandas = np.array([espectro[f < 250].sum(), espectro[(f >= 250) & (f < 4000)].sum(),
                           espectro[f >= 4000].sum()]) + 1e-12
        perfil = bandas / bandas.sum()
        if len(cache) > 400:
            cache.clear()
        cache[clave] = perfil
        return perfil

    def _recomendar_punto(self, puntos, indice_b):
        indice, audio, ana, tramo = self._actual
        ruta = self.biblioteca[indice]["ruta"]
        largo = dj_motor.BEATS * 60.0 / ana["bpm"]
        env_a = self._envolventes(ruta)
        entrada = self._como_entra(indice_b)
        letra = self._letra.get(ruta, [])
        arreglos = dj_letra._arreglos(letra)
        nombre_b = self.biblioteca[indice_b]["titulo"]
        candidatos = self._frases_disponibles or [p["segundo"] for p in puntos]
        # frecuencias: cómo suena la intro de B (graves, medios, agudos) contra cada punto de A
        perfil_b = None
        audio_b = self.audio_en_memoria(indice_b)
        if audio_b is not None:
            ana_b = (self._anticipado.get(self.biblioteca[indice_b]["ruta"]) or {}).get("analisis") or {}
            inicio_b = ana_b.get("inicio_s", 0.0)
            perfil_b = self._bandas(audio_b, inicio_b, inicio_b + 12.0)
        mejor, mejor_puntaje, mejores_razones = None, -9.0, []
        for t in candidatos:
            a = self._fracciones_en(env_a, t, t + 0.5 * largo)
            parecido_bandas = None
            if perfil_b is not None:
                perfil_a = self._bandas(audio, t, t + 0.5 * largo)
                if perfil_a is not None:
                    parecido_bandas = 1.0 - min(1.0, float(np.abs(np.log(perfil_a / perfil_b)).sum()) / 3.0)
            voz_a = a["voz"] if a else dj_letra.cantando(letra, t, t + 0.5 * largo, arreglos=arreglos)
            bateria_a = a["bateria"] if a else 0.25
            puntaje, razones = 0.0, []
            if entrada["voz"] >= 0.2:                       # B entra cantando: que A no esté cantando
                puntaje += 2.0 * (1.0 - min(1.0, voz_a / 0.4))
                if voz_a < 0.15:
                    razones.append("la voz de esta descansa y la nueva entra cantando: no se pisan")
            else:                                            # B entra con música: A puede seguir cantando
                puntaje += 1.5 * min(1.0, voz_a / 0.3)
                if voz_a >= 0.2:
                    razones.append("esta sigue cantando sobre la intro de la nueva (voz continua)")
                else:
                    razones.append("la intro instrumental de la nueva entra limpia")
            if entrada["bateria"] < 0.12 and bateria_a >= 0.2:
                puntaje += 1.0
                razones.append("la batería de esta sostiene la intro de la nueva")
            if a and entrada.get("rms"):
                diferencia = abs(np.log((a["rms"] + 1e-9) / (entrada["rms"] + 1e-9)))
                puntaje += 1.0 - min(1.0, diferencia)
                if diferencia < 0.35:
                    razones.append("las dos con intensidad parecida")
            if letra and dj_letra.fin_de_verso(letra, t + 0.2 * largo, arreglos=arreglos):
                puntaje += 0.5
                razones.append("termina un verso")
            if any(p.get("break") and abs(p["segundo"] - t) < 1.0 for p in puntos):
                puntaje += 1.0                               # el Break del edit: hecho para cambiar ahí
                razones.append("es el Break del edit, hecho para cambiar")
            if parecido_bandas is not None:
                puntaje += 1.5 * parecido_bandas             # suenan parecido: el cambio no se nota
                if parecido_bandas >= 0.7:
                    razones.append(f"aquí suenan parecido ({100 * parecido_bandas:.0f} % en graves, medios y agudos)")
            puntaje -= 0.003 * (t - tramo["pos"] / SR)       # a igual puntaje, el más cercano
            if puntaje > mejor_puntaje:
                mejor, mejor_puntaje, mejores_razones = t, puntaje, razones
        if mejor is None:
            return puntos
        _pa, _pb, diferencia = dj_motor.relacion_tempo(ana["bpm"], self.biblioteca[indice_b]["bpm"])
        if diferencia > dj_motor.MAX_DIFERENCIA_TEMPO:
            # los tempos no calzan: no se encima nada, se corta con eco (no prometer voz continua)
            mejores_razones = [r for r in mejores_razones if "voz continua" not in r and "sostiene" not in r]
            mejores_razones.insert(0, "tempos muy distintos: corte limpio con eco")
        puntos = [p for p in puntos if abs(p["segundo"] - mejor) > 1.0]
        puntos.append({"segundo": mejor, "recomendado": True,
                       "motivo": f"★ recomendado para «{nombre_b}»: " + (", ".join(mejores_razones) or "el más limpio")
                                 + self._sufijo_rapida(mejor)})
        return sorted(puntos, key=lambda p: p["segundo"])[:4]

    def _puntos_de_cambio(self):
        """Dónde conviene cambiar en la canción que suena, desde ahora: inicios de frase a los que
        se llega a tiempo de preparar la mezcla. Hasta 3: el más cercano, donde la canción baja de
        intensidad (un respiro: buen lugar para entrar) y el final. [{segundo, motivo}]"""
        if self._actual is None:
            return []
        indice, audio, ana, tramo = self._actual
        ahora = tramo["pos"] / SR
        # se ofrecen desde 25 s adelante: si no alcanza el tiempo de separar con la IA, ese punto
        # se mezcla rápido por ecualizador (ver _preparar_siguiente), nunca al final
        lento = 25.0
        regiones = self._anticipado.get(self.biblioteca[indice]["ruta"], {}).get("regiones") or []
        beats, fase = ana["beats"], ana["fase"]
        largo = dj_motor.BEATS * 60.0 / ana["bpm"]

        def margen(t):  # cuánto antes hay que pedirlo: poco si ese tramo ya está separado
            a, b = int((t - 2.0) * SR), int((t + 2.0 * largo + 3.0) * SR)
            return 30.0 if any(r0 <= a and b <= r1 for r0, r1, _ in regiones) else lento

        frases = [float(beats[k]) for k in range(fase % 4, len(beats), dj_motor.FRASE)
                  if ahora + margen(beats[k]) <= beats[k] <= ana["fin_s"] - largo - 2.0]
        if not frases:
            return []
        # la letra: no ofrecer puntos donde la voz de A se apagaría a mitad de una frase cantada
        # (las recetas bajan la voz de A entre el 20 % y el 55 % de la transición)
        ruta = self.biblioteca[indice]["ruta"]
        letra, escuchada = self._letra.get(ruta, []), self._letra_hasta.get(ruta, 0.0)

        arreglos = dj_letra._arreglos(letra)

        def sobre_la_letra(t):
            """None si esa parte aún no se escuchó; si no, (corta_la_letra, termina_un_verso)."""
            a, b = t + 0.2 * largo, t + 0.55 * largo
            if b > escuchada:
                return None
            fin = next((t + x * largo for x in (0.2, 0.3, 0.4)
                        if dj_letra.fin_de_verso(letra, t + x * largo, arreglos=arreglos)), None)
            return dj_letra.cantando(letra, a, b, arreglos=arreglos) > 0.35 and fin is None, fin

        frases = [t for t in frases if not (sobre_la_letra(t) or (False,))[0]]
        self._frases_disponibles = frases[:24]  # para recomendar el punto según la canción elegida
        if not frases:
            return []

        def detalle(t):
            info = sobre_la_letra(t)
            if info is None or info[1] is None:
                return ""
            ultimas = dj_letra.ultimas_palabras(letra, info[1])
            return f" · termina un verso: «…{ultimas}»" if ultimas else " · la voz descansa"

        if self._energia_actual[0] != id(tramo):  # una vez por canción, no en cada refresco
            n = len(audio) // (SR // 2)
            bloques = np.square(audio[:n * (SR // 2)], dtype=np.float32).mean(axis=1).reshape(n, SR // 2)
            self._energia_actual = (id(tramo), np.sqrt(bloques.mean(axis=1)) + 1e-9)
        rms = self._energia_actual[1]
        ventana = max(1, int(8 * 60.0 / ana["bpm"] * 2))
        def energia(t):
            k = int(t * 2)
            return float(rms[k:k + ventana].mean()) if k < len(rms) else 1e-9
        media = float(np.median([energia(t) for t in frases]))
        def rapida(t):  # ese tramo aún no está separado y no da el tiempo: mezcla por ecualizador
            a, b = int((t - 2.0) * SR), int((t + 2.0 * largo + 3.0) * SR)
            lista = any(r0 <= a and b <= r1 for r0, r1, _ in regiones)
            falta = t - ahora
            return "" if lista or falta > self._tiempo_preparar + 5.0 else " · mezcla rápida (sin separar)"

        self._sufijo_rapida = rapida
        puntos = [{"segundo": frases[0], "motivo": "el más cercano (inicio de frase)" + detalle(frases[0]) + rapida(frases[0])}]
        respiro = min(frases[1:-1] or frases, key=energia)
        con_break = "break" in (self.biblioteca[indice].get("etiquetas") or ())
        if respiro != frases[0] and energia(respiro) < (0.9 if con_break else 0.8) * media:
            # en los edits «Break» la bajada está hecha a propósito para cambiar a mitad de canción
            puntos.append({"segundo": respiro, "break": con_break,
                           "motivo": ("el Break del edit: hecho para cambiar a mitad de canción" if con_break else
                                      "la canción baja de intensidad: buen momento para entrar") + detalle(respiro)})
        if frases[-1] not in (p["segundo"] for p in puntos):
            salida = self.biblioteca[indice].get("salida")
            puntos.append({"segundo": frases[-1], "motivo": "al final, en su última frase" + (
                " (el outro del edit es solo ritmo: mezcla larga)" if salida == "ritmo" else
                " (termina en acapella: su voz sobre la nueva)" if salida == "voz" else "")})
        return sorted(puntos, key=lambda p: p["segundo"])

    def _preparar_siguiente(self, indice, audio_a, ana_a, tramo_a, parar, indice_b=None, entrar_s=None):
        """Elige B (o usa la que pidió el DJ), arma la transición (al final, o desde entrar_s) y la
        encola. Devuelve el tramo de B, o None si no hay más."""
        elegida = indice_b
        for _intento in range(1 if elegida is not None else 4):
            if parar.is_set():
                return None
            indice_b = elegida if elegida is not None else self._elegir(indice, ana_a["bpm"])
            if indice_b is None:
                return None
            cancion_b = self.biblioteca[indice_b]
            self.siguiente = cancion_b["titulo"]
            self.mensaje = f"Preparando la mezcla con «{cancion_b['titulo']}»..."
            self._al_evento("estado", "")
            try:
                inicio = time.perf_counter()
                audio_b, ana_b = self._cargar(indice_b)
                pesos, beats, salir_s = pesos_recetas(), dj_motor.BEATS, None
                if self.estilo:  # mezclar como el DJ del que se aprendió
                    beats = self.estilo["beats_motor"]
                    # cuánto deja sonar cada canción (mínimo 50 s: hay que alcanzar a preparar la mezcla)
                    salir_s = tramo_a["desde_s"] + max(self.estilo["segundos_por_cancion"], 50.0)
                    t = self.estilo["tecnicas"]
                    gusto = {"eco": 0.3 + 2 * t["corte"], "cambio_de_bajo": 0.3 + 2 * t["graves"],
                             "mezcla_larga": 0.3 + t["fundido"] + t["graves"],
                             "sin_bateria": 0.3 + t["graves"] + t["fundido"], "voz_sobre_ritmo": 0.3 + 2 * t["fundido"]}
                    pesos = {r: pesos.get(r, 0.5) * g for r, g in gusto.items()}
                # las versiones de DJ (IO, Acapella, Coro...) dicen cómo conviene el cambio
                a_mitad = entrar_s is not None and entrar_s < ana_a["fin_s"] - 40.0
                por_version, beats_version, motivo_version = dj_versiones.receta_para(
                    self.biblioteca[indice], cancion_b, a_mitad=a_mitad)
                bpm_a_lib, bpm_b_lib = self.biblioteca[indice].get("bpm"), cancion_b.get("bpm")
                if beats_version and not self.estilo and bpm_a_lib and bpm_b_lib                         and dj_motor.compatibles(bpm_a_lib, bpm_b_lib):
                    beats = beats_version   # el largo que pide el edit, solo si los tempos se pueden igualar
                if entrar_s is not None:  # el DJ eligió dónde cambiar: el ritmo de A se mide ahí
                    # la medición fina del ritmo cubre 60 s que terminan en salir_s: tiene que incluir
                    # el punto elegido (si la mezcla es más larga, planear() la acorta para que quepa)
                    salir_s = entrar_s + min(2.0 * beats * 60.0 / ana_a["bpm"], 50.0) + 3.0
                # el ritmo se vuelve a medir, fino, justo donde se mezcla (final de A, inicio de B),
                # y el juez (IA entrenada) elige la lectura del ritmo de B que va a quedar en ritmo
                caracteristicas, nota_juez = None, None
                try:
                    fin_a, opciones = dj_juez.candidatos(audio_a, ana_a, audio_b, ana_b,
                                                         self.biblioteca[indice], cancion_b, salir_s)
                    ini_b, nota_juez = dj_juez.elegir(fin_a, opciones)
                    caracteristicas = next(c for o, c in opciones if o is ini_b)
                except Exception:  # noqa: BLE001
                    fin_a, ini_b = dj_motor.afinar(audio_a, ana_a, audio_b, ana_b, salir_s)
                ligero = not self.equipo.get("separar_con_ia", True)  # equipo modesto: sin IA de separación
                regiones_a = self._anticipado.get(self.biblioteca[indice]["ruta"], {}).get("regiones")
                regiones_b = self._anticipado.get(cancion_b["ruta"], {}).get("regiones")
                if entrar_s is not None and not (regiones_a and regiones_b):
                    # el DJ eligió un punto cercano y lo lento no está hecho: mezcla rápida (por
                    # ecualizador) en ese punto, antes que esperar al final de la canción
                    falta = entrar_s - tramo_a["pos"] / SR
                    if falta < self._tiempo_preparar + 5.0:
                        ligero = True
                if ligero:
                    pesos = dict(pesos or {})
                    pesos = {r: (pesos.get(r, 0.5) if r in dj_motor.RECETAS_LIGERAS else 0.0)
                             for r in dj_motor.SINCRONIZADAS}
                # si el juez no está seguro de que el ritmo calce, no se sincroniza: corte limpio
                plan = dj_motor.planear(fin_a, ini_b, self._rng, pesos, beats=beats, salir_s=salir_s,
                                        entrar_s=entrar_s,
                                        sincronizar=nota_juez is None or nota_juez >= dj_motor.NOTA_MINIMA,
                                        nota=nota_juez)
                if plan["sincronizada"] and min(dj_motor.grillas_confiables(
                        audio_a, fin_a, audio_b, ini_b, plan)) < dj_motor.GRILLA_MINIMA:
                    # el ritmo medido no calza con la música justo donde se mezcla: corte limpio
                    plan = dj_motor.planear(fin_a, ini_b, self._rng, pesos, beats=beats, salir_s=salir_s,
                                            entrar_s=entrar_s, sincronizar=False)
                self._aplicar_version(plan, por_version, motivo_version, ligero)
                plan["nota_juez"] = nota_juez
                plan["ligero"] = ligero
                plan["regiones_a"] = self._anticipado.get(self.biblioteca[indice]["ruta"], {}).get("regiones")
                plan["regiones_b"] = self._anticipado.get(cancion_b["ruta"], {}).get("regiones")
                sin_anticipar = not plan["regiones_a"] or not plan["regiones_b"]
                # la última elección del DJ interrumpe lo que se esté preparando (aunque fuera otra
                # elección suya): si cambia de idea, se atiende la nueva al instante
                interrumpir = (lambda: parar.is_set() or self._pedido is not None or self._ya is not None)
                resultado = dj_motor.preparar(audio_a, fin_a, audio_b, ini_b, plan, cancelado=interrumpir)
                if resultado is None:
                    return None
            except Exception as error:
                import traceback
                registrar_error(f"mezcla con «{cancion_b['titulo']}»", traceback.format_exc())
                cancion_b["error"] = str(error)
                self._al_evento("aviso", f"No se pudo mezclar con «{cancion_b['titulo']}»: {error}")
                continue

            self._sonadas.add(indice_b)
            self._anotar_eleccion(indice, indice_b)
            a = self.biblioteca[indice]
            registro = {"fecha": time.strftime("%Y-%m-%d %H:%M:%S"), "a": a["titulo"], "b": cancion_b["titulo"],
                        "bpm_a": round(ana_a["bpm"], 2), "bpm_b": round(ana_b["bpm"], 2),
                        "camelot_a": a["camelot"], "camelot_b": cancion_b["camelot"],
                        "genero_a": a["genero"], "genero_b": cancion_b["genero"],
                        "energia_a": a["energia"], "energia_b": cancion_b["energia"],
                        "receta": plan["receta"], "sincronizada": plan["sincronizada"], "beats": plan["beats"],
                        "estilo": bool(self.estilo), "nota_juez": nota_juez,
                        "version_a": a.get("version"), "version_b": cancion_b.get("version")}
            registro.update(self._situacion(plan, a, cancion_b, a_mitad))
            self._caracteristicas_de[id(registro)] = (caracteristicas, cancion_b["titulo"])
            nombre = dj_motor.RECETAS[plan["receta"]]["nombre"]
            if plan.get("motivo_version") and plan["receta"] == plan.get("receta_version"):
                nombre += f" — {plan['motivo_version']}"
            tramo_mezcla = {"tipo": "mezcla", "indice": indice_b, "titulo": f"{a['titulo']}  →  {cancion_b['titulo']}",
                            "audio": resultado["mezcla"], "pos": 0, "fin": len(resultado["mezcla"]),
                            "registro": registro, "receta": nombre}
            tramo_b = self._tramo_cancion(indice_b, audio_b, desde=resultado["b_continua"])
            tramo_b["analisis"] = ana_b
            if self._ya is not None:  # mientras tanto el DJ apretó «Mezclar ya»: no se pisa
                self._sonadas.discard(indice_b)
                return None
            with self._candado:
                a_tiempo = bool(self._tramos) and self._tramos[0] is tramo_a and tramo_a["pos"] < plan["a0"] - SR // 2
                if a_tiempo:
                    tramo_a["fin"] = plan["a0"]
                    self._tramos = [tramo_a, tramo_mezcla, tramo_b]
                else:  # la canción ya pasó el punto de mezcla: fundido corto al final de A, nunca de golpe
                    tramo_b["pos"] = int(ana_b["inicio_s"] * SR)
                    self._tramos = self._tramos[:1] + [tramo_b]
                    actual = self._tramos[0]
                    fin_a = min(int(ana_a["fin_s"] * SR), len(audio_a))
                    largo = 6 * SR
                    if actual is tramo_a and tramo_a["pos"] < fin_a - largo - SR // 2 and \
                            tramo_b["pos"] + largo < len(audio_b):
                        t = np.linspace(0.0, 0.5 * np.pi, largo, dtype=np.float32)[:, None]
                        fundido = (audio_a[fin_a - largo:fin_a] * np.cos(t)
                                   + audio_b[tramo_b["pos"]:tramo_b["pos"] + largo] * np.sin(t))
                        tramo_a["fin"] = fin_a - largo
                        tramo_b["pos"] += largo
                        registro["receta"], registro["sincronizada"] = "fundido_corto", False
                        tramo_fundido = {"tipo": "mezcla", "indice": indice_b, "audio": fundido.astype(np.float32),
                                         "titulo": tramo_mezcla["titulo"], "pos": 0, "fin": largo,
                                         "registro": registro, "receta": "Fundido corto"}
                        self._tramos = [tramo_a, tramo_fundido, tramo_b]
            segundos = time.perf_counter() - inicio
            if sin_anticipar:  # el copiloto ofrece puntos a los que se llega a tiempo de preparar
                self._tiempo_preparar = 0.7 * self._tiempo_preparar + 0.3 * segundos
            self.mensaje = (f"Lista: «{nombre}» ({segundos:.0f} s en prepararla)" if a_tiempo
                            else "La mezcla no llegó a tiempo: la siguiente entra directa.")
            self._al_evento("estado", "")
            return tramo_b
        return None

    def _callback(self, salida, cuadros, _tiempo, _estado):
        """Hilo de audio: copia lo que toca del tramo actual y pasa al siguiente cuando se acaba."""
        salida.fill(0.0)
        escritos = 0
        try:
            with self._candado:
                while escritos < cuadros and self._tramos:
                    tramo = self._tramos[0]
                    k = min(cuadros - escritos, tramo["fin"] - tramo["pos"])
                    if k <= 0:
                        self._tramos.pop(0)
                        continue
                    if tramo["tipo"] == "mezcla" and tramo["pos"] == 0:
                        self._ultima_mezcla = tramo["registro"]
                    salida[escritos:escritos + k] = tramo["audio"][tramo["pos"]:tramo["pos"] + k]
                    tramo["pos"] += k
                    escritos += k
            np.clip(salida, -1.0, 1.0, out=salida)
            self.nivel = (float(np.abs(salida[:, 0]).max()), float(np.abs(salida[:, 1]).max()))
        except Exception:
            salida.fill(0.0)

    # ---------- controles ----------

    def preescuchar(self):
        """Hace sonar la mezcla ya preparada SOLO por los auriculares, como un DJ antes de lanzarla.
        El público sigue escuchando la canción. Devuelve False si no hay mezcla lista o salida."""
        if self.salida_auriculares is None or self.salida_auriculares == self.salida_publico:
            return False
        with self._candado:
            mezcla = next((t for t in self._tramos if t["tipo"] == "mezcla"), None)
        if mezcla is None:
            return False
        sd.play(mezcla["audio"], SR, device=self.salida_auriculares)
        return True

    @staticmethod
    def parar_preescucha():
        sd.stop()  # detiene solo la pre-escucha: la salida del público es otro stream

    def mezclar_ahora(self, indice_b=None, _reintento=False):
        """«Mezclar ya»: la transición empieza en el próximo «uno» de compás (unos segundos), con
        la canción elegida, la que ya estaba lista o la primera recomendada. Usa lo que ya está
        separado por adelantado; si no hay, cambia el bajo por ecualizador (instantáneo).
        Devuelve el título de la que entra, o None si no se pudo."""
        with self._candado:
            if not self._tramos or self._tramos[0]["tipo"] != "cancion":
                return None
            tramo_a = self._tramos[0]
            en_cola = next((t for t in self._tramos[1:] if t["tipo"] == "cancion"), None)
        indice_a, ana_a = tramo_a["indice"], tramo_a.get("analisis")
        if ana_a is None:
            return None
        if indice_b is None or indice_b == indice_a or indice_b in self._sonadas and                 (en_cola is None or indice_b != en_cola["indice"]):
            indice_b = en_cola["indice"] if en_cola else next((r["indice"] for r in self.recomendar(1)), None)
        if indice_b is None or indice_b == indice_a:
            return None
        audio_a = tramo_a["audio"]
        inicio_reloj = time.time()
        audio_b, ana_b = self._cargar(indice_b)
        ahora = tramo_a["pos"] / SR
        _nota = None
        try:  # el ritmo, medido fino donde se mezcla; el juez dice si de verdad calza
            la, opciones = dj_juez.candidatos(audio_a, ana_a, audio_b, ana_b, self.biblioteca[indice_a],
                                              self.biblioteca[indice_b], salir_s=ahora + 52.0)
            lb, _nota = dj_juez.elegir(la, opciones)
        except Exception:  # noqa: BLE001
            la, lb = ana_a, ana_b
        # lo que tarda en armarse (medido la vez anterior): entra en el compás siguiente a eso
        entrar = tramo_a["pos"] / SR + getattr(self, "_demora_ya", 3.0)
        _receta, _beats, _motivo = dj_versiones.receta_para(self.biblioteca[indice_a], self.biblioteca[indice_b],
                                                             a_mitad=entrar < ana_a["fin_s"] - 40.0)
        plan = dj_motor.planear(la, lb, self._rng, {"sin_bateria": 0, "voz_sobre_ritmo": 0, "eco": 0.2},
                                beats=(_beats if _beats and dj_motor.compatibles(
                                    self.biblioteca[indice_a].get("bpm") or ana_a["bpm"],
                                    self.biblioteca[indice_b].get("bpm") or 1.0) else dj_motor.BEATS),
                                entrar_s=entrar, al_compas=True,
                                sincronizar=_nota is None or _nota >= dj_motor.NOTA_MINIMA, nota=_nota)
        if plan["sincronizada"] and min(dj_motor.grillas_confiables(audio_a, la, audio_b, lb, plan))                 < dj_motor.GRILLA_MINIMA:
            plan = dj_motor.planear(la, lb, self._rng, {"eco": 0.2}, entrar_s=entrar, al_compas=True,
                                    sincronizar=False)
        plan["nota_juez"] = _nota
        _ligero = not (dj_motor._de_regiones(self._anticipado.get(self.biblioteca[indice_a]["ruta"], {}).get("regiones"),
                                             max(0, plan["a0"] - SR), plan["a1"] + SR)
                       and self._anticipado.get(self.biblioteca[indice_b]["ruta"], {}).get("regiones"))
        self._aplicar_version(plan, _receta, _motivo, _ligero)
        regiones_a = self._anticipado.get(self.biblioteca[indice_a]["ruta"], {}).get("regiones")
        regiones_b = self._anticipado.get(self.biblioteca[indice_b]["ruta"], {}).get("regiones")
        plan["regiones_a"], plan["regiones_b"] = regiones_a, regiones_b
        plan["ligero"] = not (dj_motor._de_regiones(regiones_a, max(0, plan["a0"] - SR), plan["a1"] + SR)
                              and regiones_b)
        resultado = dj_motor.preparar(audio_a, la, audio_b, lb, plan)
        self._demora_ya = float(min(15.0, max(2.0, 1.5 * (time.time() - inicio_reloj))))
        cancion_b = self.biblioteca[indice_b]
        a = self.biblioteca[indice_a]
        registro = {"fecha": time.strftime("%Y-%m-%d %H:%M:%S"), "a": a["titulo"], "b": cancion_b["titulo"],
                    "receta": plan["receta"], "sincronizada": plan["sincronizada"], "beats": plan["beats"],
                    "ya": True}
        registro.update(self._situacion(plan, a, cancion_b, entrar < ana_a["fin_s"] - 40.0))
        nombre = dj_motor.RECETAS[plan["receta"]]["nombre"]
        tramo_mezcla = {"tipo": "mezcla", "indice": indice_b, "titulo": f"{a['titulo']}  →  {cancion_b['titulo']}",
                        "audio": resultado["mezcla"], "pos": 0, "fin": len(resultado["mezcla"]),
                        "registro": registro, "receta": nombre}
        tramo_b = self._tramo_cancion(indice_b, audio_b, desde=resultado["b_continua"])
        tramo_b["analisis"] = ana_b
        with self._candado:
            sigue_a = bool(self._tramos) and self._tramos[0] is tramo_a
            listo = sigue_a and tramo_a["pos"] < plan["a0"]
            if listo:
                tramo_a["fin"] = plan["a0"]
                self._tramos = [tramo_a, tramo_mezcla, tramo_b]
        if not listo:
            # tardó más de lo calculado y el compás ya pasó: otra vez, con la demora ya medida
            if sigue_a and not _reintento:
                return self.mezclar_ahora(indice_b, _reintento=True)
            return None
        if en_cola is not None and en_cola["indice"] != indice_b:
            self._sonadas.discard(en_cola["indice"])
        self._sonadas.add(indice_b)
        self._ya = tramo_b  # el bucle principal sigue desde esta
        self.siguiente = cancion_b["titulo"]
        if plan.get("motivo_version") and plan["receta"] == plan.get("receta_version"):
            nombre += f" — {plan['motivo_version']}"
        self.mensaje = f"Cambiando ya: «{nombre}» en {plan['a0'] / SR - ahora:.0f} s"
        self._al_evento("estado", "")
        return cancion_b["titulo"]

    def mezclar_ya(self):
        """Salta a 5 s antes de la mezcla, si ya está lista."""
        with self._candado:
            if len(self._tramos) >= 2 and self._tramos[0]["tipo"] == "cancion" and self._tramos[1]["tipo"] == "mezcla":
                tramo = self._tramos[0]
                tramo["pos"] = max(tramo["pos"], tramo["fin"] - 5 * SR)
                return True
        return False

    def calificar(self, voto):
        """Guarda tu voto (+1 / -1) para la última transición que sonó. Devuelve su descripción o None."""
        registro = self._ultima_mezcla
        if registro is None:
            return None
        os.makedirs(dj_analisis.CARPETA_DATOS, exist_ok=True)
        with open(RUTA_VOTOS, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(registro, voto=voto), ensure_ascii=False) + "\n")
        caracteristicas, cancion_b = self._caracteristicas_de.get(id(registro), (None, None))
        if caracteristicas:  # el voto se vuelve un ejemplo para reentrenar al juez
            import dj_entrenar
            dj_entrenar.guardar_voto(caracteristicas, cancion_b, voto)
            if len(dj_entrenar.leer_votos()) % 10 == 0:  # cada 10 votos aprende tu gusto (en segundo plano)
                threading.Thread(target=self._reentrenar_juez, daemon=True).start()
        self._ultima_mezcla = None  # un voto por transición
        return f"{registro['a']} → {registro['b']}"

    @staticmethod
    def _reentrenar_juez():
        try:
            from threadpoolctl import threadpool_limits
            with threadpool_limits(limits=1):
                dj_juez.entrenar(dj_juez.rutas_ejemplos(), dj_juez.votos_guardados())
        except Exception:  # noqa: BLE001
            pass

    def estado(self):
        """Foto para la interfaz: qué suena, por dónde va y qué viene."""
        with self._candado:
            if not self._tramos:
                return {"sonando": False, "mensaje": self.mensaje, "siguiente": self.siguiente,
                        "puede_votar": self._ultima_mezcla is not None}
            t = self._tramos[0]
            mezcla_lista = len(self._tramos) >= 2 and self._tramos[1]["tipo"] == "mezcla"
            c = self.biblioteca[t["indice"]] if t["indice"] < len(self.biblioteca) else {}
            return {"sonando": True, "tipo": t["tipo"], "titulo": t["titulo"], "indice": t["indice"],
                    "genero": c.get("genero"), "artista": c.get("artista"), "bloque": self._bloque_de.get(t["indice"], self._bloque),
                    "pos_s": t["pos"] / SR, "fin_s": t["fin"] / SR, "total_s": len(t["audio"]) / SR,
                    "receta": t.get("receta"), "siguiente": self.siguiente, "mensaje": self.mensaje,
                    "mezcla_lista": mezcla_lista and t["tipo"] == "cancion",
                    "puede_votar": self._ultima_mezcla is not None,
                    "indice_siguiente": next((x["indice"] for x in self._tramos[1:] if x["tipo"] == "cancion"),
                                             (self._pedido or {}).get("indice")),
                    "mezcla_desde_s": (self._tramos[0]["fin"] / SR) if mezcla_lista else None}
