"""CSV con BOM UTF-8 y neutralización de fórmulas; nunca altera los datos."""

import csv
from datetime import date, datetime, time
from decimal import Decimal
from tempfile import SpooledTemporaryFile


def formatear_valor(valor):
    if valor is None:
        return ""
    if isinstance(valor, Decimal):
        return format(valor, ".2f")
    if isinstance(valor, datetime):
        return valor.isoformat(sep=" ", timespec="seconds")
    if isinstance(valor, time):
        return valor.isoformat(timespec="seconds")
    if isinstance(valor, date):
        return valor.isoformat()
    return str(valor)


def celda_segura(valor):
    texto = formatear_valor(valor)
    if isinstance(valor, str):
        inicio = texto.lstrip()
        while inicio.startswith("\ufeff"):
            inicio = inicio[1:].lstrip()
        if inicio.startswith(("=", "+", "-", "@")) or texto.startswith(("\t", "\r", "\n")):
            return "'" + texto
    return texto


class _SalidaUtf8:
    """Adaptador mínimo para csv.writer: codifica cada texto en UTF-8.

    Evita TextIOWrapper sobre SpooledTemporaryFile, que falla en Python 3.10.
    """

    def __init__(self, destino):
        self.destino = destino

    def write(self, texto):
        return self.destino.write(texto.encode("utf-8"))


def crear_archivo_csv(columnas, filas):
    # Se vuelca a disco temporal si supera 1 MiB. Finaliza antes de enviar HTTP
    # para devolver un error seguro en lugar de una descarga exitosa incompleta.
    archivo = SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
    try:
        archivo.write("\ufeff".encode("utf-8"))  # BOM para que Excel reconozca UTF-8
        escritor = csv.writer(_SalidaUtf8(archivo), delimiter=";", lineterminator="\r\n")
        escritor.writerow([titulo for _, titulo in columnas])
        for fila in filas:
            escritor.writerow([celda_segura(fila[clave]) for clave, _ in columnas])
    except BaseException:
        archivo.close()
        raise
    archivo.seek(0)
    return archivo
