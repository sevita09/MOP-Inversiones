"""Los splits que informa Yahoo se detectan solos y rehacen la historia del papel (D1)."""
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd

import app.servicios.sincronizador as sincronizador
import app.servicios.splits as splits
from app.repositorios import retornos as repo_retornos
from app.repositorios import splits as repo_splits
from app.repositorios.velas import obtener_velas
from app.repositorios.velas import guardar_velas
from app.servicios.adr import ratio_adr
from app.servicios.descarga import convertir_historia
from app.servicios.sincronizador import sincronizar_todo

AHORA = datetime(2026, 8, 5, 15, 0, tzinfo=timezone.utc)
UN_DIA = 86400
JUL_30 = int(datetime(2026, 7, 30, 3, tzinfo=timezone.utc).timestamp())
AGO_3 = int(datetime(2026, 8, 3, 3, tzinfo=timezone.utc).timestamp())
AGO_4 = AGO_3 + UN_DIA


def vela(ticker, ts, cierre, **extra):
    return {
        "ticker": ticker, "temporalidad": "D", "ts": ts,
        "apertura": cierre, "maximo": cierre, "minimo": cierre,
        "cierre": cierre, "volumen": 100.0, **extra,
    }


# --- la marca en la descarga ---


def test_la_descarga_marca_el_dia_del_split():
    indice = pd.to_datetime([JUL_30, AGO_3, AGO_4], unit="s", utc=True)
    historia = pd.DataFrame(
        {
            "Open": [8100.0, 8100.0, 7840.0], "High": [8200.0, 8200.0, 7900.0],
            "Low": [8000.0, 8000.0, 7800.0], "Close": [8132.5, 8105.0, 7840.0],
            "Volume": [10.0, 10.0, 10.0], "Stock Splits": [0.0, 10.0, 0.0],
        },
        index=indice,
    )
    velas = convertir_historia(historia, "YPFD", "D")
    assert [v.get("split") for v in velas] == [None, 10.0, None]
    assert splits.splits_de(velas) == [("2026-08-03", 10.0)]


# --- el sync ---


def sincronizar_con_split(conexion, historia_nueva, delta, ticker="YPFD"):
    """Un sync de un papel cuyo delta diario trae la marca del split."""
    with patch.object(sincronizador, "todos_los_tickers", return_value=[ticker]), \
         patch.object(sincronizador, "TEMPORALIDADES", ["D"]), \
         patch.object(splits, "TEMPORALIDADES", ["D"]), \
         patch("app.config.ADR", {}), \
         patch.object(sincronizador, "descargar_velas", return_value=delta), \
         patch.object(splits, "descargar_velas", return_value=historia_nueva) as historia:
        resumen = sincronizar_todo(conexion, AHORA)
    return resumen, historia


def test_un_split_rehace_la_historia_del_papel(conexion):
    # Guardado en la escala vieja: $81.325 el 30/7
    guardar_velas(conexion, [vela("YPFD", JUL_30, 81325.0)])
    repo_retornos.guardar(
        conexion,
        [{"ticker": "YPFD", "temporalidad": "D", "moneda": "ARS", "ts": JUL_30, "retorno": 0.01}],
    )
    delta = [vela("YPFD", JUL_30, 8132.5), vela("YPFD", AGO_3, 8105.0, split=10.0)]
    historia = [vela("YPFD", JUL_30 - UN_DIA, 7952.5), vela("YPFD", JUL_30, 8132.5), vela("YPFD", AGO_3, 8105.0)]

    resumen, bajada = sincronizar_con_split(conexion, historia, delta)

    assert resumen["splits"] == ["YPFD 2026-08-03 10"]
    assert resumen["historias_rehechas"] == ["YPFD"]
    assert bajada.call_args.kwargs.get("desde") is None  # la historia entera
    assert [v["cierre"] for v in obtener_velas(conexion, "YPFD", "D")] == [7952.5, 8132.5, 8105.0]
    assert repo_retornos.contar(conexion) == 0  # se rehacen en el paso de retornos
    detectado = repo_splits.listar_detectados(conexion)[0]
    assert (detectado["ratio"], detectado["historia"], detectado["estado"]) == (10.0, 1, "pendiente")


