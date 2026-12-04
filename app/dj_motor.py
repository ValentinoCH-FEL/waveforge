"""
dj_motor.py — arma la transición entre dos canciones usando sus pistas (stems). Sin Tkinter.

Idea: en vez de bajar una canción y subir la otra, se intercambian pistas compás a compás
(el bajo de B reemplaza al de A, la batería de A se corta, la voz de A queda sobre el ritmo
de B...). Para gastar poco, la IA separa SOLO el tramo de la transición de cada canción
(~16-20 s), no las canciones enteras.

  1. planear(): elige en qué beat de A empieza la mezcla (cerca del final, en un "uno" de
     compás), en qué beat entra B y con qué receta.
  2. preparar(): separa los dos tramos, alinea B beat por beat con A (cambiando su velocidad,
     como el pitch de un plato: sin artefactos) y aplica la receta.
  3. Después de la mezcla, B vuelve suave a su velocidad original.
"""

import numpy as np

import separador
from dj_analisis import SR

BEATS = 32                    # largo de la transición: 8 compases
BEATS_CORTO = 16              # transición corta cuando el ritmo no calza seguro: 4 compases
MAX_DIFERENCIA_TEMPO = 0.06   # hasta ±6 % se igualan los tempos; más, corte con eco
# (probado 10 % el 1/12: la nueva suena acelerada y luego se nota cómo vuelve a su velocidad)
NOTA_SEGURA = 1.4             # nota del juez desde la que el ritmo calza seguro (para encimar canciones completas)
NOTA_MINIMA = 1.2             # por debajo, ni se sincroniza: corte limpio
SEGUNDOS_VUELTA = 8.0         # lo que tarda B en volver a su velocidad original
_MARGEN = SR                  # audio extra a cada lado del tramo que se separa (contexto para la IA)
_E = 1.0 / BEATS              # un "corte" dura un beat entero: cambia en el beat, pero sin chasquido
FRASE = 16                    # las mezclas empiezan al inicio de una frase (4 compases), como un DJ

# Las seis pistas de Demucs. «otros» es todo lo demás: en salsa, sobre todo los metales
# (trompetas y trombones), además de congas, violines y teclados.
STEMS = ("voz", "bateria", "bajo", "guitarra", "piano", "otros")
MELODICOS = ("guitarra", "piano", "otros")   # los que pueden hacer de puente entre dos canciones
NOMBRE_INSTRUMENTO = {"guitarra": "guitarra", "piano": "piano", "otros": "metales"}


def _corte(f): return [(0, 1), (f, 1), (f + _E, 0), (1, 0)]
def _entra(f): return [(0, 0), (f, 0), (f + _E, 1), (1, 1)]
def _baja(f0, f1): return [(0, 1), (f0, 1), (f1, 0), (1, 0)]
def _sube(f0, f1): return [(0, 0), (f0, 0), (f1, 1), (1, 1)]


# Cada receta dice, para cada pista de A y de B, su volumen a lo largo de la transición (0 a 1).
# Reglas comunes: A empieza completa y termina en silencio; B empieza en silencio y termina
# completa; las dos voces nunca suenan juntas; los cortes secos caen en inicio de compás.
RECETAS = {
    # La de los DJs de club: las dos suenan juntas 8 compases; los bajos se cambian en el "uno"
    # de la mitad (nunca suenan dos bajos a la vez) y las voces no se pisan.
    "mezcla_larga": {
        "nombre": "Mezcla larga",
        "A": {"bateria": _baja(.5, 1), "bajo": _corte(.5), "voz": _baja(.25, .5), "otros": _baja(.375, 1)},
        "B": {"bateria": _sube(0, .5), "bajo": _entra(.5), "voz": _sube(.5, .625), "otros": _sube(0, .625)},
    },
    "cambio_de_bajo": {
        "nombre": "Cambio de bajo",
        "A": {"bateria": _corte(.5), "bajo": _corte(.5), "voz": _baja(.25, .5), "otros": _baja(.5, 1)},
        "B": {"bateria": _entra(.5), "bajo": _entra(.5), "voz": _entra(.75), "otros": _sube(0, .5)},
    },
    "sin_bateria": {
        "nombre": "Quitar la batería",
        "A": {"bateria": _corte(.25), "bajo": _baja(.5, .75), "voz": _baja(.5, .75), "otros": _baja(.5, 1)},
        "B": {"bateria": _entra(.5), "bajo": _entra(.75), "voz": _sube(.875, 1), "otros": _sube(.25, .75)},
    },
    "voz_sobre_ritmo": {
        "nombre": "Voz de A sobre el ritmo de B",
        "A": {"bateria": _corte(.25), "bajo": _corte(.25), "voz": _baja(.75, 1), "otros": _baja(0, .25)},
        "B": {"bateria": _entra(.25), "bajo": _entra(.25), "voz": _sube(.95, 1), "otros": _sube(.25, .5)},
    },
    "eco": {
        "nombre": "Corte con eco",
        "eco": .5,
        "A": {s: _corte(.5) for s in STEMS},
        "B": {"bateria": _entra(.25), "bajo": _entra(.5), "voz": _entra(.5), "otros": _entra(.5)},
    },
    # para versiones de DJ con acapella al inicio («Intro Acapella», «In Aca»): la voz de B entra
    # sola sobre el ritmo de A (la voz de A ya se fue) y en el compás 7 el ritmo cambia de golpe al de B
    "entrada_acapella": {
        "nombre": "Acapella de la nueva sobre el ritmo",
        "A": {"bateria": _corte(.75), "bajo": _corte(.75), "voz": _baja(0, .125), "otros": _baja(.125, .5)},
        "B": {"bateria": _entra(.75), "bajo": _entra(.75), "voz": _sube(.125, .25), "otros": _sube(.5, .75)},
    },
    # a mitad de canción con edits de DJ: el cambio va de frente, en el «uno» del compás, a tempo
    # (los edits ya traen sus subidas y efectos: no hace falta encimarlas)
    "corte_directo": {
        "nombre": "Cambio directo al compás",
        "A": {s: _corte(.5) for s in STEMS},
        "B": {s: _entra(.5) for s in STEMS},
    },
    # el ritmo cambia de golpe en el «uno» (si A está cantando, preparar() deja su voz encima
    # hasta que B cante: ver _voz_continua)
    "cambio_al_uno": {
        "nombre": "Cambio en el uno",
        "A": {s: _corte(0.0) for s in STEMS},
        "B": {s: _sube(0.0, _E) for s in STEMS},
    },
    # sin igualar tempos (canciones de velocidades muy distintas): A se va con eco y B entra de golpe
    "eco_libre": {
        "nombre": "Corte con eco (tempos distintos)",
        "eco": .5,
        "A": {s: _corte(.5) for s in STEMS},
        "B": {s: _entra(.5) for s in STEMS},
    },
}
# El loop de los DJ: el primer compás de A se repite y cada vez más corto (4 beats, 2, 1, ½, ¼),
# con un filtro que le va quitando los graves; la tensión sube y B entra entera en el «uno».
# Sirve cuando B entra directo con todo (coro, hype, drop). Ver _loop_que_se_achica.
RECETAS["loop"] = {"nombre": "Loop que se achica", "loop": True,
                   "A": {s: [(0, 0), (1, 0)] for s in STEMS}, "B": {s: [(0, 0), (1, 0)] for s in STEMS}}
