"""Retornos logarítmicos precalculados: la base de estacionalidad y correlaciones."""
import math
from datetime import datetime, timedelta, timezone

from app.repositorios import configuracion as repo_config
from app.repositorios import retornos as repo
from app.repositorios.tasas_dolar import guardar_tasas
from app.repositorios.velas import guardar_velas
from app.servicios.retornos import (
    CLAVE_VERSION,
    VERSION_RETORNOS,
    calcular,
    recalcular_serie,
    recalcular_todo,
    tickers_a_recalcular,
)

UN_DIA = 86400


def _ts(fecha: str) -> int:
    return int(datetime.strptime(fecha, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def _velas(conexion, ticker, desde, precios, faltantes=(), hora=0):
    """Velas diarias desde `desde`; `hora` (UTC) imita el ts de cada mercado."""
    inicio = datetime.strptime(desde, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    inicio += timedelta(hours=hora)
    guardar_velas(
        conexion,
        [
            {
                "ticker": ticker,
                "temporalidad": "D",
                "ts": int((inicio + timedelta(days=i)).timestamp()),
                "apertura": precio,
                "maximo": precio,
                "minimo": precio,
                "cierre": precio,
                "volumen": 100,
                "es_faltante": 1 if i in faltantes else 0,
            }
            for i, precio in enumerate(precios)
        ],
    )


def _serie(velas_precios, ticker="GGAL", temporalidad="D", moneda="ARS"):
    """Arma velas sueltas (sin base) para probar el cálculo puro."""
    return [
        {"ts": (i + 1) * UN_DIA, "cierre": precio, "es_faltante": 0}
        for i, precio in enumerate(velas_precios)
    ]


# --- cálculo ---


def test_el_retorno_es_el_logaritmo_del_cociente():
    retornos = calcular(_serie([100, 110]), "GGAL", "D", "ARS")
    assert len(retornos) == 1
    assert retornos[0]["retorno"] == round(math.log(1.1), 8)
    assert retornos[0]["ts"] == 2 * UN_DIA  # se ata a la vela de llegada


def test_los_logaritmicos_se_suman_en_el_tiempo():
    """La propiedad por la que se usan: el retorno del tramo es la suma."""
    retornos = calcular(_serie([100, 110, 121]), "GGAL", "D", "ARS")
    total = sum(r["retorno"] for r in retornos)
    assert round(total, 8) == round(math.log(121 / 100), 8)


def test_subir_y_bajar_lo_mismo_vuelve_a_cero():
    retornos = calcular(_serie([100, 200, 100]), "GGAL", "D", "ARS")
    assert round(sum(r["retorno"] for r in retornos), 8) == 0.0


def test_una_vela_faltante_no_genera_retorno():
    """Un placeholder no es un precio que existió: no se inventa el salto."""
    velas = _serie([100, 110, 121])
    velas[1]["es_faltante"] = 1

    retornos = calcular(velas, "GGAL", "D", "ARS")
    assert len(retornos) == 1
    # El único retorno va del 100 al 121, saltando la faltante, y se ata al final
    assert retornos[0]["ts"] == 3 * UN_DIA
    assert retornos[0]["retorno"] == round(math.log(1.21), 8)


def test_una_serie_de_una_vela_no_tiene_retornos():
    assert calcular(_serie([100]), "GGAL", "D", "ARS") == []


def test_los_precios_invalidos_se_descartan():
    velas = _serie([100, 0, 110])
    assert len(calcular(velas, "GGAL", "D", "ARS")) == 1


# --- persistencia y actualización ---


def test_recalcular_guarda_la_serie(conexion):
    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121])

    assert recalcular_serie(conexion, "GGAL", "D", "ARS") == 2
    serie = repo.obtener(conexion, "GGAL", "D", "ARS")
    assert [round(r["retorno"], 6) for r in serie] == [round(math.log(1.1), 6)] * 2


def test_la_actualizacion_es_incremental(conexion):
    """Tras un sync se rehace el último retorno y se suman los nuevos, no diez años."""
    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121])
    assert recalcular_serie(conexion, "GGAL", "D", "ARS") == 2

    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121, 133.1, 146.41])
    assert recalcular_serie(conexion, "GGAL", "D", "ARS") == 3  # el último + los dos nuevos
    assert len(repo.obtener(conexion, "GGAL", "D", "ARS")) == 4


def test_recalcular_completo_rehace_todo(conexion):
    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121])
    recalcular_serie(conexion, "GGAL", "D", "ARS")
    assert recalcular_serie(conexion, "GGAL", "D", "ARS", completo=True) == 2


# --- paso del tiempo: la vela en curso cambia entre un sync y el siguiente ---


def _retornos(conexion, ticker="GGAL", temporalidad="D", moneda="ARS"):
    return [round(r["retorno"], 8) for r in repo.obtener(conexion, ticker, temporalidad, moneda)]