def test_cada_split_se_atiende_una_sola_vez(conexion):
    delta = [vela("YPFD", AGO_3, 8105.0, split=10.0)]
    historia = [vela("YPFD", AGO_3, 8105.0)]
    sincronizar_con_split(conexion, historia, delta)
    resumen, bajada = sincronizar_con_split(conexion, historia, delta)
    assert resumen["splits"] == []
    bajada.assert_not_called()


def test_si_yahoo_no_da_la_historia_queda_pendiente_y_se_reintenta(conexion):
    guardar_velas(conexion, [vela("YPFD", JUL_30, 81325.0)])
    delta = [vela("YPFD", AGO_3, 8105.0, split=10.0)]

    resumen, _ = sincronizar_con_split(conexion, [], delta)
    assert resumen["historias_rehechas"] == []
    assert len(resumen["errores"]) == 1
    assert 81325.0 in [v["cierre"] for v in obtener_velas(conexion, "YPFD", "D")]  # no se borró nada

    # El sync siguiente ya no trae la marca, pero el split quedó anotado
    resumen, _ = sincronizar_con_split(conexion, [vela("YPFD", JUL_30, 8132.5)], [])
    assert resumen["historias_rehechas"] == ["YPFD"]
    # La del 3/8 ya estaba en la escala nueva: se conserva aunque Yahoo no la traiga
    assert [v["cierre"] for v in obtener_velas(conexion, "YPFD", "D")] == [8132.5, 8105.0]


def test_el_split_de_una_accion_con_adr_corrige_el_ratio(conexion):
    delta = [vela("SUPV", AGO_3, 800.0, split=2.0)]
    with patch.object(sincronizador, "todos_los_tickers", return_value=["SUPV"]), \
         patch.object(sincronizador, "TEMPORALIDADES", ["D"]), \
         patch.object(splits, "TEMPORALIDADES", ["D"]), \
         patch("app.config.ADR", {}), \
         patch.object(sincronizador, "descargar_velas", return_value=delta), \
         patch.object(splits, "descargar_velas", return_value=delta):
        sincronizar_todo(conexion, AHORA)
    assert ratio_adr(conexion, "SUPV") == 10  # 5 acciones por ADR → 10


# --- los que pasaron antes de esta versión ---


PARES = [("YPFD", None, "Panel líder"), ("ALUA", None, "Panel líder"), ("YPFD.ADR", None, "Panel líder")]


def test_busca_una_vez_los_splits_del_ultimo_anio(conexion):
    def descarga(ticker, temporalidad, desde=None, simbolo=None):
        if ticker == "YPFD":
            return [vela("YPFD", AGO_3, 8105.0, split=10.0)]
        return [vela(ticker, AGO_3, 100.0)]

    avisos = []
    with patch.object(splits, "TEMPORALIDADES", ["D"]), \
         patch.object(splits, "descargar_velas", descarga):
        resultado = splits.revisar_splits_que_pasaron(
            conexion, PARES, al_terminar=lambda: avisos.append(1), ahora=AHORA
        )

    assert resultado["encontrados"] == ["YPFD 2026-08-03 10"]
    assert resultado["rehechos"] == ["YPFD"]
    assert len(avisos) == len(PARES)
    # config.ADR ya trae el ratio de hoy: no se multiplica de nuevo
    assert ratio_adr(conexion, "YPFD") == 10
    assert splits.splits_revisados(conexion)


