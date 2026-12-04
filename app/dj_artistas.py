"""Quién canta cada canción, para conectar mejor una con otra.

Tres lecturas, de la más segura a la más suelta:
  1. El nombre: «Maluma Ft. Maisak», «Wisin & Yandel», «Ryan Castro, Dongo» → cada artista por separado
     (y los que aparecen en el título: «Ahora Quien (Clean) Marc Anthony», «(Kriz & Angel)»).
  2. Las colaboraciones: si dos artistas cantan juntos en alguna canción del USB, sus canciones
     conectan bien (mismo círculo, mismo público).
  3. La voz: la huella de quien canta (timbre y tono, de dj_analisis.huella_de_voz). Reconoce al
     mismo cantante aunque el archivo no lo diga, y sabe si la voz es grave o aguda.
"""
import re
import unicodedata

import numpy as np

_SEPARADORES = re.compile(r"\s*(?:,|&|\+|/|\bft\.?|\bfeat\.?|\bfeaturing\b|\bx\b|\by\b|\bcon\b|\bvs\.?)\s*",
                          re.IGNORECASE)
_NO_ARTISTA = {"varios artistas", "various artists", "remix", "rework", "rwk", "clean", "dirty", "intro",
               "outro", "acapella", "acp", "extended", "short", "edit", "mix", "live", "perreo", "funk",
               "tech", "rkt", "turro", "hype", "break", "coro", "direct", "the remix", "unknown", "desconocido"}


def plano(texto):
    """minúsculas, sin tildes ni signos: «Ñejo» → «nejo», «Wisin Y Yandel» → «wisin y yandel»."""
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9&,+/. ]", " ", t)).strip()


def nombres(texto):
    """Los artistas de un texto: «Wisin Y Yandel Ft. Don Omar» → {wisin, yandel, don omar}."""
    salida = set()
    for parte in _SEPARADORES.split(plano(texto)):
        parte = parte.strip(" .")
        if len(parte) >= 3 and parte not in _NO_ARTISTA and not parte.isdigit():
            salida.add(parte)
    return salida


def indexar(biblioteca):
    """Pone en cada canción c["artistas"] (conjunto de nombres) y devuelve el índice
    {"colabs": {artista: {con quién cantó}}, "voz": {indice: vector normalizado}}."""
    vocabulario = {}
    for c in biblioteca:
        for n in nombres(c.get("artista")):
            vocabulario[n] = vocabulario.get(n, 0) + 1
    # artistas conocidos que aparecen en el título (packs que ponen «Título (Versión) Artista»)
    buscables = sorted((n for n in vocabulario if len(n) >= 4), key=len, reverse=True)
    for c in biblioteca:
        propios = nombres(c.get("artista"))
        titulo = " " + plano(c.get("titulo")) + " "
        for n in buscables:
            if f" {n} " in titulo:
                propios.add(n)
        # «(Kriz & Angel)», «(Cris Mj, Jhayco)»: colaboradores entre paréntesis
        for grupo in re.findall(r"\(([^()]*(?:&|,| ft\.? | feat\.? | x )[^()]*)\)", c.get("titulo") or "", re.I):
            propios |= nombres(grupo)
        # «Ahora Quien (Clean) Marc Anthony»: el artista al final, después del último paréntesis
        cola = re.split(r"[\)\]]", c.get("titulo") or "")[-1] if re.search(r"[\)\]]", c.get("titulo") or "") else ""
        palabras = [w for w in plano(cola).split() if w not in _NO_ARTISTA and w not in ("the", "out", "tt", "rld")]
        if 1 <= len(palabras) <= 5:
            propios |= nombres(" ".join(palabras))
        c["artistas"] = sorted(propios)
    colabs = {}
    for c in biblioteca:
        for a in c["artistas"]:
            colabs.setdefault(a, set()).update(x for x in c["artistas"] if x != a)
    # huella de voz: se estandariza cada número con la biblioteca entera (así pesan parecido)
    con_voz = [(i, c["instrumentos"]["_voz"]) for i, c in enumerate(biblioteca)
               if isinstance(c.get("instrumentos"), dict) and c["instrumentos"].get("_voz")]
    voz = {}
    if len(con_voz) >= 10:
        m = np.array([h["mfcc"] + [np.log(max(h["tono_hz"], 50.0)) * 4.0] for _i, h in con_voz], dtype=np.float64)
        m = (m - m.mean(axis=0)) / (m.std(axis=0) + 1e-9)
        m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
        voz = {i: m[k] for k, (i, _h) in enumerate(con_voz)}
    return {"colabs": colabs, "voz": voz}


def tono_de_voz(c):
    h = (c.get("instrumentos") or {}).get("_voz") if isinstance(c.get("instrumentos"), dict) else None
    return h.get("tono_hz") if h else None


def conexion(indice, ia, ib, a, b):
    """(puntaje, razón o None) de pasar de la canción a (índice ia) a la b (ib)."""
    if not indice:
        return 0.0, None
    sa, sb = set(a.get("artistas") or ()), set(b.get("artistas") or ())
    comunes = sa & sb
    if comunes:
        return 0.8, f"mismo artista ({', '.join(sorted(comunes)).title()})"
    colabs = indice["colabs"]
    juntos = [(x, y) for x in sa for y in sb if y in colabs.get(x, ())]
    if juntos:
        x, y = juntos[0]
        return 0.5, f"{x.title()} y {y.title()} cantaron juntos"
    va, vb = indice["voz"].get(ia), indice["voz"].get(ib)
    if va is not None and vb is not None:
        parecido = float(va @ vb)
        if parecido >= 0.8:
            return 0.35, "voz muy parecida (¿el mismo cantante?)"
        if parecido >= 0.6:
            return 0.15, "voces parecidas: el relevo de voces suena natural"
    return 0.0, None
