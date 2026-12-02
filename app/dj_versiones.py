"""
dj_versiones.py — lee lo que un DJ profesional pone en el nombre de sus archivos.

Los packs de DJ (edits) traen cada canción en varias versiones hechas para distintos cambios:
    "095. Wisin & Yandel, Daddy Yankee - Paleta [RGM!X V!P IO].m4a"
    "097 - Ryan Castro - Pelinegra (Rolando Rodriguez Intro Acapella).mp3"
    "090 - Jory Boy, Chencho Corleone - Incorregible - DJ DANNY - Reggaeton - Intro Chorus Outro - EUROPA REMIX.mp3"
De ahí sale:
  - el BPM (el número del inicio, puesto a mano por el DJ: más confiable que medirlo);
  - cómo ENTRA la versión: "ritmo" (IO / Intro: empieza solo con ritmo, hecha para encimarla),
    "voz" (Acapella / In Aca: empieza con la voz sola, para cantar sobre el ritmo de la otra),
    "coro" (Coro / Direct: entra directo al coro, para un cambio rápido), "hype" o "normal";
  - cómo SALE: "ritmo" (IO / Outro: termina solo con ritmo), "voz" (Out Aca) o "normal";
  - qué archivos son la misma canción (para no repetirla en la sesión y elegir la mejor versión).
"""

import os
import re
import unicodedata

# palabras de edición: no son parte de la canción (para reconocer la misma canción en sus versiones)
_PALABRAS_EDICION = set("""
dj danny europa remix maicol gherson music reggaeton house master dbeach d beach p out aca short swing
base org sin kick clasicos clean io iorg tt cut direct rwk rework intro outro chorus acapella acp break
brake down hype extended dirty coro pre vocal drums percussion bass open drop live in rld main edition
salsa version vers funk tech techno saya perreo mashup tiktok redrum trumpet my style mix vip v x
ft feat featuring y and vs con
""".split())

_UNIONES = {"ft", "feat", "featuring", "y", "and", "vs", "x", "con", "remix", "rework", "rwk", "tt", "out"}

_ETIQUETAS = [  # (clave, patrón sobre el texto de edición, nombre para mostrar)
    ("io", r"\bio\b|\biorg\b|intro outro|intro .*\bout\b|\bin\b.*\bout\b|\bopen\b", "IO"),
    ("intro", r"\bintro\b|\bin\b|\bin\.", "Intro"),
    ("outro", r"\boutro\b|\bout\b", "Outro"),
    ("acapella", r"acapella|\baca\b|\bacp\b|\bvocal\b", "Acapella"),
    ("pre_coro", r"pre coro", "Pre coro"),
    ("coro", r"\bcoro\b|\bchorus\b", "Coro"),
    ("break", r"break|brake|\bdown\b|\bdrop\b", "Break"),
    ("hype", r"\bhype\b", "Hype"),
    ("direct", r"\bdirect\b", "Direct"),
    ("clean", r"\bclean\b", "Clean"),
    ("dirty", r"\bdirty\b", "Dirty"),
    ("short", r"\bshort\b|\bcut\b", "Short"),
    ("extended", r"\bextended\b", "Extended"),
    ("sin_kick", r"sin kick", "Sin kick"),
    ("base_org", r"base org", "Base original"),
    ("percusion", r"\bdrums\b|percussion", "Percusión"),
    ("live", r"\blive\b", "Live"),
]


def _plano(texto):
    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", texto.replace("_", " ")).strip()


def _bpms(base):
    """Los números de tempo del inicio: "095 - ...", "[128] - ...", "128 - 096. ...", "096 - 085 - ..."."""
    bpms = []
    resto = base
    while True:
        m = re.match(r"\s*\[?(\d{2,3})\]?\s*(?:[.\-]\s*|\s+(?=\S))", resto)
        if not m or not 60 <= int(m.group(1)) <= 200 or len(bpms) == 2:
            break
        bpms.append(float(m.group(1)))
        resto = resto[m.end():]
    return bpms, resto


def _texto_de_edicion(resto):
    """Lo que describe la edición: lo que va entre ( ) y [ ], entre _ _, después del último
    corchete, y los tramos " - X - " que siguen a artista y título."""
    partes = re.findall(r"[\(\[]([^\)\]]*)[\)\]]", resto)
    partes += re.findall(r"_([A-Za-z ]+)_", resto)
    despues = re.split(r"[\)\]]", resto)[-1] if re.search(r"[\)\]]", resto) else ""
    partes.append(despues)
    sin_corchetes = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", resto)
    tramos = [t.strip() for t in sin_corchetes.split(" - ")]
    partes += tramos[2:]
    return _plano(" ".join(partes))


def normalizar_base(base):
    """Algunos packs marcan la versión con guiones bajos («Joe Arroyo _Clean_», «_IO_»): se pasa
    a paréntesis, como los demás, para que no se confunda con el nombre de la canción."""
    return re.sub(r"(^|\s)_([A-Za-z][^_]{0,24})_(?=\s|$)", r"\1(\2)", base)