def test_la_revision_pide_solo_el_ultimo_anio(conexion):
    with patch.object(splits, "descargar_velas", return_value=[]) as descarga:
        splits.revisar_splits_que_pasaron(conexion, PARES[:1], ahora=AHORA)
    desde = descarga.call_args.kwargs["desde"]
    assert datetime.fromtimestamp(desde, tz=timezone.utc).date().isoformat() == "2025-08-05"


def test_revisados_el_sync_no_vuelve_a_buscarlos(conexion):
    etapas = [paso.etapa for paso in sincronizador.pasos_posteriores(conexion)]
    assert etapas[0] == "Splits que ya pasaron"
    with patch.object(splits, "descargar_velas", return_value=[]):
        splits.revisar_splits_que_pasaron(conexion, PARES, ahora=AHORA)
    etapas = [paso.etapa for paso in sincronizador.pasos_posteriores(conexion)]
    assert "Splits que ya pasaron" not in etapas


def test_si_falla_la_revision_se_repite_en_el_sync_siguiente(conexion):
    with patch.object(splits, "descargar_velas", side_effect=RuntimeError("sin red")):
        resultado = splits.revisar_splits_que_pasaron(conexion, PARES, ahora=AHORA)
    assert len(resultado["errores"]) == len(PARES)
    assert not splits.splits_revisados(conexion)


# --- particularidades de Yahoo ---


def historia_df(filas):
    """filas: (ts, cierre o None, split)."""
    indice = pd.to_datetime([ts for ts, _, _ in filas], unit="s", utc=True)
    cierres = [float("nan") if c is None else c for _, c, _ in filas]
    return pd.DataFrame(
        {"Open": cierres, "High": cierres, "Low": cierres, "Close": cierres,
         "Volume": [10.0] * len(filas), "Stock Splits": [s for _, _, s in filas]},
        index=indice,
    )


def test_un_split_en_una_fila_sin_precios_no_se_pierde():
    """SNDK, 20/11/2026: Yahoo pone el 8:1 en una fila sin cierre."""
    nov_19, nov_20, nov_23 = 1795064400, 1795150800, 1795410000  # 05:00 UTC (Nueva York)
    velas = convertir_historia(
        historia_df([(nov_19, 94.39, 0.0), (nov_20, None, 8.0), (nov_23, 87.71, 0.0)]), "SNDK", "D"
    )
    assert [v["ts"] for v in velas] == [nov_19, nov_23]
    assert splits.splits_de(velas) == [("2026-11-20", 8.0)]


def test_si_la_fila_del_split_es_la_ultima_la_marca_va_a_la_anterior():
    nov_19, nov_20 = 1795064400, 1795150800
    velas = convertir_historia(historia_df([(nov_19, 94.39, 0.0), (nov_20, None, 8.0)]), "SNDK", "D")
    assert splits.splits_de(velas) == [("2026-11-20", 8.0)]


def con_temporalidad(v, temporalidad):
    return dict(v, temporalidad=temporalidad)


