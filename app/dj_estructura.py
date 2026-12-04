"""Cómo está armada una canción: sus partes (intro, estrofas, coro, puente...) leídas de la música.

Sin reglas de segundos fijos: cada compás se describe por sus acordes (croma), su timbre (MFCC) y su
volumen; donde la música cambia de carácter empieza una parte nueva (novedad sobre la matriz de
parecidos, como hace el análisis de estructura musical), y las partes que se repiten con más fuerza
son el coro. El DJ cambia de canción al terminar una parte, nunca dentro de una frase.
"""
import numpy as np

from dj_analisis import SR_ANALISIS, _cache_disco

COMPASES_KERNEL = 4      # la novedad compara 4 compases antes con 4 después de cada límite
MINIMO_PARTE = 4         # una parte dura al menos 4 compases


def _por_compas(matriz, cuadros):
    """Promedio de cada fila de `matriz` [d, T] entre cuadros consecutivos: [compases, d]."""
    filas = []
    for a, b in zip(cuadros[:-1], cuadros[1:]):
        b = max(b, a + 1)
        filas.append(matriz[:, a:b].mean(axis=1))
    return np.asarray(filas, dtype=np.float32)


def _novedad(S, k):
    """Novedad de Foote: un núcleo de tablero de ajedrez recorre la diagonal de la matriz de
    parecidos; es alta donde lo de antes se parece entre sí, lo de después también, y no entre ellos."""
    n = len(S)
    g = np.exp(-0.5 * (np.linspace(-1.5, 1.5, 2 * k)) ** 2)
    nucleo = np.outer(g, g) * np.kron(np.array([[1, -1], [-1, 1]]), np.ones((k, k)))
    nov = np.zeros(n)
    for i in range(k, n - k + 1):
        nov[i] = float(np.sum(S[i - k:i + k, i - k:i + k] * nucleo))
    return np.maximum(nov, 0.0)


def _partes(audio, bpm, beats, fase):
    import librosa

    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    from scipy.signal import resample_poly
    from dj_analisis import SR
    mono = resample_poly(mono, 1, SR // SR_ANALISIS).astype(np.float32)
    beats = np.asarray(beats, dtype=np.float64)
    # a doble tempo (salsa, cumbia contadas a 180) un compás de la música son 8 de esos beats
    unos = beats[fase % 4::8 if bpm > 140 else 4]
    dur = len(mono) / SR_ANALISIS
    unos = unos[unos < dur - 0.5]
    if len(unos) < 4 * COMPASES_KERNEL:
        return {"compases": unos.tolist(), "partes": []}
    hop = 512
    cuadros = np.clip(librosa.time_to_frames(np.append(unos, min(dur, unos[-1] + (8 if bpm > 140 else 4) * 60.0 / bpm)),
                                             sr=SR_ANALISIS, hop_length=hop), 0, None)
    croma = librosa.feature.chroma_stft(y=mono, sr=SR_ANALISIS, hop_length=hop)
    mfcc = librosa.feature.mfcc(y=mono, sr=SR_ANALISIS, n_mfcc=14, hop_length=hop)[1:]
    rms = librosa.feature.rms(y=mono, hop_length=hop)
    cuadros = np.minimum(cuadros, croma.shape[1] - 1)
    c = _por_compas(croma, cuadros)
    m = _por_compas(mfcc, cuadros)
    e = 20 * np.log10(_por_compas(rms, cuadros)[:, 0] + 1e-6)
    m = (m - m.mean(axis=0)) / (m.std(axis=0) + 1e-6)
    c = c / (np.linalg.norm(c, axis=1, keepdims=True) + 1e-9)
    ez = ((e - e.mean()) / (e.std() + 1e-6))[:, None]
    F = np.hstack([c, 0.35 * m / np.sqrt(m.shape[1]) * 3.0, 0.5 * ez])
    F = F / (np.linalg.norm(F, axis=1, keepdims=True) + 1e-9)
    S = F @ F.T
    nov = _novedad(S, COMPASES_KERNEL)
    # el volumen también marca partes (el coro entra con todo, el puente baja)
    salto = np.zeros(len(e))
    for i in range(2, len(e) - 2):
        salto[i] = abs(e[i:i + 2].mean() - e[i - 2:i].mean())
    nov = nov / (nov.max() + 1e-9) + 0.5 * salto / (salto.max() + 1e-9)
    # límites: picos de novedad, de a lo menos MINIMO_PARTE compases; se prefieren los que caen
    # en múltiplos de 4 compases (las frases de la música van de a 4 y de a 8)
    umbral = np.median(nov) + 0.5 * np.std(nov)
    picos = [i for i in range(2, len(nov) - 2)
             if nov[i] >= umbral and nov[i] == nov[max(0, i - 2):i + 3].max()]
    picos.sort(key=lambda i: -nov[i])
    limites = []
    for i in picos:
        if all(abs(i - j) >= MINIMO_PARTE for j in limites):
            limites.append(i)
    if limites:
        ancla = limites[0]
        ajustados = []
        for i in limites:
            r = (i - ancla) % 4
            j = i - r if r <= 1 else (i + (4 - r) if r >= 3 else i)
            if 0 < j < len(nov) and all(abs(j - x) >= MINIMO_PARTE for x in ajustados):
                ajustados.append(j)
        limites = sorted(ajustados)
    bordes = [0] + limites + [len(unos)]
    vec = [F[a:b].mean(axis=0) for a, b in zip(bordes[:-1], bordes[1:])]
    # grupos de partes parecidas (la misma música que vuelve): el que más se repite y más fuerte
    # suena es el coro
    grupo, centros = [], []
    for v in vec:
        v = v / (np.linalg.norm(v) + 1e-9)
        sim = [float(v @ cc) for cc in centros]
        if sim and max(sim) >= 0.90:
            grupo.append(int(np.argmax(sim)))
        else:
            grupo.append(len(centros))
            centros.append(v)
    partes = []
    for k, (a, b) in enumerate(zip(bordes[:-1], bordes[1:])):
        partes.append({"t0": float(unos[a]), "t1": float(unos[b]) if b < len(unos) else float(dur),
                       "compases": int(b - a), "grupo": grupo[k], "db": float(e[a:b].mean()),
                       "novedad": float(nov[a]) if a > 0 else 0.0, "coro": False})
    veces = {g: sum(1 for p in partes if p["grupo"] == g and p["compases"] >= 4) for g in set(grupo)}
    repetidos = [g for g, n in veces.items() if n >= 2]
    if repetidos:
        fuerza = {g: np.mean([p["db"] for p in partes if p["grupo"] == g]) for g in repetidos}
        coro = max(repetidos, key=lambda g: (fuerza[g], veces[g]))
        for p in partes:
            p["coro"] = p["grupo"] == coro
    return {"compases": unos.tolist(), "partes": partes}


def partes(audio, ana):
    """{"compases": [segundos del «uno» de cada compás], "partes": [{t0, t1, compases, grupo, db,
    novedad, coro}]} de la canción. Queda guardado en disco, indexado por el audio y su grilla
    (bpm, primer beat, cantidad de beats, fase)."""
    beats = ana["beats"]
    calcular = _cache_disco("estructura2")(lambda au, bpm, b0, nb, fase: _partes(au, bpm, beats, fase))
    return calcular(audio, float(ana["bpm"]), round(float(beats[0]), 3), len(beats), int(ana["fase"]))