def leer(ruta):
    """{bpm_nombre, bpm_salida, etiquetas, version, entrada, salida, palabras} de un archivo."""
    base = normalizar_base(os.path.splitext(os.path.basename(ruta))[0])
    bpms, resto = _bpms(base)
    edicion = _texto_de_edicion(resto)
    etiquetas = {clave for clave, patron, _ in _ETIQUETAS if re.search(patron, edicion)}
    if "io" in etiquetas:
        etiquetas -= {"intro", "outro"}
    if "pre_coro" in etiquetas:
        etiquetas.discard("coro")
    # cómo entra
    if etiquetas & {"io", "intro", "percusion"} and not ("acapella" in etiquetas and "intro" in etiquetas):
        entrada = "ritmo"
    elif "acapella" in etiquetas and not re.search(r"\bout\b.*\baca|aca\w* out", edicion):
        entrada = "voz"
    elif etiquetas & {"coro", "pre_coro", "direct"}:
        entrada = "coro"
    elif "hype" in etiquetas:
        entrada = "hype"
    else:
        entrada = "normal"
    if "intro" in etiquetas and "acapella" in etiquetas:
        entrada = "voz"
    # cómo sale
    if re.search(r"\bout\b.*\baca|\baca\w* out\b|out acapella", edicion):
        salida = "voz"
    elif etiquetas & {"io", "outro"}:
        salida = "ritmo"
    else:
        salida = "normal"
    nombres = [n for clave, _, n in _ETIQUETAS if clave in etiquetas]
    # la canción en sí: artista y título (los dos primeros tramos " - "), cada uno hasta su primer
    # ( o [ (lo que sigue es la edición). Las palabras del título se respetan aunque sean de DJ
    # («J Balvin - Reggaeton», «Rkm & Ken Y - Down»)
    import dj_analisis
    tramos = [re.split(r"[\(\[]", t)[0] for t in dj_analisis.partir_guiones(resto)[:2]]
    palabras = frozenset(p for p in _plano(" ".join(tramos)).split() if p not in _UNIONES and not p.isdigit())
    return {"bpm_nombre": bpms[0] if bpms else None, "bpm_salida": bpms[1] if len(bpms) > 1 else None,
            "etiquetas": sorted(etiquetas), "version": " · ".join(nombres) or "Original",
            "entrada": entrada, "salida": salida, "palabras": palabras}


def _casi_contenida(a, b):
    """Como «una está dentro de la otra», pero tolera errores de tipeo del DJ en los nombres
    («Cachirula» / «Carichula»): las palabras que no coinciden exacto deben parecerse mucho."""
    from difflib import SequenceMatcher
    chica, grande = (a, b) if len(a) <= len(b) else (b, a)
    sueltas = chica - grande
    if not sueltas or len(sueltas) > 1 or len(chica & grande) < 3:
        return False   # a lo más una palabra con error, y al menos 3 iguales (si no, son canciones distintas)
    palabra = next(iter(sueltas))
    return len(palabra) >= 5 and any(
        SequenceMatcher(None, palabra, otra).ratio() >= 0.7 for otra in grande - chica if len(otra) >= 5)


def agrupar(lista_palabras):
    """Grupo de cada canción: dos archivos son la misma canción si las palabras de uno están todas
    en el otro (el DJ a veces agrega o quita invitados: «Ryan Castro - Pelinegra» y «Ryan Castro,
    Major Lazer - Pelinegra»). Devuelve un número de grupo por archivo."""
    padre = list(range(len(lista_palabras)))

    def raiz(i):
        while padre[i] != i:
            padre[i] = padre[padre[i]]
            i = padre[i]
        return i

    indices = {}
    for i, palabras in enumerate(lista_palabras):  # índice invertido: solo se comparan las que comparten palabras
        for p in palabras:
            indices.setdefault(p, []).append(i)
    for i, a in enumerate(lista_palabras):
        if len(a) < 2:
            continue
        # candidatas: las que comparten alguna de sus 3 palabras más raras (si una tiene un error de
        # tipeo, las otras igual las encuentran)
        candidatas = set()
        for rara in sorted(a, key=lambda p: len(indices[p]))[:3]:
            candidatas.update(indices[rara])
        for j in candidatas:
            if j <= i:
                continue
            b = lista_palabras[j]
            if len(b) >= 2 and (a <= b or b <= a or _casi_contenida(a, b)):
                padre[raiz(i)] = raiz(j)
    return [raiz(i) for i in range(len(lista_palabras))]