def test_si_yahoo_no_ajusto_la_historia_se_ajusta_aca(conexion):
    """MIRG: Yahoo informa el 10:1 del 3/8 pero su historia sigue en la escala vieja."""
    jul_31 = AGO_3 - 3 * UN_DIA
    jul_1 = int(datetime(2026, 7, 1, 3, tzinfo=timezone.utc).timestamp())
    ago_1 = int(datetime(2026, 8, 1, 3, tzinfo=timezone.utc).timestamp())
    lunes_previo = AGO_3 - 7 * UN_DIA
    historia = {
        "H": [con_temporalidad(vela("MIRG", jul_31 + 14 * 3600, 16350.0), "H"),
              con_temporalidad(vela("MIRG", AGO_3 + 14 * 3600, 1640.0), "H")],
        "D": [vela("MIRG", JUL_30, 16675.0), vela("MIRG", jul_31, 16350.0),
              vela("MIRG", AGO_3, 1640.0), vela("MIRG", AGO_4, 1620.0)],
        "S": [con_temporalidad(vela("MIRG", lunes_previo, 16350.0), "S"),
              con_temporalidad(vela("MIRG", AGO_3, 1620.0), "S")],
        "M": [con_temporalidad(vela("MIRG", jul_1, 16350.0), "M"),
              # Agosto arranca un sábado (antes del corte) pero solo tiene ruedas nuevas
              con_temporalidad(dict(vela("MIRG", ago_1, 1620.0), apertura=16000.0), "M")],
    }
    repo_splits.registrar_detectado(conexion, "MIRG", "2026-08-03", 10.0)
    with patch.object(splits, "bajar_historia", return_value=historia):
        rehechos, _ = splits.rehacer_pendientes(conexion, {}, AHORA)

    assert rehechos == ["MIRG"]
    cierres = lambda t: [round(v["cierre"], 2) for v in obtener_velas(conexion, "MIRG", t)]
    assert cierres("D") == [1667.5, 1635.0, 1640.0, 1620.0]
    assert cierres("H") == [1635.0, 1640.0]
    assert cierres("S") == [1635.0, 1620.0]
    assert cierres("M") == [1635.0, 1620.0]
    agosto = obtener_velas(conexion, "MIRG", "M")[-1]
    assert agosto["apertura"] == 1640.0  # rearmada con las diarias, no dividida
    assert obtener_velas(conexion, "MIRG", "D")[0]["volumen"] == 1000.0  # 100 × 10


def test_si_yahoo_ajusto_la_historia_no_se_toca(conexion):
    historia = {"D": [vela("YPFD", JUL_30, 8132.5), vela("YPFD", AGO_3, 8105.0)]}
    repo_splits.registrar_detectado(conexion, "YPFD", "2026-08-03", 10.0)
    with patch.object(splits, "bajar_historia", return_value=historia):
        splits.rehacer_pendientes(conexion, {}, AHORA)
    assert [v["cierre"] for v in obtener_velas(conexion, "YPFD", "D")] == [8132.5, 8105.0]


def test_un_split_inverso_sin_ajustar_tambien_se_ajusta(conexion):
    """ETHA, 1:3 inverso: el precio se triplica de un día al otro."""
    historia = {"D": [vela("ETHA", JUL_30, 20.0), vela("ETHA", AGO_3, 61.0)]}
    repo_splits.registrar_detectado(conexion, "ETHA", "2026-08-03", 1 / 3)
    with patch.object(splits, "bajar_historia", return_value=historia):
        splits.rehacer_pendientes(conexion, {}, AHORA)
    assert [round(v["cierre"], 2) for v in obtener_velas(conexion, "ETHA", "D")] == [60.0, 61.0]


def test_se_conservan_las_velas_posteriores_al_split_que_yahoo_no_devuelve(conexion):
    """SNDK: después del 8:1 Yahoo saltó del 20/11 al 1/12, pero la base ya tenía esas ruedas."""
    nov_18, nov_19, nov_23, dic_1 = 1794978000, 1795064400, 1795410000, 1796101200
    guardar_velas(conexion, [
        vela("SNDK", nov_18 - UN_DIA, 797.24),  # escala vieja, sin equivalente en Yahoo: se va
        vela("SNDK", nov_19, 94.39),
        vela("SNDK", nov_23, 87.71),  # escala nueva, Yahoo no la devuelve: se queda
    ])
    historia = {"D": [vela("SNDK", nov_18, 97.03), vela("SNDK", nov_19, 94.39), vela("SNDK", dic_1, 93.87)]}
    repo_splits.registrar_detectado(conexion, "SNDK", "2026-11-20", 8.0)
    with patch.object(splits, "bajar_historia", return_value=historia):
        splits.rehacer_pendientes(conexion, {}, AHORA)
    assert [v["cierre"] for v in obtener_velas(conexion, "SNDK", "D")] == [97.03, 94.39, 87.71, 93.87]
