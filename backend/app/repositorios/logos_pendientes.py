"""La lista de papeles sin logo y el día en que se buscó por última vez."""
from __future__ import annotations

import sqlite3
from typing import Iterable


def listar(conexion: sqlite3.Connection) -> dict[str, str]:
    """{ticker: día del último intento (AAAA-MM-DD)}."""
    filas = conexion.execute("SELECT ticker, ultimo_intento FROM logos_pendientes").fetchall()
    return {fila["ticker"]: fila["ultimo_intento"] for fila in filas}


def anotar(conexion: sqlite3.Connection, tickers: Iterable[str], dia: str) -> None:
    """Los deja en la lista con el intento de ese día."""
    conexion.executemany(
        "INSERT OR REPLACE INTO logos_pendientes (ticker, ultimo_intento) VALUES (?, ?)",
        [(ticker, dia) for ticker in tickers],
    )
    conexion.commit()


def quitar(conexion: sqlite3.Connection, tickers: Iterable[str]) -> None:
    """Los saca de la lista: ya tienen logo."""
    conexion.executemany(
        "DELETE FROM logos_pendientes WHERE ticker = ?", [(ticker,) for ticker in tickers]
    )
    conexion.commit()