TRAMOS_LOOP = (4, 2, 2, 1, 1, 1, 1) + (0.5,) * 4 + (0.25,) * 8   # en beats: suman 16 (4 compases)
# No se elige al azar: preparar() la arma sola cuando B empieza sin batería (ver _puente_de_bateria).
RECETAS["puente_bateria"] = {"nombre": "Puente de batería", "A": {}, "B": {}}
RECETAS["puente_instrumento"] = {"nombre": "Puente de instrumento", "A": {}, "B": {}}
RECETAS["voz_continua"] = {"nombre": "Voz continua", "A": {}, "B": {}}
RECETAS["relevo_voces"] = {"nombre": "Relevo de voces (la nueva canta cuando termina la estrofa)", "A": {}, "B": {}}
SINCRONIZADAS = ("mezcla_larga", "cambio_de_bajo", "sin_bateria", "voz_sobre_ritmo", "eco")
# Cuánto se usa cada una antes de tener votos: las suaves, más; el corte con eco es para variar.
PREFERENCIA = {"mezcla_larga": 3.0, "cambio_de_bajo": 2.0, "sin_bateria": 1.5, "voz_sobre_ritmo": 1.0, "eco": 0.3}


class ErrorMezcla(Exception):
    pass


def relacion_tempo(bpm_a, bpm_b):
    """Cómo calzar los beats de A y B. El análisis a veces cuenta el doble o la mitad de beats
    (una salsa a 95 y otra a 190 BPM llevan el mismo pulso), así que se prueba 1:1, 1:2 y 2:1.
    Devuelve (paso_a, paso_b, diferencia): usar un beat de cada paso_a en A y de cada paso_b en B."""
    opciones = [(1, 1, bpm_b / bpm_a), (1, 2, bpm_b / (2 * bpm_a)), (2, 1, 2 * bpm_b / bpm_a)]
    paso_a, paso_b, r = min(opciones, key=lambda o: abs(np.log(o[2])))
    return paso_a, paso_b, abs(r - 1.0)


def compatibles(bpm_a, bpm_b):
    return relacion_tempo(bpm_a, bpm_b)[2] <= MAX_DIFERENCIA_TEMPO


def afinar(audio_a, ana_a, audio_b, ana_b, salir_s=None):
    """Mide de nuevo el ritmo solo donde se mezcla: el final de A y el inicio de B (60 s cada
    uno). Devuelve copias de los análisis con esos beats, más precisos que los de toda la
    canción. Si la medición falla, se usan los originales."""
    import dj_analisis

    fin_a = ana_a["fin_s"] if salir_s is None else min(salir_s, ana_a["fin_s"])
    local_a, local_b = dict(ana_a), dict(ana_b)
    try:
        g = dj_analisis.grilla_local(audio_a, fin_a - 60.0, fin_a + 0.5, ana_a["bpm"])
        local_a.update(bpm=g["bpm"], beats=g["beats"], fase=g["fase"], calce=g["calce"])
    except Exception:  # noqa: BLE001
        pass
    desde_b, hasta_b = ana_b["inicio_s"], ana_b["inicio_s"] + 60.0
    try:
        propia = dj_analisis.grilla_local(audio_b, desde_b, hasta_b, ana_b["bpm"])
        mejor = propia
        # En salsa y música en vivo el detector a veces cuenta 3 golpes donde hay 2 (o 4 por 3).
        # Como un DJ que prueba si B "entra" al tempo de A: si la grilla al tempo de A (o su
        # doble o mitad) calza casi igual de bien con los golpes de B, se usa esa.
        if not compatibles(local_a["bpm"], propia["bpm"]):
            for factor in (1.0, 2.0, 0.5):
                objetivo = local_a["bpm"] * factor
                if not 60.0 <= objetivo <= 200.0:
                    continue
                g = dj_analisis.grilla_local(audio_b, desde_b, hasta_b, objetivo)
                if compatibles(local_a["bpm"], g["bpm"]) and g["calce"] >= 0.85 * propia["calce"] and \
                        (mejor is propia or g["calce"] > mejor["calce"]):
                    mejor = g
        local_b.update(bpm=mejor["bpm"], beats=mejor["beats"], fase=mejor["fase"], calce=mejor["calce"])
    except Exception:  # noqa: BLE001
        pass
    return local_a, local_b


def planear(ana_a, ana_b, rng, pesos=None, beats=BEATS, salir_s=None, entrar_s=None, al_compas=False,
            sincronizar=True, nota=None, cambio_voz_s=None, voz_b_s=None, inicio_min_s=None):
    """Decide dónde y cómo mezclar. Devuelve un plan (dict) o lanza ErrorMezcla si no hay lugar.
    beats: largo de la transición. salir_s: segundo de A donde debe terminar la mezcla (estilo
    aprendido de un DJ que cambia rápido); por defecto, cerca del final de la canción.
    Relevo de voces (nunca queda sin nadie cantando): cambio_voz_s es el segundo de A donde
    termina su estrofa y voz_b_s el segundo de B donde empieza a cantar. La intro de B arranca
    debajo de la estrofa de A, calculada para que B cante justo cuando A termina; si la intro de B
    es más larga de lo que cabe, se salta su comienzo. inicio_min_s: la mezcla no puede empezar
    antes (lo que tarda en prepararse)."""
    beats_a, beats_b = ana_a["beats"], ana_b["beats"]
    paso_a, paso_b, diferencia = relacion_tempo(ana_a["bpm"], ana_b["bpm"])
    sincronizada = diferencia <= MAX_DIFERENCIA_TEMPO and sincronizar
    if not sincronizada:
        # el loop que se achica dura siempre 4 compases (TRAMOS_LOOP): más largo dejaba de sonar a
        # loop y repetía frases enteras de A
        paso_a = paso_b = 1
        beats = min(beats, int(sum(TRAMOS_LOOP)))
    elif diferencia > 0.06:
        # tempos bastante distintos: estirados calzan, pero en una mezcla larga se van corriendo de
        # a poco (medido: 64 beats se desfasan, 16 no). Mezcla corta, de 4 compases
        beats = min(beats, 16)
    elif diferencia > 0.03:
        beats = min(beats, 32)
    if sincronizada and nota is not None and nota < NOTA_SEGURA:
        # el ritmo calza, pero no seguro: las grillas se van corriendo con los compases, así que
        # la mezcla dura poco (4 compases) para que no alcance a desfasarse
        beats = min(beats, BEATS_CORTO)
    # A: la mezcla termina ~1 s antes de que se acabe la música, y empieza al inicio de una
    # frase (cada 16 beats desde un "uno"); si no cabe, al menos en un "uno" de compás
    limite = ana_a["fin_s"] - 1.0 if salir_s is None else min(salir_s, ana_a["fin_s"] - 1.0)
    i_fin = int(np.searchsorted(beats_a, limite)) - 1
    if entrar_s is not None:
        # el DJ eligió dónde: la mezcla empieza en el primer inicio de frase (o de compás) desde ahí
        i0 = int(np.searchsorted(beats_a, entrar_s))
        # «ya»: en el próximo «uno» de compás; si no, en el próximo inicio de frase
        for bloque in ((4,) if al_compas else (FRASE * paso_a, 4)):
            candidato = i0 + (ana_a["fase"] - i0) % bloque
            if candidato + beats * paso_a < len(beats_a):
                i0 = candidato
                break
    else:
        i0 = i_fin - beats * paso_a
        for bloque in (FRASE * paso_a, 4):
            candidato = i0 - (i0 - ana_a["fase"]) % bloque
            if candidato >= 8:
                i0 = candidato
                break
    # B: entra en su primer "uno" con música
    j0 = int(np.searchsorted(beats_b, ana_b["inicio_s"]))
    j0 += (ana_b["fase"] - j0) % 4
    voz_alineada = None
    if cambio_voz_s is not None and voz_b_s is not None:
        i0_v, j0_v, voz_alineada, largo_v = _alinear_voces(ana_a, ana_b, j0, beats, paso_a, paso_b,
                                                           sincronizada, cambio_voz_s, voz_b_s, inicio_min_s)
        if voz_alineada is not None and 8 <= i0_v and i0_v + largo_v * paso_a < len(beats_a) \
                and j0_v + largo_v * paso_b + 4 < len(beats_b):
            i0, j0, beats = i0_v, j0_v, largo_v
        else:
            voz_alineada = None
    if i0 < 8 or i0 + beats * paso_a >= len(beats_a) or j0 + beats * paso_b + 4 >= len(beats_b):
        if beats > BEATS_CORTO:  # no cabe tan larga (edits cortos, intro corta): se prueba la mitad
            return planear(ana_a, ana_b, rng, pesos, beats // 2, salir_s, entrar_s, al_compas, sincronizar, nota,
                           cambio_voz_s, voz_b_s, inicio_min_s)
        if sincronizada and (paso_a != 1 or paso_b != 1):
            # a doble/mitad de tempo no cabe: corte limpio, que usa la mitad de beats
            return planear(ana_a, ana_b, rng, pesos, beats, salir_s, entrar_s, al_compas, False, nota,
                           cambio_voz_s, voz_b_s, inicio_min_s)
        raise ErrorMezcla("Alguna de las dos canciones es muy corta para mezclarla.")

    # Reglas fijas, sin azar ni votos (2/12): con el ritmo calzado, mezcla larga (y preparar() la
    # cambia por voz continua o puente de instrumento si la música lo pide). Con tempos que no se
    # pueden igualar, el loop que se achica: A termina en tensión y B entra en el «uno» (nunca
    # el corte con eco, que sonaba a final de golpe).
    receta = "mezcla_larga" if sincronizada else "loop"
    if voz_alineada is not None and sincronizada:
        receta = "relevo_voces"
    return {"i0": i0, "j0": j0, "receta": receta, "sincronizada": sincronizada, "beats": beats,
            "voz_alineada": voz_alineada,
            "paso_a": paso_a, "paso_b": paso_b,
            "a0": int(round(beats_a[i0] * SR)), "a1": int(round(beats_a[i0 + beats * paso_a] * SR))}


