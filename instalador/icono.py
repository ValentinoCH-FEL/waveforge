"""Dibuja el ícono de Waveforge (una onda blanca sobre un cuadrado morado redondeado) sin
archivos de imagen ni librerías extra, y lo guarda como .ico (Windows) o .icns (Mac).

    python instalador/icono.py ico  ruta/Waveforge.ico
    python instalador/icono.py icns ruta/Waveforge.icns     (solo en Mac: usa iconutil)
"""
import math
import os
import struct
import subprocess
import sys
import tempfile
import zlib


def png(n):
    filas = []
    r = 0.22 * n
    for y in range(n):
        fila = bytearray([0])
        v = y / n
        for x in range(n):
            u = x / n
            dx = max(abs(u - 0.5) - 0.28, 0) * n
            dy = max(abs(v - 0.5) - 0.28, 0) * n
            if dx * dx + dy * dy > r * r:
                fila += b"\0\0\0\0"
                continue
            centro = 0.5 + 0.18 * math.sin(u * 4 * math.pi) * math.sin(u * math.pi)
            if abs(v - centro) < 0.035 and 0.12 < u < 0.88:
                fila += b"\xff\xff\xff\xff"
            else:
                fila += bytes([int(110 + 60 * u), int(40 + 30 * v), int(200 - 40 * v), 255])
        filas.append(bytes(fila))

    def pedazo(tipo, datos):
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + pedazo(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + pedazo(b"IDAT", zlib.compress(b"".join(filas), 9)) + pedazo(b"IEND", b""))


def guardar_ico(ruta):
    tamanos = (16, 32, 48, 256)
    imagenes = [png(n) for n in tamanos]
    cabecera = struct.pack("<HHH", 0, 1, len(tamanos))
    desplazamiento = 6 + 16 * len(tamanos)
    directorio = b""
    for n, datos in zip(tamanos, imagenes):
        directorio += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(datos), desplazamiento)
        desplazamiento += len(datos)
    with open(ruta, "wb") as f:
        f.write(cabecera + directorio + b"".join(imagenes))


def guardar_icns(ruta):
    carpeta = os.path.join(tempfile.mkdtemp(), "Waveforge.iconset")
    os.makedirs(carpeta)
    for n in (16, 32, 128, 256, 512):
        with open(os.path.join(carpeta, f"icon_{n}x{n}.png"), "wb") as f:
            f.write(png(n))
        with open(os.path.join(carpeta, f"icon_{n}x{n}@2x.png"), "wb") as f:
            f.write(png(2 * n))
    subprocess.run(["iconutil", "-c", "icns", carpeta, "-o", ruta], check=True)


if __name__ == "__main__":
    formato, destino = sys.argv[1], sys.argv[2]
    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    (guardar_ico if formato == "ico" else guardar_icns)(destino)
    print("Ícono:", destino)
