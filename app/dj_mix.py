"""Mixes para revisar: el DJ arma un mix corrido de 20-30 minutos, igual que en vivo (elige cada
canción, el punto de salida y la mezcla), y lo guarda como MP3 con la lista de sus cambios.

Tú lo escuchas y votas cada cambio (👍, o 👎 con el motivo) en la ventana «Mixes para revisar»:
dj_gusto convierte esos votos en lo que el DJ hace la próxima vez.

Cada mix queda en la carpeta elegida como «Mix AAAA-MM-DD HHMM.mp3» + «.json» (la lista de cambios,
con lo necesario para aprender del voto).
"""
import json
import os
import subprocess
import threading
import time

import numpy as np

import dj_analisis
import dj_motor
import dj_versiones
from dj_analisis import SR

RUTA_AJUSTES = os.path.join(dj_analisis.CARPETA_DATOS, "dj_mix.json")


def carpeta_por_defecto():
    try:
        with open(RUTA_AJUSTES, encoding="utf-8") as f:
            guardada = json.load(f).get("carpeta")
        if guardada and os.path.isdir(os.path.dirname(guardada.rstrip("\\/")) or guardada):
            return guardada
    except (OSError, ValueError):
        pass
    return os.path.join(os.path.expanduser("~"), "Music", "Waveforge - Mixes para revisar")


def guardar_carpeta(carpeta):
    os.makedirs(dj_analisis.CARPETA_DATOS, exist_ok=True)
    with open(RUTA_AJUSTES, "w", encoding="utf-8") as f:
        json.dump({"carpeta": carpeta}, f, ensure_ascii=False)


def listar(carpeta):
    """Los mixes de la carpeta, del más nuevo al más viejo: [(ruta del .json, datos)]."""
    mixes = []
    try:
        nombres = os.listdir(carpeta)
    except OSError:
        return []
    for nombre in nombres:
        if nombre.lower().endswith(".json") and nombre.startswith("Mix "):
            ruta = os.path.join(carpeta, nombre)
            try:
                with open(ruta, encoding="utf-8") as f:
                    mixes.append((ruta, json.load(f)))
            except (OSError, ValueError):
                continue
    mixes.sort(key=lambda m: -m[1].get("creado", 0))
    return mixes


def guardar(ruta_json, datos):
    temporal = ruta_json + ".tmp"
    with open(temporal, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1, default=_a_json)
    os.replace(temporal, ruta_json)


def _a_json(x):
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    if isinstance(x, np.ndarray):
        return x.tolist()
    return str(x)


def _mp3(audio, ruta):
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    banderas = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(SR), "-ac", "2", "-i", "-",
                    "-b:a", "192k", ruta], input=pcm, check=True, creationflags=banderas)