def plan_loop(ana_a, ana_b, cambio_voz_s, voz_b_s, inicio_min_s=None):
    """El loop que se achica en el relevo de voces: repite el último compás cantado de A (la
    tensión sube sobre su última frase) y B entra entera en el «uno» donde empieza a cantar.
    Solo con tempos que se pueden igualar. Devuelve un plan o None si no cabe."""
    paso_a, paso_b, diferencia = relacion_tempo(ana_a["bpm"], ana_b["bpm"])
    if diferencia > MAX_DIFERENCIA_TEMPO or cambio_voz_s is None or voz_b_s is None:
        return None
    ba, bb = np.asarray(ana_a["beats"]), np.asarray(ana_b["beats"])
    n = int(sum(TRAMOS_LOOP))
    beat_a = float(np.median(np.diff(ba))) * paso_a
    # el compás de A que se repite: el que empieza al menos 2 beats antes del fin de su frase (trae voz)
    k = int(np.searchsorted(ba, cambio_voz_s - 2.0 * beat_a)) - 1
    i0 = k - (k - ana_a["fase"]) % (4 * paso_a)
    if i0 < 8 or i0 + n * paso_a + 1 >= len(ba) or (inicio_min_s is not None and ba[i0] < inicio_min_s):
        return None
    # B entra (después del loop) en el «uno» de compás donde empieza a cantar o justo antes
    m = int(np.searchsorted(bb, voz_b_s - 0.1))
    m -= (m - ana_b["fase"]) % (4 * paso_b)
    j0 = m - n * paso_b
    if j0 < 0 or m + 4 >= len(bb):
        return None
    return {"i0": i0, "j0": j0, "receta": "loop", "sincronizada": True, "beats": n, "voz_alineada": None,
            "paso_a": paso_a, "paso_b": paso_b, "loop_voz": True, "forzada": True,
            "a0": int(round(ba[i0] * SR)), "a1": int(round(ba[i0 + n * paso_a] * SR))}


def separar_ligero(audio):
    """Para equipos modestos: sin IA. El bajo se separa con un filtro de graves (lo que hace un DJ
    con la perilla de bajos de la consola) y todo lo demás queda en "otros". Es instantáneo y las
    pistas siguen sumando exactamente el audio original."""
    from scipy.signal import butter, sosfiltfilt

    graves = sosfiltfilt(butter(4, 150, btype="low", fs=SR, output="sos"), audio, axis=0).astype(np.float32)
    cero = np.zeros_like(audio)
    return {"voz": cero, "bateria": cero, "bajo": graves, "guitarra": cero, "piano": cero,
            "otros": (audio - graves).astype(np.float32)}


# Sin pistas de voz ni batería, solo tienen sentido las recetas que juegan con el bajo y el resto.
RECETAS_LIGERAS = ("mezcla_larga", "cambio_de_bajo", "eco", "corte_directo", "cambio_al_uno", "loop")


def separar_tramo(audio, ligero=False):
    """Separa con la IA en el proceso trabajador (ver dj_trabajador): no traba la ventana ni el audio."""
    if ligero:
        return separar_ligero(audio)
    if separador.falta_instalar():
        raise ErrorMezcla("La separación con IA no está instalada.")
    import dj_trabajador
    return dj_trabajador.separar(audio)


def separar_local(audio, ligero=False):
    """audio: [n, 2]. Devuelve {voz, bateria, bajo, otros: [n, 2]} con Demucs. "otros" es todo lo
    que no es voz, batería ni bajo, así las cuatro pistas suman exactamente el audio original."""
    if ligero:
        return separar_ligero(audio)
    if separador.falta_instalar():
        raise ErrorMezcla("La separación con IA no está instalada.")
    with separador._candado_modelos:
        partes = separador._separar_demucs(np.ascontiguousarray(audio.T), SR)
    cero = np.zeros_like(audio)
    stems = {s: (np.ascontiguousarray(partes[s].T) if s in partes else cero)
             for s in ("voz", "bateria", "bajo", "guitarra", "piano")}
    # «otros» es la resta: así las seis pistas suman exactamente el audio original
    stems["otros"] = (audio - sum(stems.values())).astype(np.float32)
    return stems


def _muestrear(pista, posiciones):
    """Lee pista ([n, 2]) en posiciones fraccionarias (cambio de velocidad). Fuera de rango: silencio."""
    x = np.arange(len(pista))
    return np.stack([np.interp(posiciones, x, pista[:, c], left=0.0, right=0.0) for c in (0, 1)], axis=1)


NIVEL_OBJETIVO = 0.3          # volumen de las partes fuertes de cada canción (RMS, ~ -10,5 dBFS; con
                              # 0,2 casi todas bajaban 6 dB). Lo que pase de 0,8 lo dobla _limitar
SUICH = True                  # el cambio es directo, en el «uno»: sale una y entra la otra (pedido 4/12)
_niveles = {}


def ganancia(audio):
    """Cuánto subir o bajar una canción para que todas suenen igual de fuertes: se mide el volumen
    de sus partes fuertes (el 90 % más alto de ventanas de 3 s, como el coro) y se lleva a
    NIVEL_OBJETIVO. Así en el cambio ninguna baja ni sube: las dos ya vienen al mismo volumen."""
    clave = (id(audio), len(audio))
    if clave not in _niveles:
        paso = 3 * SR
        k = len(audio) // paso
        if k < 2:
            g = 1.0
        else:
            rms = np.sqrt(np.square(audio[:k * paso].astype(np.float32)).reshape(k, paso, -1).mean(axis=(1, 2)))
            g = float(np.clip(NIVEL_OBJETIVO / (np.percentile(rms, 90) + 1e-9), 0.3, 1.8))
        if len(_niveles) > 64:
            _niveles.clear()
        _niveles[clave] = g
    return _niveles[clave]