def nombre_de_genero(carpeta, todas):
    """Saca el prefijo que comparten todas las carpetas de un pack («📁- Perù - Edit - Pack -
    Remixes - REGGAETON - ACTUAL» → «Reggaeton · Actual»)."""
    def trozos(t):
        return [x.strip() for x in re.sub(r"^[^\w]+", "", t).split(" - ") if x.strip()]
    lista = [trozos(t) for t in todas
             if t and not t.startswith((".", "$")) and t != "System Volume Information"]
    lista = [t for t in lista if len(t) >= 2]
    mio = trozos(carpeta)
    comun = 0
    if len(lista) >= 3:
        while all(len(t) > comun + 1 and t[comun].lower() == lista[0][comun].lower() for t in lista):
            comun += 1
    if not comun:  # carpeta suelta de un pack: se saca hasta la última palabra de pack («Remixes», «Pack»...)
        marcas = [k for k, t in enumerate(mio) if t.lower() in ("remix", "remixes", "pack", "edit", "edits", "mix")]
        if marcas and marcas[-1] < len(mio) - 1:
            comun = marcas[-1] + 1
    resto = mio[comun:] or mio or [carpeta]
    return " · ".join(t.capitalize() if t.isupper() else t for t in resto)


def familia(genero):
    """«Reggaeton · Actual» → «reggaeton»: géneros hermanos del mismo pack."""
    return (genero or "").split(" · ")[0].strip().lower()


def bpm_final(nombre, medido):
    """El BPM que se usa: el que puso el DJ en el nombre, con los decimales de la medición cuando
    coinciden (la medición a veces cuenta el doble o la mitad: se lleva a la escala del nombre)."""
    if not nombre:
        return medido
    if not medido:
        return nombre
    for k in (1.0, 2.0, 0.5):
        if abs(medido * k / nombre - 1.0) <= 0.03:
            return round(medido * k, 2)
    return nombre


# ---------- qué versión conviene para cada cambio ----------

def puntaje_de_version(a, b):
    """Cuánto ayuda la versión de B (la que entra) después de A (la que suena), y por qué.
    Los edits de DJ están hechos para esto: IO entra y sale solo con ritmo (se pueden encimar
    largo), Acapella entra con la voz sola (canta sobre el ritmo de la otra), Coro entra directo
    (cambio rápido). Devuelve (puntaje, razón o None)."""
    etiquetas = set(b.get("etiquetas") or ())
    entrada, salida_a = b.get("entrada", "normal"), a.get("salida", "normal")
    puntaje, razon = 0.0, None
    if entrada == "ritmo":
        puntaje, razon = 1.2, f"versión {b.get('version')}: entra solo con ritmo, para una mezcla larga y limpia"
        if salida_a == "ritmo":
            puntaje += 0.6
            razon = "las dos versiones están hechas para encimarse (salida y entrada solo con ritmo)"
    elif entrada == "voz":
        puntaje, razon = 0.8, f"versión {b.get('version')}: su voz entra sola sobre el ritmo de esta"
    elif entrada == "coro":
        puntaje, razon = 0.3, f"versión {b.get('version')}: entra directo al coro, para un cambio rápido"
    elif entrada == "hype":
        puntaje, razon = 0.5, "versión Hype: entra arriba, sube la energía"
    if salida_a == "voz" and entrada != "voz":
        puntaje += 0.4
        razon = (razon + " · " if razon else "") + "esta termina con la voz sola: canta sobre el ritmo de la nueva"
    # herramientas del DJ para capas (sin bombo, base original): no son para sonar solas
    if etiquetas & {"sin_kick", "base_org"}:
        puntaje -= 1.5
    if "short" in etiquetas:
        puntaje -= 0.2
    return puntaje, razon


def receta_para(a, b, a_mitad=False):
    """La receta del motor que piden las versiones, o None si deciden las reglas de siempre.
    a_mitad: el cambio es a mitad de A (lo pidió el DJ o «Mezclar ya»): con edits de DJ va de frente,
    al compás; al final, B entra sola sobre el outro de A. Devuelve (receta, beats, motivo)."""
    entrada, salida_a = b.get("entrada", "normal"), a.get("salida", "normal")
    es_edit = bool(b.get("etiquetas")) or bool(a.get("etiquetas")) or b.get("bpm_nombre") is not None
    if a_mitad and es_edit:
        if entrada == "voz":
            return "entrada_acapella", 16, "a mitad de canción: la acapella de la nueva entra sobre este ritmo"
        if entrada == "ritmo":
            return "cambio_al_uno", 64, "a mitad: el ritmo cambia en el uno (y si esta canta, sigue hasta que la nueva cante)"
        return "corte_directo", 8, "a mitad de canción: cambio de frente, en el compás"
    if entrada == "voz":
        return "entrada_acapella", None, "la acapella de la nueva canta sobre el ritmo de esta"
    if salida_a == "voz":
        return "voz_sobre_ritmo", None, "esta termina en acapella: su voz sobre el ritmo de la nueva"
    if entrada == "ritmo" and salida_a == "ritmo":
        return "mezcla_larga", 64, "IO con IO: mezcla larga de 16 compases"
    if entrada == "ritmo":
        # 16 compases: alcanza a llegar a donde la nueva canta (ahí es el cambio fijo)
        return "mezcla_larga", 64, "la nueva entra solo con ritmo (el cambio fijo es donde la nueva canta)"
    if entrada in ("coro", "hype"):
        return "loop", 16, "entra directo al coro: loop que se achica y la nueva entra en el uno"
    return None, None, None