def generar(base, minutos=25, genero=None, carpeta=None, al_avance=None, parar=None):
    """Arma un mix de `minutos` con la biblioteca de la sesión `base` (sin tocar lo que suena en vivo).
    genero None = variado. al_avance(fracción, texto). Devuelve la ruta del .json del mix."""
    import dj_sesion
    al_avance = al_avance or (lambda f, t: None)
    parar = parar or threading.Event()
    carpeta = carpeta or carpeta_por_defecto()
    os.makedirs(carpeta, exist_ok=True)

    s = dj_sesion.SesionDJ()           # una sesión aparte: la de vivo sigue igual
    s.biblioteca, s.carpeta = base.biblioteca, base.carpeta
    s.equipo = dict(base.equipo)
    s.equipo["separar_con_ia"] = True
    s._escala_timbre = base._escala_timbre
    s.plan = [{"genero": genero, "limite": None}]
    s.preferir_artista = base.preferir_artista

    objetivo = minutos * 60.0
    piezas, cambios, total = [], [], 0.0
    al_avance(0.0, "Eligiendo la primera canción...")
    ia = s._elegir(None, None)
    if ia is None:
        raise RuntimeError("No hay canciones analizadas para armar un mix.")
    s._anotar_eleccion(None, ia)
    audio_a, ana_a = s._cargar(ia)
    ana_a = dict(ana_a)
    tramo_a = s._tramo_cancion(ia, audio_a, desde=int(ana_a["inicio_s"] * SR))
    tramo_a["analisis"] = ana_a
    fallidas = 0
    if True:   # (el proceso de la IA es compartido con la sesión en vivo: no se cierra aquí)
        dj_sesion._anotar_sonada(s.biblioteca[ia]["ruta"])   # el próximo mix (y el vivo) rotan
        while total < objetivo and not parar.is_set():
            A = s.biblioteca[ia]
            s._sonadas.add(ia)
            ib = s._elegir(ia, ana_a["bpm"])
            if ib is None:
                break
            B = s.biblioteca[ib]
            al_avance(min(0.99, total / objetivo),
                      f"Cambio {len(cambios) + 1}: «{A['titulo']}» → «{B['titulo']}»")
            # lo que el DJ hace mientras suena A: quita créditos, separa su final y busca dónde salir
            for ruta in list(s._anticipado):
                if ruta not in (A["ruta"], B["ruta"]):
                    del s._anticipado[ruta]
            s._anticipado.setdefault(A["ruta"], {"audio": audio_a, "analisis": ana_a, "regiones": []})
            s._anticipado[A["ruta"]]["analisis"] = ana_a
            ana_a.pop("salida_auto_s", None)
            s._quitar_creditos(ia, audio_a, ana_a)
            s._separar_final(A["ruta"], audio_a, ana_a, lambda: not parar.is_set(), lambda: True)
            s._tramos, s._pedido, s._ya = [tramo_a], None, None
            tramo_b = s._preparar_siguiente(ia, audio_a, ana_a, tramo_a, parar, indice_b=ib)
            if tramo_b is None or len(s._tramos) < 3 or s._tramos[1]["tipo"] != "mezcla":
                s._sonadas.add(ib)   # esa no salió: se prueba con otra
                fallidas += 1
                if fallidas > 6:
                    break
                continue
            fallidas = 0
            mezcla = s._tramos[1]
            pieza_a = audio_a[tramo_a["pos"]:tramo_a["fin"]] * np.float32(dj_motor.ganancia(audio_a))
            piezas.append(pieza_a)
            total += len(pieza_a) / SR
            registro = mezcla["registro"]
            caracteristicas, _b = s._caracteristicas_de.get(id(registro), (None, None))
            cambios.append({
                "n": len(cambios) + 1, "t": round(total, 2), "duracion": round(len(mezcla["audio"]) / SR, 2),
                "a": A["titulo"], "b": B["titulo"], "ruta_a": A["ruta"], "ruta_b": B["ruta"],
                "familia_a": dj_versiones.familia(A["genero"]), "familia_b": dj_versiones.familia(B["genero"]),
                "receta": mezcla.get("receta"), "receta_clave": registro.get("receta"),
                "corte_s": ana_a.get("cambio_usado_s"), "salida_a_s": round(tramo_a["fin"] / SR, 2),
                "a_sono_s": round(len(pieza_a) / SR, 1), "registro": registro, "caracteristicas": caracteristicas,
                "voto": None, "motivo": None})
            piezas.append(mezcla["audio"])
            total += len(mezcla["audio"]) / SR
            s._anotar_eleccion(ia, ib)
            dj_sesion._anotar_sonada(B["ruta"])
            s._anticipado.pop(A["ruta"], None)
            ia, audio_a, tramo_a = ib, tramo_b["audio"], tramo_b
            ana_a = dict(tramo_b["analisis"])
            tramo_a["analisis"] = ana_a
        # la última suena un rato y se apaga
        cola = audio_a[tramo_a["pos"]:tramo_a["pos"] + 40 * SR] * np.float32(dj_motor.ganancia(audio_a))
        rampa = np.linspace(1.0, 0.0, min(len(cola), 8 * SR))[:, None]
        cola[-len(rampa):] *= rampa
        piezas.append(cola)
        total += len(cola) / SR
    if parar.is_set() or not cambios:
        raise RuntimeError("Se canceló el mix." if parar.is_set() else "No se pudo armar ningún cambio.")
    al_avance(0.99, "Guardando el MP3...")
    nombre = time.strftime("Mix %Y-%m-%d %H%M")
    ruta_mp3 = os.path.join(carpeta, nombre + ".mp3")
    _mp3(dj_motor._limitar(np.concatenate([p.astype(np.float32) for p in piezas])), ruta_mp3)
    datos = {"nombre": nombre, "mp3": os.path.basename(ruta_mp3), "creado": time.time(),
             "minutos": round(total / 60.0, 1), "genero": genero or "Variado", "aprobado": False,
             "cambios": cambios}
    ruta_json = os.path.join(carpeta, nombre + ".json")
    guardar(ruta_json, datos)
    with open(os.path.join(carpeta, nombre + " - lista.txt"), "w", encoding="utf-8") as f:
        for c in cambios:
            m, sg = divmod(int(c["t"]), 60)
            f.write(f"{c['n']:2d}. {m:02d}:{sg:02d}  {c['a']}  →  {c['b']}  ({c['receta']})\n")
    al_avance(1.0, f"Listo: {nombre} ({len(cambios)} cambios, {total / 60.0:.0f} min)")
    return ruta_json