def _envolvente(puntos, fraccion):
    """Volumen a lo largo de la transición. La curva seno hace los fundidos de "potencia
    constante": cuando A baja y B sube a la vez, el volumen total no se hunde en el medio."""
    f, g = zip(*puntos)
    return np.sin(0.5 * np.pi * np.interp(fraccion, f, g)).astype(np.float32)[:, None]


def _limitar(x):
    """Recorte suave: dos canciones sumadas pueden pasarse de 1.0."""
    a = np.abs(x)
    return np.where(a > 0.8, np.sign(x) * (0.8 + 0.2 * np.tanh((a - 0.8) / 0.2)), x).astype(np.float32)


def _de_regiones(regiones, desde, hasta):
    """Pistas ya separadas que cubren [desde, hasta) (muestras), o None."""
    for r0, r1, stems in regiones or []:
        if r0 <= desde and hasta <= r1:
            return {s: v[desde - r0:hasta - r0] for s, v in stems.items()}
    return None


BANDAS_HZ = (250.0, 4000.0)  # graves < 250 Hz < medios < 4 kHz < agudos (como las perillas de un DJ)


def _separar_bandas(audio):
    from scipy.signal import butter, sosfiltfilt
    graves = sosfiltfilt(butter(4, BANDAS_HZ[0], btype="low", fs=SR, output="sos"), audio, axis=0)
    agudos = sosfiltfilt(butter(4, BANDAS_HZ[1], btype="high", fs=SR, output="sos"), audio, axis=0)
    return graves, audio - graves - agudos, agudos


def _igualar_bandas(parte_a, referencia_a, referencia_b, fraccion, beats):
    """Ecualiza A para que su balance de graves/medios/agudos sea el de B (ganancia por banda
    entre 0,6 y 1,6, que entra de a poco en 2 beats). Devuelve (A ecualizada, ganancias)."""
    def rms(x):
        return float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) + 1e-9
    bandas_ra = _separar_bandas(referencia_a)
    bandas_rb = _separar_bandas(referencia_b)
    total_ra, total_rb = rms(referencia_a), rms(referencia_b)
    ganancias = []
    for xa, xb in zip(bandas_ra, bandas_rb):
        # proporción de cada banda en B / en A (el volumen general ya se igualó aparte)
        g = (rms(xb) / total_rb) / (rms(xa) / total_ra)
        ganancias.append(float(np.clip(g, 0.6, 1.6)))  # como las perillas de una consola: sin exagerar
    rampa = np.clip(fraccion * beats / 2.0, 0.0, 1.0).astype(np.float32)[:, None]
    salida = np.zeros_like(parte_a)
    for banda, g in zip(_separar_bandas(parte_a), ganancias):
        salida += banda.astype(np.float32) * (1.0 + (g - 1.0) * rampa)
    return salida, [round(g, 2) for g in ganancias]


def _energia_por_beat(pista, beats_rel):
    """Energía (RMS) de una pista en cada beat de la transición."""
    bordes = np.clip(np.round(beats_rel).astype(int), 0, len(pista))
    return np.array([float(np.sqrt(np.mean(np.square(pista[i:j], dtype=np.float64)))) if j > i else 0.0
                     for i, j in zip(bordes[:-1], bordes[1:])])


def _puente_de_bateria(tramo_a, tramo_b, beats_rel, beats):
    """Si B arranca sin batería (una intro de guitarra o piano) y A sí tiene, arma la receta
    «Puente de batería»: de A se van primero la voz, la melodía y el bajo, y su batería sigue
    marcando el ritmo bajo la intro de B; en el «uno» donde entra la batería de B, la de A se
    corta (con un beat de fundido). Si B no tiene esa intro, devuelve None.
    Se mide qué parte del sonido de cada beat es batería: en una intro de guitarra es casi 0."""
    def fraccion(tramo):
        bateria = _energia_por_beat(tramo["bateria"], beats_rel)
        total = _energia_por_beat(sum(tramo[s] for s in STEMS), beats_rel)
        return bateria / (total + 1e-9)

    fa, fb = fraccion(tramo_a), fraccion(tramo_b)
    if not (fa[:8].mean() > 0.15 and fb[:8].mean() < 0.12):
        return None
    # primer «uno» (cada 4 beats) desde el que la batería de B ya suena de verdad
    entra = next((k for k in range(4, beats - 3, 4) if fb[k:k + 4].mean() > 0.2), beats - 4)
    corte = entra / beats
    return {
        "nombre": "Puente de batería",
        "A": {"bateria": _corte(corte), "voz": _baja(0.0, 0.125), "bajo": _baja(0.0, 0.125), "otros": _baja(0.0, 0.25)},
        "B": {s: _sube(0.0, _E) for s in STEMS},
    }


def _fracciones(tramo, beats_rel):
    """Por cada pista, qué parte del sonido de cada beat es de ella (0 a 1)."""
    total = _energia_por_beat(sum(tramo[s] for s in STEMS), beats_rel) + 1e-9
    return {s: _energia_por_beat(tramo[s], beats_rel) / total for s in STEMS}


