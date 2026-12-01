from __future__ import annotations

import sqlite3
from typing import Iterable, Optional


def guardar_velas(conexion: sqlite3.Connection, velas: Iterable[dict]) -> int:
    """Inserta o reemplaza velas. Devuelve cuántas se guardaron."""
    filas = [
        (
            vela["ticker"],
            vela["temporalidad"],
            vela["ts"],
            vela["apertura"],
            vela["maximo"],
            vela["minimo"],
            vela["cierre"],
            vela.get("volumen", 0.0),
            vela.get("es_faltante", 0),
        )
        for vela in velas
    ]
    conexion.executemany(
        """
        INSERT OR REPLACE INTO velas
        (ticker, temporalidad, ts, apertura, maximo, minimo, cierre, volumen, es_faltante)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        filas,
    )
    conexion.commit()
    return len(filas)


def obtener_ultimo_ts(
    conexion: sqlite3.Connection, ticker: str, temporalidad: str
) -> Optional[int]:
    """Timestamp de la vela más reciente guardada, o None si no hay ninguna."""
    fila = conexion.execute(
        "SELECT MAX(ts) AS ultimo FROM velas WHERE ticker = ? AND temporalidad = ?",
        (ticker, temporalidad),
    ).fetchone()
    return fila["ultimo"]


def obtener_calendario(
    conexion: sqlite3.Connection,
    tickers: list,
    temporalidad: str,
    desde: Optional[int] = None,
    hasta: Optional[int] = None,
) -> list:
    """Timestamps donde al menos uno de los tickers tiene vela real, ordenados.

    Sin `desde` ni `hasta`, toda la historia.
    """
    if not tickers:
        return []
    marcadores = ",".join("?" * len(tickers))
    filas = conexion.execute(
        f"""
        SELECT DISTINCT ts FROM velas
        WHERE temporalidad = ? AND ts BETWEEN ? AND ?
          AND es_faltante = 0 AND ticker IN ({marcadores})
        ORDER BY ts
        """,
        [
            temporalidad,
            desde if desde is not None else -(2**62),
            hasta if hasta is not None else 2**62,
            *tickers,
        ],
    ).fetchall()
    return [fila["ts"] for fila in filas]


def obtener_ts_a_reintentar(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    desde: Optional[int],
    maximo_intentos: int,
) -> list:
    """Faltantes que todavía vale la pena pedirle a Yahoo, ordenados.

    Los que no agotaron sus intentos y, con `desde`, los que no son más viejos
    que eso (Yahoo no da la horaria de hace más de 730 días).
    """
    filas = conexion.execute(
        """
        SELECT v.ts FROM velas v
        LEFT JOIN intentos_faltantes i
          ON i.ticker = v.ticker AND i.temporalidad = v.temporalidad AND i.ts = v.ts
        WHERE v.ticker = ? AND v.temporalidad = ? AND v.es_faltante = 1
          AND v.ts >= ? AND COALESCE(i.intentos, 0) < ?
        ORDER BY v.ts
        """,
        (ticker, temporalidad, desde if desde is not None else -(2**62), maximo_intentos),
    ).fetchall()
    return [fila["ts"] for fila in filas]


def anotar_intentos(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    fallidos: Iterable[int],
    recuperados: Iterable[int] = (),
) -> None:
    """Suma un intento a los faltantes que Yahoo no devolvió y olvida los recuperados."""
    conexion.executemany(
        """
        INSERT INTO intentos_faltantes (ticker, temporalidad, ts, intentos)
        VALUES (?, ?, ?, 1)
        ON CONFLICT (ticker, temporalidad, ts) DO UPDATE SET intentos = intentos + 1
        """,
        [(ticker, temporalidad, ts) for ts in fallidos],
    )
    conexion.executemany(
        "DELETE FROM intentos_faltantes WHERE ticker = ? AND temporalidad = ? AND ts = ?",
        [(ticker, temporalidad, ts) for ts in recuperados],
    )
    conexion.commit()


def borrar_serie(conexion: sqlite3.Connection, ticker: str, temporalidad: str) -> None:
    """Borra las velas de una serie y sus intentos de reparación (para rehacerla entera)."""
    for tabla in ("velas", "intentos_faltantes"):
        conexion.execute(
            f"DELETE FROM {tabla} WHERE ticker = ? AND temporalidad = ?", (ticker, temporalidad)
        )
    conexion.commit()


def contar_faltantes(conexion: sqlite3.Connection) -> list:
    """Cantidad de velas faltantes por ticker y temporalidad."""
    filas = conexion.execute(
        """
        SELECT ticker, temporalidad, COUNT(*) AS faltantes
        FROM velas WHERE es_faltante = 1
        GROUP BY ticker, temporalidad
        ORDER BY ticker, temporalidad
        """
    ).fetchall()
    return [dict(fila) for fila in filas]


def marcar_velas_en_cero(conexion: sqlite3.Connection) -> int:
    """Marca como faltantes las velas con algún precio en cero o negativo."""
    cursor = conexion.execute(
        """
        UPDATE velas SET es_faltante = 1
        WHERE es_faltante = 0
          AND (apertura <= 0 OR maximo <= 0 OR minimo <= 0 OR cierre <= 0)
        """
    )
    conexion.commit()
    return cursor.rowcount


def obtener_ultima_vela(
    conexion: sqlite3.Connection, ticker: str, temporalidad: str
) -> Optional[dict]:
    """La vela más reciente completa, o None si no hay ninguna."""
    fila = conexion.execute(
        "SELECT * FROM velas WHERE ticker = ? AND temporalidad = ? ORDER BY ts DESC LIMIT 1",
        (ticker, temporalidad),
    ).fetchone()
    return dict(fila) if fila else None


def obtener_ultimas_velas(
    conexion: sqlite3.Connection, ticker: str, temporalidad: str, limite: int
) -> list[dict]:
    """Las últimas `limite` velas, ordenadas por ts ascendente."""
    filas = conexion.execute(
        "SELECT * FROM velas WHERE ticker = ? AND temporalidad = ? ORDER BY ts DESC LIMIT ?",
        (ticker, temporalidad, limite),
    ).fetchall()
    return [dict(fila) for fila in reversed(filas)]


def obtener_velas(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    desde: Optional[int] = None,
    hasta: Optional[int] = None,
) -> list[dict]:
    """Devuelve las velas del ticker/temporalidad ordenadas por ts ascendente."""
    consulta = "SELECT * FROM velas WHERE ticker = ? AND temporalidad = ?"
    parametros: list = [ticker, temporalidad]
    if desde is not None:
        consulta += " AND ts >= ?"
        parametros.append(desde)
    if hasta is not None:
        consulta += " AND ts <= ?"
        parametros.append(hasta)
    consulta += " ORDER BY ts"
    return [dict(fila) for fila in conexion.execute(consulta, parametros)]