def test_el_retorno_de_la_vela_en_curso_se_actualiza(conexion):
    """El bug de v8.1: el retorno quedaba con el precio del primer sync de la rueda."""
    _velas(conexion, "GGAL", "2026-01-05", [100, 105])  # 10:15, la rueda recién abre
    recalcular_serie(conexion, "GGAL", "D", "ARS")

    _velas(conexion, "GGAL", "2026-01-05", [100, 90])  # al cierre terminó cayendo
    recalcular_serie(conexion, "GGAL", "D", "ARS")

    assert _retornos(conexion) == [round(math.log(0.9), 8)]


def test_al_abrir_la_rueda_siguiente_la_anterior_queda_con_su_cierre(conexion):
    """La rueda en curso del sync anterior cierra en el mismo sync que trae la nueva."""
    _velas(conexion, "GGAL", "2026-01-05", [100, 105])
    recalcular_serie(conexion, "GGAL", "D", "ARS")

    _velas(conexion, "GGAL", "2026-01-05", [100, 90, 95])
    recalcular_serie(conexion, "GGAL", "D", "ARS")

    assert _retornos(conexion) == [round(math.log(0.9), 8), round(math.log(95 / 90), 8)]


def test_la_suma_del_periodo_da_el_cambio_real(conexion):
    """Varios syncs con la vela moviéndose: el total tiene que ser ln(final/inicial)."""
    for precios in ([100, 101], [100, 97], [100, 97, 99], [100, 97, 93], [100, 97, 93, 120]):
        _velas(conexion, "GGAL", "2026-01-05", precios)
        recalcular_serie(conexion, "GGAL", "D", "ARS")

    assert round(sum(_retornos(conexion)), 6) == round(math.log(120 / 100), 6)


def test_en_usd_con_adr_el_incremental_encadena_contra_la_vela_del_adr(conexion):
    """La serie del ADR tiene la hora de NYSE (05:00 UTC) y la local la de BYMA
    (03:00): buscar la vela previa en la local cae en la misma rueda, y el
    recálculo se quedaba sin con qué encadenar el último retorno (lo borraba)."""
    _velas(conexion, "GGAL", "2026-01-05", [1000, 1100, 1210], hora=3)
    _velas(conexion, "GGAL.ADR", "2026-01-05", [10, 11, 12.1], hora=5)
    recalcular_serie(conexion, "GGAL", "D", "USD")
    for _ in range(3):  # syncs sin velas nuevas: no tiene que perder nada
        recalcular_serie(conexion, "GGAL", "D", "USD")
    assert _retornos(conexion, moneda="USD") == [round(math.log(1.1), 8)] * 2

    _velas(conexion, "GGAL.ADR", "2026-01-05", [10, 11, 9.9], hora=5)  # la rueda en curso cae
    recalcular_serie(conexion, "GGAL", "D", "USD")
    assert _retornos(conexion, moneda="USD") == [round(math.log(1.1), 8), round(math.log(0.9), 8)]


def test_si_la_ultima_vela_pasa_a_faltante_su_retorno_se_borra(conexion):
    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121])
    recalcular_serie(conexion, "GGAL", "D", "ARS")

    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121], faltantes=(2,))
    recalcular_serie(conexion, "GGAL", "D", "ARS")

    assert _retornos(conexion) == [round(math.log(1.1), 8)]


def test_recalcular_completo_borra_retornos_que_ya_no_corresponden(conexion):
    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121])
    repo.guardar(
        conexion,
        [{"ticker": "GGAL", "temporalidad": "D", "moneda": "ARS", "ts": _ts("2025-12-01"), "retorno": 9.9}],
    )

    recalcular_serie(conexion, "GGAL", "D", "ARS", completo=True)

    assert _retornos(conexion) == [round(math.log(1.1), 8)] * 2


def test_una_base_vieja_se_recalcula_entera_una_sola_vez(conexion):
    """Al actualizar, el primer sync rehace los retornos congelados de toda la historia."""
    _velas(conexion, "GGAL", "2026-01-05", [100, 90, 95])
    congelado = {"ticker": "GGAL", "temporalidad": "D", "moneda": "ARS", "retorno": 0.05}
    repo.guardar(
        conexion,
        [
            {**congelado, "ts": _ts("2026-01-06")},  # quedó con el 105 del primer sync
            {**congelado, "ts": _ts("2026-01-07"), "retorno": round(math.log(95 / 90), 8)},
        ],
    )

    resumen = recalcular_todo(conexion)
    assert resumen["completo"] is True
    assert _retornos(conexion)[0] == round(math.log(0.9), 8)
    assert repo_config.leer(conexion, CLAVE_VERSION) == str(VERSION_RETORNOS)

    assert recalcular_todo(conexion)["completo"] is False  # de ahí en más, incremental


def test_en_usd_el_retorno_descuenta_el_dolar(conexion):
    """Si el precio y el dólar suben lo mismo, en dólares no pasó nada."""
    _velas(conexion, "COME", "2026-01-05", [100, 200])
    guardar_tasas(
        conexion,
        [
            {"fecha": "2026-01-05", "tipo": "CCL", "valor": 1000},
            {"fecha": "2026-01-06", "tipo": "CCL", "valor": 2000},
        ],
    )

    recalcular_serie(conexion, "COME", "D", "ARS")
    recalcular_serie(conexion, "COME", "D", "USD")
    assert round(repo.obtener(conexion, "COME", "D", "ARS")[0]["retorno"], 6) == round(
        math.log(2), 6
    )
    assert round(repo.obtener(conexion, "COME", "D", "USD")[0]["retorno"], 6) == 0.0