def _alinear_voces(ana_a, ana_b, j0, beats, paso_a, paso_b, sincronizada, cambio_voz_s, voz_b_s,
                   inicio_min_s=None):
    """Dónde empieza la mezcla para que B empiece a cantar justo cuando A termina su estrofa.
    Devuelve (i0, j0, fracción de la transición donde cambia la voz, largo en beats) o 4 None.
    La transición dura lo que suena la intro de B debajo de A más 2 compases (mínimo 4 compases,
    lo que tarda el ritmo en cruzarse): antes duraba siempre `beats` y al final de la canción no
    cabía, así que el relevo se perdía."""
    nada = (None, None, None, None)
    beats_a, beats_b = ana_a["beats"], ana_b["beats"]
    medio_a = 0.5 * 60.0 / ana_a["bpm"]
    h = int(np.searchsorted(beats_a, cambio_voz_s - medio_a))
    h += (ana_a["fase"] - h) % 4                     # el «uno» del compás donde cambia la voz
    # todo en beats de la transición (con doble/mitad de tempo, paso_a/paso_b índices por beat):
    # d = cuánto antes del «uno» h termina de cantar A; r = cuánto después de j0 empieza a cantar B
    ind = lambda t, beats: float(np.interp(t, beats, np.arange(len(beats), dtype=np.float64)))
    d = (h - ind(cambio_voz_s, beats_a)) / paso_a
    r = max(0.0, (ind(voz_b_s, beats_b) - j0) / paso_b)
    # compases enteros de intro de B que van debajo de A, elegidos para que B empiece a cantar
    # justo después de que A termina (entre ½ beat antes y 3½ después: los compases tienen que calzar,
    # así que lo exacto depende de dónde cae cada voz dentro de su compás). Antes se redondeaba al
    # compás más cercano y la primera frase de B a veces quedaba cortada.
    voz_b = max(0, int(np.floor((r + d + 0.5) / 4.0)) * 4)
    minimo = int(np.searchsorted(beats_a, inicio_min_s)) if inicio_min_s is not None else 0
    if h < minimo:
        return nada   # ese momento ya no alcanza a prepararse
    if sincronizada:
        # la intro de B suena debajo de la estrofa de A (lo que quepa); quedan 2 compases después
        antes = min(voz_b, beats - 8, max(0, (h - minimo) // paso_a))
        antes -= antes % 4
        largo = min(beats, max(16, antes + 8))
        i0 = h - antes * paso_a
        # si A se termina antes (canta casi hasta el final), el ritmo se cruza en lo que queda (mínimo
        # 2 compases): antes el relevo no cabía y la nueva entraba 15 s después de la última voz
        quedan = (len(beats_a) - 1 - i0) // paso_a
        if largo > quedan:
            largo = quedan - quedan % 4
            if largo < max(8, antes + 4):
                return nada
        j0 = j0 + (voz_b - antes) * paso_b
        # dónde se pasa la voz (beats desde h): medio beat antes de que B cante (no se pierde la
        # primera sílaba); si casi se pisan, justo entre el final de A y el inicio de B
        entra_b, sale_a = r - voz_b, -d
        corte = entra_b - 0.5 if entra_b - sale_a >= 0.5 else 0.5 * (entra_b + sale_a)
        return i0, j0, float(np.clip((antes + corte) / largo, 0.0, 1.0)), largo
    # tempos distintos (loop): se repite el último compás de la estrofa de A, cada vez más corto, y
    # B entra en el «uno» un compás antes de su voz (unos 2 s de ritmo solo, nunca más)
    largo = int(sum(TRAMOS_LOOP))
    # si A canta casi hasta el final y el loop no cabe entero, empieza antes (en un «uno»): repite un
    # compás de la estrofa y la voz de A sigue sonando en el loop (2/12: «Vitamina» no lo armaba y la
    # nueva entraba sin relevo, 10 s sin voz)
    i0 = min(h - 4, len(beats_a) - 2 - largo)
    i0 -= (i0 - ana_a["fase"]) % 4
    if i0 < max(minimo, 8):
        return nada
    voz_b = max(0, int(np.floor((r + 0.5) / 4.0)) * 4)
    return i0, j0 + max(0, voz_b - 4) * paso_b, 1.0, largo


def _compas_para_loop(audio_a, beats, i0):
    """Muestra donde empieza el compás que repite el loop: el de la transición, salvo que traiga un
    break (casi silencio) y uno de los dos anteriores suene bastante más parejo (2/12: «Pa Las
    Girlas» repetía un compás con 1,5 s en silencio y el loop sonaba 15 dB más bajo)."""
    def lo_mas_bajo(i):
        if i < 0 or i + 4 >= len(beats):
            return None
        trozo = audio_a[int(beats[i] * SR):int(beats[i + 4] * SR)]
        paso = SR // 4
        k = len(trozo) // paso
        if k < 4:
            return None
        rms = np.square(trozo[:k * paso].astype(np.float32)).reshape(k, paso, -1).mean(axis=(1, 2))
        return 10.0 * np.log10(float(rms.min()) + 1e-9)
    propio = lo_mas_bajo(i0)
    mejor = i0
    for i in (i0 - 4, i0 - 8):
        nivel = lo_mas_bajo(i)
        if propio is not None and nivel is not None and nivel > propio + 6.0                 and (mejor == i0 or nivel > lo_mas_bajo(mejor)):
            mejor = i
    return int(round(beats[mejor] * SR))


def _loop_que_se_achica(audio_a, a0, beats_a, n, fuente=None):
    """El audio del loop: el primer compás de la transición se repite cada vez más corto
    (TRAMOS_LOOP), siempre arrancando en el «uno», y cada tramo más filtrado (sin graves) y un
    poco más fuerte. beats_a: beats de A relativos a a0 (en muestras). fuente: muestra de A donde
    empieza el compás que se repite (por defecto, el primero de la transición). Devuelve [n, 2]."""
    from scipy.signal import butter, sosfilt

    total = len(beats_a) - 1
    escala = total / sum(TRAMOS_LOOP)          # si la transición no dura 16 beats, se estira igual
    pos_beat = np.arange(len(beats_a), dtype=np.float64)
    salida = np.zeros((n, 2), dtype=np.float32)
    p = 0.0
    for k, largo in enumerate(TRAMOS_LOOP):
        destino0 = int(np.interp(p * escala, pos_beat, beats_a))
        destino1 = int(np.interp((p + largo) * escala, pos_beat, beats_a))
        cuanto = min(destino1, n) - destino0
        if cuanto <= 0:
            break
        desde = a0 + int(beats_a[0]) if fuente is None else fuente
        trozo = audio_a[desde:desde + cuanto].astype(np.float32).copy()
        if len(trozo) < cuanto:
            break
        avance = k / (len(TRAMOS_LOOP) - 1)    # 0 al empezar, 1 en el último tramo
        corte = 30.0 * (35.0 ** avance)        # el filtro sube de 30 Hz a ~1000 Hz
        if corte > 40.0:
            trozo = sosfilt(butter(2, corte, btype="high", fs=SR, output="sos"), trozo, axis=0).astype(np.float32)
        borde = min(128, cuanto // 8)          # sin chasquidos en las uniones
        trozo[:borde] *= np.linspace(0, 1, borde, dtype=np.float32)[:, None]
        trozo[-borde:] *= np.linspace(1, 0, borde, dtype=np.float32)[:, None]
        salida[destino0:destino0 + cuanto] = trozo * np.float32(1.0 + 0.9 * avance)   # compensa los graves que se van
        p += largo
    return salida


def tramos_de_voz(voz, total, desde_s, ventana=0.25, umbral=0.15, minimo=1.5, hueco=0.8):
    """Dónde canta alguien, según la pista de voz separada: [(inicio_s, fin_s)]. voz y total son
    del mismo tramo (que empieza en desde_s). Une los respiros cortos (< hueco s) y descarta lo
    que dura menos de `minimo` s (un grito suelto, restos de la separación)."""
    paso = int(ventana * SR)
    n = min(len(voz), len(total)) // paso
    if n == 0:
        return []
    ev = np.square(np.asarray(voz[:n * paso], dtype=np.float32)).reshape(n, paso, -1).mean(axis=(1, 2))
    et = np.square(np.asarray(total[:n * paso], dtype=np.float32)).reshape(n, paso, -1).mean(axis=(1, 2))
    canta = (ev > umbral * et) & (ev > 1e-5)
    tramos, inicio = [], None
    for k, c in enumerate(canta):
        if c and inicio is None:
            inicio = k
        elif not c and inicio is not None:
            tramos.append([inicio, k])
            inicio = None
    if inicio is not None:
        tramos.append([inicio, n])
    unidos = []
    for a, b in tramos:
        if unidos and (a - unidos[-1][1]) * ventana < hueco:
            unidos[-1][1] = b
        else:
            unidos.append([a, b])
    return [(desde_s + a * ventana, desde_s + b * ventana) for a, b in unidos if (b - a) * ventana >= minimo]


def _relevo_de_ritmo(beats, largo):
    """El ritmo pasa de A a B en `largo` beats, sin golpe: la batería y la melodía de B suben
    desde el inicio; el bajo se cambia en el «uno» de la mitad (nunca dos bajos a la vez) y desde
    ahí la batería y la melodía de A se van. Antes (hasta el 2/12) el ritmo de A se cortaba entero
    en el primer beat y sonaba a cambio de golpe. Devuelve (receta_a, receta_b) sin las voces."""
    hasta = min(max(largo, 8), beats) / beats
    medio = max(4, int(round(min(max(largo, 8), beats) / 2 / 4)) * 4) / beats
    receta_a = {"bateria": _baja(medio, hasta), "bajo": _corte(medio)}
    receta_b = {"bateria": _sube(0.0, medio), "bajo": _entra(medio)}
    for s in MELODICOS:
        receta_a[s], receta_b[s] = _baja(medio, hasta), _sube(0.0, hasta)
    return receta_a, receta_b


def _voz_continua(tramo_a, tramo_b, beats_rel, beats):
    """Si A está cantando cuando empieza el cambio, su voz NO se apaga: sigue a la misma intensidad,
    pero ya sobre el ritmo de B (la batería, el bajo y la melodía de A se cruzan con los de B en
    4 compases). Cuando B empieza a cantar, la voz de A se corta en el respiro más cercano (el
    compás donde menos canta, para no cortar una palabra) y sigue la voz de B: nunca dos voces a la
    vez. Si A no está cantando, devuelve None y se usa la mezcla de siempre."""
    fa, fb = _fracciones(tramo_a, beats_rel), _fracciones(tramo_b, beats_rel)
    va = _energia_por_beat(tramo_a["voz"], beats_rel)
    if fa["voz"][:8].mean() < 0.2 or va[:8].mean() < 1e-3:
        return None                                       # A no está cantando: no hace falta
    if fb["voz"][:4].mean() > 0.15:
        return None                                       # B empieza cantando: va un cambio rápido
    # dónde empieza a cantar B (primer compás con voz de verdad); si no canta en la ventana, al final
    canta_b = next((k for k in range(4, beats - 3, 4) if fb["voz"][k:k + 4].mean() > 0.15), beats)
    # el respiro de A: entre 2 compases antes y el momento en que canta B, el compás con menos voz
    # el cambio es FIJO: justo en el compás donde canta B (los edits de DJ están hechos así)
    f_corte = min(canta_b, beats) / beats
    # El ritmo pasa de A a B en 4 compases, sin golpe (_relevo_de_ritmo); la voz de A sigue a la
    # misma intensidad. En el compás donde B canta, la voz de A se corta y sigue B: nunca dos voces.
    receta_a, receta_b = _relevo_de_ritmo(beats, 16)
    receta_a["voz"] = _corte(f_corte)
    receta_b["voz"] = _entra(f_corte)
    return {"nombre": "Voz continua (canta sobre el ritmo nuevo)", "A": receta_a, "B": receta_b,
            "corte_voz": f_corte}


def _puente_de_instrumento(tramo_a, tramo_b, beats_rel, beats):
    """Si las dos canciones tienen fuerte el mismo instrumento donde se mezclan (guitarra, piano
    o metales), ese instrumento hace de puente: el de A sigue sonando sobre el ritmo de B, y en
    el «uno» de la mitad se intercambia por el de B. El ritmo (batería y bajo) pasa a B en el
    primer cuarto; las voces nunca se pisan. Devuelve la receta o None."""
    fa, fb = _fracciones(tramo_a, beats_rel), _fracciones(tramo_b, beats_rel)
    mitad = beats // 2
    candidatos = []
    for s in MELODICOS:
        a = float(fa[s][:mitad].mean())          # A, mientras hace de puente
        b = float(fb[s][mitad:].mean())          # B, cuando lo recibe
        if a > 0.2 and b > 0.2:
            candidatos.append((min(a, b), s))
    if not candidatos:
        return None
    _, instrumento = max(candidatos)
    receta_a = {"voz": _baja(0.0, 0.2), "bateria": _corte(0.25), "bajo": _corte(0.25), "guitarra": _baja(0.0, 0.25),
                "piano": _baja(0.0, 0.25), "otros": _baja(0.0, 0.25)}
    receta_b = {"voz": _sube(0.75, 0.875), "bateria": _entra(0.25), "bajo": _entra(0.25), "guitarra": _sube(0.125, 0.375),
                "piano": _sube(0.125, 0.375), "otros": _sube(0.125, 0.375)}
    receta_a[instrumento] = _corte(0.5)     # el de A sigue hasta la mitad...
    receta_b[instrumento] = _entra(0.5)     # ...y en ese «uno» lo toma el de B
    return {"nombre": f"Puente de {NOMBRE_INSTRUMENTO[instrumento]}", "A": receta_a, "B": receta_b}


GRILLA_MINIMA = 1.1           # golpes sobre la grilla contra fuera de ella, en el tramo que se mezcla


def calce_de_grilla(audio, beats):
    """Qué tanto los golpes del audio caen sobre los beats dados (segundos), contra corrimientos
    de la grilla: 1 = al azar, >1.5 bien medida. Si la grilla de una canción no calza con su propia
    música justo donde se mezcla, sincronizarla deja todo fuera de ritmo."""
    import dj_analisis
    from scipy.signal import resample_poly

    if len(beats) < 4:
        return 0.0
    desde = max(0, int((beats[0] - 0.5) * SR))
    hasta = min(len(audio), int((beats[-1] + 0.5) * SR))
    mono = resample_poly(audio[desde:hasta].mean(axis=1), 1, SR // dj_analisis.SR_ANALISIS).astype(np.float32)
    curva = dj_analisis._curva_golpes(mono)
    fps = dj_analisis.SR_ANALISIS / dj_analisis._HOP_GOLPES
    rel = (np.asarray(beats) - desde / SR) * fps
    x = np.arange(len(curva))
    periodo = float(np.median(np.diff(rel)))
    en = np.interp(rel, x, curva).mean()
    fuera = [np.interp(rel + f * periodo, x, curva).mean() for f in np.linspace(0.1, 0.9, 9)]
    return float(en / (np.mean(fuera) + 1e-12))


def grillas_confiables(audio_a, ana_a, audio_b, ana_b, plan):
    """Mide las dos grillas en el tramo que de verdad se mezcla. Devuelve (calce_a, calce_b)."""
    pa, pb, n = plan.get("paso_a", 1), plan.get("paso_b", 1), plan["beats"]
    ba = ana_a["beats"][plan["i0"]:plan["i0"] + n * pa + 1]
    bb = ana_b["beats"][plan["j0"]:plan["j0"] + n * pb + 1]
    return calce_de_grilla(audio_a, ba), calce_de_grilla(audio_b, bb)


def preparar(audio_a, ana_a, audio_b, ana_b, plan, cancelado=None):
    """Construye el audio de la transición según el plan.
    Devuelve {mezcla: [m, 2], b_continua: muestra de B donde sigue sola a velocidad normal}."""
    a0, a1 = plan["a0"], plan["a1"]
    BEATS = plan.get("beats", 32)  # largo de esta transición (tapa el valor por defecto del módulo)
    n = a1 - a0
    if plan["receta"] == "relevo_voces" and plan.get("ligero"):
        plan["receta"] = "mezcla_larga"   # sin la IA no hay pista de voz: mezcla larga de siempre
    receta = RECETAS[plan["receta"]]
    pa, pb = plan.get("paso_a", 1), plan.get("paso_b", 1)  # 2 = ese análisis contó el doble de beats
    beats_a = ana_a["beats"][plan["i0"]:plan["i0"] + BEATS * pa + 1:pa] * SR - a0   # beats de A, relativos
    beats_b = ana_b["beats"][plan["j0"]:plan["j0"] + BEATS * pb + 1:pb] * SR        # beats de B, absolutos
    salida = np.arange(n, dtype=np.float64)
    fraccion = np.interp(salida, beats_a, np.linspace(0.0, 1.0, BEATS + 1))    # 0..1, medido en beats

    # --- de qué parte de B sale cada instante de la mezcla ---
    if plan["sincronizada"]:
        origen_b = np.interp(salida, beats_a, beats_b)                          # beat a beat, calzados
        v_final = (beats_b[-1] - beats_b[-2]) / (beats_a[-1] - beats_a[-2])     # velocidad de B al terminar
        fin_b = beats_b[-1]
    else:
        # B arranca en el corte (con el loop, al final: el loop de A ocupa toda la transición)
        medio = n if receta.get("loop") else int(np.interp(0.5, np.linspace(0, 1, BEATS + 1), beats_a))
        origen_b = beats_b[0] + (salida - medio)
        v_final, fin_b = 1.0, beats_b[0] + (n - medio)

    # --- separar solo los dos tramos ---
    b_desde = max(0, int(origen_b[0]) - _MARGEN)
    b_hasta = min(len(audio_b), int(fin_b) + _MARGEN)
    a_desde, a_hasta = max(0, a0 - _MARGEN), min(len(audio_a), a1 + _MARGEN)
    ligero = plan.get("ligero", False)
    # lo que el copiloto ya separó por adelantado (regiones de cada canción) se reutiliza
    stems_a = _de_regiones(plan.get("regiones_a"), a_desde, a_hasta) or separar_tramo(audio_a[a_desde:a_hasta], ligero)
    if cancelado and cancelado():
        return None
    stems_b = _de_regiones(plan.get("regiones_b"), b_desde, b_hasta) or separar_tramo(audio_b[b_desde:b_hasta], ligero)
    if cancelado and cancelado():
        return None

    # --- las pistas de los dos tramos, alineadas beat a beat ---
    g_a, g_b = np.float32(ganancia(audio_a)), np.float32(ganancia(audio_b))   # las dos al mismo volumen
    plan["ganancia_a"], plan["ganancia_b"] = round(float(g_a), 3), round(float(g_b), 3)
    tramo_a = {s: stems_a[s][a0 - a_desde:a0 - a_desde + n] * g_a for s in STEMS}
    tramo_b = {s: _muestrear(stems_b[s], origen_b - b_desde).astype(np.float32) * g_b for s in STEMS}

    # --- voz continua: si A está cantando, su voz sigue entera sobre el ritmo de B hasta que B canta ---
    voz_continua = None
    nota = plan.get("nota_juez")
    seguro = nota is None or nota >= NOTA_SEGURA   # sin juez (modo sin modelo) se confía en la grilla
    forzada = plan.get("forzada")  # la eligió la versión del archivo (IO, Acapella...): se respeta
    # B entra solo con ritmo (IO, Intro): aunque la versión pida otra receta, si A está cantando
    # su voz sigue sobre el ritmo de B hasta que B canta (lo que hace un DJ con estos edits)
    if plan["sincronizada"] and not ligero and seguro and plan.get("voz_alineada") is None \
            and (not forzada or plan.get("permite_voz_continua")):
        voz_continua = _voz_continua(tramo_a, tramo_b, beats_a, BEATS)
    if plan.get("voz_alineada") is not None and plan["sincronizada"] and not ligero:
        # relevo de voces: el ritmo se cruza en 4 compases y la voz cambia de A a B justo en el «uno»
        # donde A termina la estrofa y B empieza a cantar (calculado en planear)
        f = plan["voz_alineada"]
        receta_a, receta_b = _relevo_de_ritmo(BEATS, 16)
        receta_a["voz"], receta_b["voz"] = _corte(f), _entra(f)
        receta = {"nombre": RECETAS["relevo_voces"]["nombre"], "A": receta_a, "B": receta_b, "relevo": True}
        plan["receta"], plan["corte_voz"] = "relevo_voces", f
    if voz_continua is None and plan["receta"] == "cambio_al_uno":
        # en el «uno» de verdad, pero el ritmo se cruza en 2 compases (no de golpe en un beat)
        receta_a, receta_b = _relevo_de_ritmo(BEATS, 8)
        receta_a["voz"], receta_b["voz"] = _baja(0.0, 8 / BEATS), _sube(0.0, 4 / BEATS)
        receta = {"nombre": RECETAS["cambio_al_uno"]["nombre"], "A": receta_a, "B": receta_b}
    if voz_continua is not None:
        receta, plan["receta"] = voz_continua, "voz_continua"
        RECETAS["voz_continua"]["nombre"] = voz_continua["nombre"]
        plan["corte_voz"] = voz_continua["corte_voz"]   # en qué parte de la transición cambia la voz
    # --- puente de batería: si B empieza sin batería (guitarra, piano), la de A marca el ritmo ---
    elif plan["sincronizada"] and not ligero and not forzada and plan["receta"] != "relevo_voces":
        puente = _puente_de_bateria(tramo_a, tramo_b, beats_a, BEATS)
        if puente is not None:
            receta = puente
            plan["receta"] = "puente_bateria"
        elif plan["receta"] != "eco":
            puente = _puente_de_instrumento(tramo_a, tramo_b, beats_a, BEATS)
            if puente is not None:
                receta, plan["receta"] = puente, "puente_instrumento"
                RECETAS["puente_instrumento"]["nombre"] = puente["nombre"]

    # --- SWITCH (pedido 4/12): nada de bajar una mientras sube la otra. Sale A entera y entra B entera
    #     en un «uno»: donde se pasan la voz (relevo, voz continua) o en el «uno» de la mitad. El loop
    #     y el eco ya son así; la acapella sobre el ritmo necesita encimarse y se respeta ---
    if SUICH and not receta.get("loop") and plan["receta"] not in ("eco", "eco_libre", "entrada_acapella",
                                                                     "voz_sobre_ritmo"):
        f = plan.get("corte_voz")
        if f is None or not 0.0 < f < 1.0:
            f = 0.5
        # nunca a mitad de una palabra: si A está cantando justo en el «uno» del cambio, su voz sigue
        # sola (sobre el ritmo de B) hasta que termina esa frase, máximo 2 compases; la voz de B
        # entra recién ahí, para que no canten los dos a la vez
        f_voz = f
        k = int(np.searchsorted(fraccion, f))
        total_a_v = sum(tramo_a[s] for s in STEMS)
        # detección fina y sensible (ventanas de 0,1 s): ante la duda, se deja terminar al cantante
        voz_a_tramos = tramos_de_voz(tramo_a["voz"], total_a_v, 0.0, ventana=0.1, umbral=0.08,
                                     minimo=0.2, hueco=0.3)
        t_corte = k / SR
        # una pausa de menos de 0,6 s no es fin de frase (4/12: «Flow Natural» paraba 0,3 s en el
        # «uno» y seguía la estrofa): se unen esas pausas y, si vuelve a cantar enseguida, sigue
        unidos = []
        for ini, fin in voz_a_tramos:
            if unidos and ini - unidos[-1][1] < 0.6:
                unidos[-1][1] = fin
            else:
                unidos.append([ini, fin])
        tope = float(np.interp(min(1.0, f + 8.0 / BEATS), fraccion, np.arange(n))) / SR
        corrida = next(((ini, fin) for ini, fin in unidos if ini < t_corte + 0.6 and fin > t_corte + 0.05), None)
        sigue = None
        if corrida is not None:
            ini, fin = corrida
            callado = ini >= t_corte - 0.05
            if fin + 0.15 <= tope:
                sigue = fin                      # le falta un trozo corto: que lo termine
            elif not callado:
                # está a media frase y la frase es larga: termina en su próxima pausa (aunque corta)
                pausas = [y for (_x, y), (x2, _y) in zip(voz_a_tramos, voz_a_tramos[1:])
                          if t_corte < y <= tope - 0.15 and x2 - y >= 0.15]
                sigue = pausas[0] if pausas else tope - 0.15
            # callado y lo que viene es una frase larga: NO se alarga (empezaría un verso nuevo
            # y quedaba cortado en el tope: 4/12, 4 de 30 cambios)
        if sigue is not None:
            fin_voz = min(sigue + 0.15, tope)
            f_voz = float(np.interp(min(n - 1, int(fin_voz * SR)), np.arange(n), fraccion))
            plan["voz_a_sigue_s"] = round(fin_voz - t_corte, 2)
        receta = {"nombre": "Cambio directo", "A": {s: _corte(f) for s in STEMS}, "B": {s: _entra(f) for s in STEMS}}
        receta["A"]["voz"], receta["B"]["voz"] = _corte(f_voz), _entra(f_voz)
        if plan["sincronizada"] and not ligero:
            # adelanto (pedido 4/12): 2 compases antes del switch entra solo la batería de B, a tempo,
            # subiendo hasta su volumen; el oído ya escucha el ritmo nuevo y el cambio no es de golpe.
            # Sin el bajo ni la voz de B (no chocan dos bajos ni se tapa al cantante de A)
            f0 = max(0.0, f - 8.0 / BEATS)
            receta["B"]["bateria"] = _sube(f0, f)
            receta["nombre"] = "Cambio directo con adelanto de batería"
            plan["adelanto_s"] = round(float(np.searchsorted(fraccion, f) - np.searchsorted(fraccion, f0)) / SR, 1)
        plan["suich"], plan["corte_voz"] = round(float(f), 3), f_voz
        plan["corte_a_s"] = round((a0 + k) / SR, 2)                       # dónde se cortó A (segundo de A)
        plan["fin_voz_a_s"] = round((a0 + int(np.searchsorted(fraccion, f_voz))) / SR, 2)

    # --- igualar volumen: cada canción viene grabada a un volumen distinto. Durante el cambio, A
    #     se lleva de a poco (2 beats) al volumen de B: suenan con la misma intensidad y, cuando B
    #     queda sola, sigue igual de fuerte (B no se toca, así no salta al terminar la mezcla) ---
    def _rms(x):
        return float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) + 1e-9
    total_a = sum(tramo_a[s] for s in STEMS)
    total_b = sum(tramo_b[s] for s in STEMS)
    mitad = n // 2
    # (desde el 4/12 cada canción ya viene a su volumen parejo con ganancia(): no se lleva A a B
    #  durante el cambio, que se oía como que una bajaba y la otra subía)
    igualar = 1.0
    ganancia_a = np.interp(fraccion, [0.0, 2.0 / BEATS], [1.0, igualar]).astype(np.float32)[:, None]
    # la voz de A casi no se baja (como mucho 1 dB): si la intro de B suena más suave, bajar la voz
    # de A la hacía perderse entre los dos ritmos (medido el 2/12: quedaba 4 dB más baja)
    ganancia_voz = np.interp(fraccion, [0.0, 2.0 / BEATS], [1.0, max(igualar, 0.9)]).astype(np.float32)[:, None]
    plan["igualar_volumen"] = round(igualar, 2)

    # --- aplicar la receta ---
    parte_a = np.zeros((n, 2), dtype=np.float32)
    mezcla = np.zeros((n, 2), dtype=np.float32)
    for s in STEMS:  # las recetas que no nombran guitarra o piano los tratan como «otros»
        if s == "voz":
            voz_a = tramo_a[s] * ganancia_voz * _envolvente(receta["A"].get(s, receta["A"]["otros"]), fraccion)
        else:
            parte_a += tramo_a[s] * ganancia_a * _envolvente(receta["A"].get(s, receta["A"]["otros"]), fraccion)
        de_b = tramo_b[s] * _envolvente(receta["B"].get(s, receta["B"]["otros"]), fraccion)
        mezcla += de_b
        if s == "voz":
            voz_b = de_b
    # --- igualar el color del sonido: graves, medios y agudos de A se llevan (en 2 beats) al
    #     balance con que suena B, como un DJ con las perillas del ecualizador: durante el cambio
    #     las dos suenan con la energía y las frecuencias de la canción que entra. Solo la música:
    #     la voz de A no se ecualiza (la intro de B no tiene voz y le bajaba los medios a la voz) ---
    if plan.get("edit") or plan.get("suich"):   # edits ya masterizados / switch: A suena tal cual hasta el cambio
        bandas = None
    else:
        parte_a, bandas = _igualar_bandas(parte_a, (total_a - tramo_a["voz"])[:mitad],
                                          (total_b - tramo_b["voz"])[mitad:], fraccion, BEATS)
    plan["igualar_bandas"] = bandas
    mezcla += parte_a + voz_a
    fuente_loop = None
    if receta.get("loop"):   # B entra entera justo después, en el «uno»
        fuente_loop = _compas_para_loop(audio_a, ana_a["beats"], plan["i0"])
        plan["compas_loop"] = round((fuente_loop - a0) / SR, 2)   # 0 = el de la transición
        mezcla += _loop_que_se_achica(audio_a, a0, beats_a, n, fuente_loop) * ganancia_a * g_a

    if "eco" in receta:  # el último beat de A antes del corte se repite, cada vez más bajo
        corte = int(np.interp(receta["eco"], np.linspace(0, 1, BEATS + 1), beats_a))
        largo = int(beats_a[1] - beats_a[0])
        trozo = audio_a[a0 + corte - largo:a0 + corte].copy()
        borde = min(256, largo // 4)
        trozo[:borde] *= np.linspace(0, 1, borde, dtype=np.float32)[:, None]
        trozo[-borde:] *= np.linspace(1, 0, borde, dtype=np.float32)[:, None]
        from scipy.signal import butter, sosfiltfilt
        trozo = sosfiltfilt(butter(2, 300, btype="high", fs=SR, output="sos"), trozo, axis=0).astype(np.float32)
        for k in range(1, 4):  # 3 ecos sin graves que se apagan: no compiten con el ritmo de B
            inicio = corte + (k - 1) * largo
            if inicio + largo > n:
                break
            mezcla[inicio:inicio + largo] += trozo * np.float32(0.42 ** k)

    # --- B vuelve de a poco a su velocidad original ---
    cola = np.zeros((0, 2), dtype=np.float32)
    b_continua = int(round(fin_b))
    if abs(v_final - 1.0) > 0.002:
        m = int(SEGUNDOS_VUELTA * SR)
        velocidad = np.linspace(v_final, 1.0, m)
        posiciones = fin_b + np.cumsum(velocidad) - velocidad[0]
        cola = _muestrear(audio_b[b_continua - 2:int(posiciones[-1]) + 4], posiciones - (b_continua - 2)).astype(np.float32) * g_b
        b_continua = int(round(posiciones[-1] + 1.0))

    # El limitador actúa solo donde suenan las dos canciones; en los extremos la mezcla es igual
    # a la canción sola, así no hay ningún salto al empalmar con ella.
    peso = np.clip(np.minimum(fraccion, 1.0 - fraccion) / 0.06, 0.0, 1.0).astype(np.float32)[:, None]
    mezcla = _limitar(mezcla) * peso + mezcla * (1.0 - peso)

    resultado = {"mezcla": np.concatenate([mezcla, cola]), "b_continua": b_continua,
                 "origen_b": origen_b, "fraccion": fraccion}
    if plan.get("medir_voz"):   # para las pruebas: solo las voces de la mezcla (sin separar de nuevo)
        voces = voz_a + voz_b
        if receta.get("loop"):
            solo_voz = np.zeros((a0 + n + SR, 2), dtype=np.float32)
            solo_voz[a0:a0 + n] = tramo_a["voz"]
            if fuente_loop is not None and fuente_loop < a0:
                antes = _de_regiones(plan.get("regiones_a"), fuente_loop, a0)
                if antes is not None:
                    solo_voz[fuente_loop:a0] = antes["voz"]
            voces = voces + _loop_que_se_achica(solo_voz, a0, beats_a, n, fuente_loop) * ganancia_a * g_a
        resultado["voz"] = voces
    return resultado
