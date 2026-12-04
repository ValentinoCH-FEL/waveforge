"""Tu gusto, aprendido de tus votos a los cambios de los mixes («Mixes para revisar»).

Cada voto es 👍 o 👎 con un motivo, y cada motivo cambia algo concreto la próxima vez:
  - «Cortó al cantante»: en esa canción ya no se sale cerca de ese segundo.
  - «La canción duró mucho»: esa canción sale antes la próxima vez.
  - «Mezcla muy larga»: las mezclas se acortan (todas, de a poco con cada voto).
  - «No pegan»: esa pareja casi no se vuelve a elegir, y la pareja de géneros pesa un poco menos.
  - 👍: esa pareja y esa receta se eligen más.
Además cada voto va a dj_transiciones.jsonl (peso de cada receta) y, si se guardaron sus
características, al juez que aprende con tus votos (se reentrena cada 10).
"""
import json
import os
import threading
import time

import dj_analisis

RUTA = os.path.join(dj_analisis.CARPETA_DATOS, "dj_votos_mix.jsonl")

MOTIVOS = {
    "bien": "👍 Bien",
    "corta_cantante": "👎 Cortó al cantante",
    "muy_larga": "👎 Mezcla muy larga",
    "no_pegan": "👎 No pegan",
    "cancion_larga": "👎 La canción duró mucho",
}

_cache = (None, [])
_candado = threading.Lock()


def _nombre(ruta):
    return os.path.basename(ruta or "")


def votos():
    """Los votos vigentes (si un cambio se votó de nuevo, vale el último)."""
    global _cache
    try:
        marca = os.path.getmtime(RUTA)
    except OSError:
        return []
    with _candado:
        if _cache[0] == marca:
            return _cache[1]
        ultimo = {}
        try:
            with open(RUTA, encoding="utf-8") as f:
                for linea in f:
                    try:
                        v = json.loads(linea)
                    except ValueError:
                        continue
                    ultimo[v.get("clave") or id(v)] = v
        except OSError:
            pass
        lista = [v for v in ultimo.values() if v.get("voto")]
        _cache = (marca, lista)
        return lista


def votar(mix, cambio, motivo):
    """Guarda tu voto para un cambio de un mix. motivo: una clave de MOTIVOS (o "" para borrarlo)."""
    voto = 0 if not motivo else (1 if motivo == "bien" else -1)
    fila = {"clave": f"{mix}|{cambio['n']}", "mix": mix, "n": cambio["n"], "voto": voto, "motivo": motivo,
            "a": _nombre(cambio.get("ruta_a")), "b": _nombre(cambio.get("ruta_b")),
            "familia_a": cambio.get("familia_a"), "familia_b": cambio.get("familia_b"),
            "receta": cambio.get("receta_clave"), "corte_s": cambio.get("corte_s"),
            "salida_a_s": cambio.get("salida_a_s"), "duracion_s": cambio.get("duracion"), "cuando": time.time()}
    os.makedirs(dj_analisis.CARPETA_DATOS, exist_ok=True)
    with open(RUTA, "a", encoding="utf-8") as f:
        f.write(json.dumps(fila, ensure_ascii=False) + "\n")
    if not voto or cambio.get("aprendido"):
        return
    cambio["aprendido"] = True   # al peso de las recetas y al juez, una sola vez por cambio
    registro = cambio.get("registro")
    if registro:
        import dj_sesion
        with open(dj_sesion.RUTA_VOTOS, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(registro, voto=voto, motivo=motivo, desde="mix"), ensure_ascii=False) + "\n")
    if cambio.get("caracteristicas"):
        import dj_entrenar
        import dj_juez
        dj_entrenar.guardar_voto(cambio["caracteristicas"], cambio.get("b"), voto)
        if len(dj_entrenar.leer_votos()) % 10 == 0:
            def reentrenar():
                try:
                    from threadpoolctl import threadpool_limits
                    with threadpool_limits(limits=1):
                        dj_juez.entrenar(dj_juez.rutas_ejemplos(), dj_juez.votos_guardados())
                except Exception:  # noqa: BLE001
                    pass
            threading.Thread(target=reentrenar, daemon=True).start()


def pareja(ruta_a, ruta_b, familia_a=None, familia_b=None):
    """(puntaje, razón) para elegir B después de A según tus votos."""
    a, b = _nombre(ruta_a), _nombre(ruta_b)
    puntaje, razon = 0.0, None
    for v in votos():
        if v["a"] == a and v["b"] == b:
            if v["voto"] > 0:
                puntaje, razon = puntaje + 1.5, "te gustó este cambio"
            elif v["motivo"] == "no_pegan":
                puntaje, razon = puntaje - 4.0, "votaste que no pegan"
        elif familia_a and v["motivo"] == "no_pegan" and v.get("familia_a") == familia_a \
                and v.get("familia_b") == familia_b:
            puntaje -= 0.3   # esa pareja de géneros te gustó menos
    return puntaje, razon


def cortes_malos(ruta):
    """Segundos de esa canción donde el cambio cortó al cantante."""
    a = _nombre(ruta)
    return [float(v["corte_s"]) for v in votos()
            if v["a"] == a and v["motivo"] == "corta_cantante" and v.get("corte_s") is not None]


def tope_salida(ruta):
    """Hasta qué segundo debería salir esa canción (votaste que duró mucho), o None."""
    a = _nombre(ruta)
    topes = [float(v.get("salida_a_s") or v["corte_s"]) - 10.0 for v in votos()
             if v["a"] == a and v["motivo"] == "cancion_larga" and (v.get("salida_a_s") or v.get("corte_s"))]
    return min(topes) if topes else None


def factor_largo():
    """Por cuánto multiplicar el largo de las mezclas: cada «muy larga» acorta un 15 %, los 👍 lo
    devuelven de a poco; nunca menos de la mitad."""
    lista = votos()
    largas = sum(1 for v in lista if v["motivo"] == "muy_larga")
    buenas = sum(1 for v in lista if v["voto"] > 0)
    return max(0.5, min(1.0, 0.85 ** max(0.0, largas - buenas / 4.0)))


def resumen():
    """Lo aprendido, en palabras (para mostrar en la ventana de mixes)."""
    lista = votos()
    if not lista:
        return "Todavía no votaste ningún cambio."
    cuenta = {}
    for v in lista:
        cuenta[v["motivo"]] = cuenta.get(v["motivo"], 0) + 1
    partes = [f"{MOTIVOS[m]}: {n}" for m, n in cuenta.items() if m in MOTIVOS]
    factor = factor_largo()
    if factor < 0.99:
        partes.append(f"las mezclas ahora duran {100 * factor:.0f} % de lo normal")
    return f"{len(lista)} votos · " + " · ".join(partes)