def test_el_retorno_mensual_en_usd_usa_el_ccl_del_cierre_de_cada_mes(conexion):
    """Sin ADR, el mes en dólares es el cambio entre los cierres diarios en
    dólares de fin de mes, no el cierre en pesos dividido por el CCL del día 1."""
    guardar_velas(
        conexion,
        [
            {"ticker": "ALUA", "temporalidad": "M", "ts": _ts(fecha), "apertura": precio,
             "maximo": precio, "minimo": precio, "cierre": precio, "volumen": 100, "es_faltante": 0}
            for fecha, precio in (("2026-08-01", 100), ("2026-09-01", 150))
        ],
    )
    _velas(conexion, "ALUA", "2026-08-31", [100, 100])  # 31/8 y 1/9
    _velas(conexion, "ALUA", "2026-09-30", [150])
    guardar_tasas(
        conexion,
        [
            {"fecha": fecha, "tipo": "CCL", "valor": valor}
            for fecha, valor in (
                ("2026-08-01", 1000), ("2026-08-31", 1000), ("2026-09-01", 1000), ("2026-09-30", 1500)
            )
        ],
    )

    recalcular_serie(conexion, "ALUA", "M", "USD")
    retorno = repo.obtener(conexion, "ALUA", "M", "USD")[0]["retorno"]
    # En septiembre el precio subió 50% y el dólar también: en dólares no ganó
    # nada. Dividiendo el cierre por el CCL del 1/9 daba +40,5% (ln 1,5)
    assert round(retorno, 6) == 0.0


def test_recalcular_todo_recorre_el_universo(conexion):
    _velas(conexion, "GGAL", "2026-01-05", [100, 110])
    _velas(conexion, "PAMP", "2026-01-05", [50, 55])

    resumen = recalcular_todo(conexion)
    assert resumen["errores"] == []
    assert repo.contar(conexion) > 0
    assert len(repo.obtener(conexion, "PAMP", "D", "ARS")) == 1


# --- consultas cruzadas ---


def test_alineados_indexa_por_fecha(conexion):
    """La forma que necesitan las correlaciones: qué hizo cada papel ese día."""
    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121])
    _velas(conexion, "PAMP", "2026-01-05", [50, 45, 45])
    recalcular_serie(conexion, "GGAL", "D", "ARS")
    recalcular_serie(conexion, "PAMP", "D", "ARS")

    matriz = repo.alineados(conexion, ["GGAL", "PAMP"], "D", "ARS")
    assert len(matriz) == 2
    primera = matriz[_ts("2026-01-06")]
    assert set(primera) == {"GGAL", "PAMP"}
    assert primera["GGAL"] > 0 and primera["PAMP"] < 0


def test_alineados_omite_al_papel_que_no_opero(conexion):
    """Sin retorno ese día el papel no aparece: quien consulta decide qué hacer."""
    _velas(conexion, "GGAL", "2026-01-05", [100, 110, 121])
    _velas(conexion, "PAMP", "2026-01-05", [50, 55])
    recalcular_serie(conexion, "GGAL", "D", "ARS")
    recalcular_serie(conexion, "PAMP", "D", "ARS")

    matriz = repo.alineados(conexion, ["GGAL", "PAMP"], "D", "ARS")
    assert set(matriz[_ts("2026-01-07")]) == {"GGAL"}


def test_alineados_cruza_por_dia_no_por_hora(conexion):
    """Cada mercado cierra a su hora: BYMA 03:00 UTC, NYSE 04:00.

    Cruzando por ts exacto un papel local nunca encontraría pareja con un CEDEAR
    ni con la serie de un ADR, y la correlación entre mercados daría vacío.
    """
    repo.guardar(
        conexion,
        [
            {"ticker": "ALUA", "temporalidad": "D", "moneda": "USD",
             "ts": _ts("2026-01-06") + 3 * 3600, "retorno": 0.01},
            {"ticker": "AAPL", "temporalidad": "D", "moneda": "USD",
             "ts": _ts("2026-01-06") + 4 * 3600, "retorno": 0.02},
        ],
    )

    matriz = repo.alineados(conexion, ["ALUA", "AAPL"], "D", "USD")
    assert len(matriz) == 1  # la misma rueda, no dos
    fila = matriz[_ts("2026-01-06")]  # indexada a la medianoche del día
    assert fila == {"ALUA": 0.01, "AAPL": 0.02}


def test_alineados_sin_tickers_no_consulta(conexion):
    assert repo.alineados(conexion, [], "D", "ARS") == {}


def test_el_recalculo_avisa_cada_papel_terminado(conexion):
    """El sync cuenta los retornos papel por papel (el botón Actualizar avanza)."""
    avisos = []
    recalcular_todo(conexion, al_terminar_ticker=lambda: avisos.append(1))
    assert len(avisos) == len(tickers_a_recalcular(conexion))
