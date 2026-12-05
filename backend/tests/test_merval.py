"""El MERVAL: el ^MERV hasta el 16/10/2026 y el MSCI Merval desde el 19/10 (C5, A6)."""
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd
import pytest

from app.repositorios.velas import guardar_velas, obtener_velas
from app.servicios import merval
from app.servicios.descarga import descargar_velas, sin_relleno
from app.servicios.sincronizador import hay_que_bajar, pasos_posteriores

DIA = merval._ts_del_dia
AHORA = datetime(2026, 12, 5, 15, tzinfo=timezone.utc)  # sábado: fuera de rueda


def vela(ticker, temporalidad, ts, cierre, apertura=None, maximo=None, minimo=None, volumen=1000.0):
    return {
        "ticker": ticker,
        "temporalidad": temporalidad,
        "ts": ts,
        "apertura": apertura or cierre,
        "maximo": maximo or cierre,
        "minimo": minimo or cierre,
        "cierre": cierre,
        "volumen": volumen,
        "es_faltante": 0,
    }


def diarias(ticker, cierres, volumen=1000.0):
    return [vela(ticker, "D", DIA(dia), cierre, volumen=volumen) for dia, cierre in cierres.items()]


def a_las(dia, hora, minuto=0):
    """Un instante en UTC."""
    return int(datetime.fromisoformat(dia).replace(hour=hora, minute=minuto, tzinfo=timezone.utc).timestamp())


def cierre_del_indice(conexion, dia, temporalidad="D"):
    filas = [v for v in obtener_velas(conexion, "MERVAL", temporalidad) if v["ts"] == DIA(dia)]
    return filas[0]["cierre"] if filas else None


@pytest.fixture
def canasta_de_dos(monkeypatch):
    """Un índice de dos papeles para seguir las cuentas a mano."""
    monkeypatch.setattr(merval, "COMPOSICION", {"GGAL": 50, "YPFD": 50})


# --- el empalme ---


def test_la_historia_del_merv_pasa_a_base_100000_una_sola_vez(conexion):
    guardar_velas(conexion, [
        vela("MERVAL", "D", DIA("2026-10-16"), 2_848_945.25),
        vela("MERVAL", "H", a_las("2026-10-16", 19), 2_848_945.25),
        vela("MERVAL", "M", DIA("2026-10-01"), 2_848_945.25),
        vela("MERVAL", "H", a_las("2026-11-19", 21), 80_775.0),  # ya es el MSCI
    ])
    assert merval.pasar_a_base_msci(conexion) == 3
    assert cierre_del_indice(conexion, "2026-10-16") == pytest.approx(100_000)
    assert cierre_del_indice(conexion, "2026-10-01", "M") == pytest.approx(100_000)
    horarias = obtener_velas(conexion, "MERVAL", "H")
    assert [round(v["cierre"], 2) for v in horarias] == [100_000, 80_775]

    assert merval.pasar_a_base_msci(conexion) == 0  # la segunda vez no hace nada
    assert cierre_del_indice(conexion, "2026-10-16") == pytest.approx(100_000)


# --- la descarga ---


def test_el_simbolo_y_lo_que_se_le_pide_a_yahoo(conexion):
    from app.servicios.descarga import simbolo_yahoo

    assert simbolo_yahoo("MERVAL") == "^768692-ARS-STRD"
    # Solo las horarias: sus diarias son un valor por día y las demás se arman acá
    assert hay_que_bajar(conexion, "MERVAL", "H", AHORA)
    for temporalidad in ("D", "S", "M"):
        assert not hay_que_bajar(conexion, "MERVAL", temporalidad, AHORA)
    assert hay_que_bajar(conexion, "GGAL", "D", AHORA)


def test_las_horarias_planas_del_indice_son_relleno():
    indice = pd.DatetimeIndex(
        ["2026-12-04 07:00", "2026-12-04 08:00", "2026-12-04 17:00"], tz="America/New_York"
    )
    historia = pd.DataFrame(
        {
            "Open": [81288.4, 81288.4, 83318.3],
            "High": [81288.4, 81747.8, 83318.3],
            "Low": [81288.4, 81220.2, 83318.3],
            "Close": [81288.4, 81347.3, 83318.3],
            "Volume": [0, 0, 0],
        },
        index=indice,
    )
    with patch("yfinance.Ticker") as ticker:
        ticker.return_value.history.return_value = historia
        del_indice = descargar_velas("MERVAL", "H", desde=0)
        de_un_papel = descargar_velas("GGAL", "H", desde=0)
    assert [v["cierre"] for v in del_indice] == [81347.3]  # la de las 8, la única real
    assert len(de_un_papel) == 3  # un papel ilíquido sí puede pasar una hora quieto
    assert sin_relleno(de_un_papel) == [de_un_papel[1]]


# --- las diarias del MSCI ---


def horarias_del_19_11():
    """De 8 a 16 de Nueva York: 13 a 21 UTC."""
    return [
        vela("MERVAL", "H", a_las("2026-11-19", 13), 82655.7, apertura=82331.2, maximo=83081.8, minimo=82214.8),
        vela("MERVAL", "H", a_las("2026-11-19", 17), 82050.6, apertura=81863.7, maximo=82188.4, minimo=80595.8),
        vela("MERVAL", "H", a_las("2026-11-19", 21), 80774.96, apertura=80800.0, maximo=80900.0, minimo=80700.0),
    ]


def test_la_diaria_sale_de_las_horarias_con_el_cierre_oficial(conexion):
    guardar_velas(conexion, horarias_del_19_11())
    assert merval.armar_diarias(conexion, {"2026-11-19": 80775.0}) == 1
    [diaria] = obtener_velas(conexion, "MERVAL", "D")
    assert diaria["ts"] == DIA("2026-11-19")  # medianoche de Buenos Aires, como BYMA
    assert (diaria["apertura"], diaria["maximo"], diaria["minimo"], diaria["cierre"]) == (
        82331.2, 83081.8, 80595.8, 80775.0,
    )


def test_sin_cierre_oficial_cierra_con_la_ultima_horaria(conexion):
    guardar_velas(conexion, horarias_del_19_11())
    merval.armar_diarias(conexion, {})
    assert cierre_del_indice(conexion, "2026-11-19") == 80774.96


def test_una_diaria_armada_no_se_pisa_sin_su_cierre_oficial(conexion):
    """El 27/11 (medio día en EE.UU.) las horarias cortan a las 12:30 de Nueva York."""
    guardar_velas(conexion, [
        vela("MERVAL", "H", a_las("2026-11-27", 14, 30), 84357.5, maximo=86401.3, minimo=84000.0),
        vela("MERVAL", "H", a_las("2026-11-27", 17, 30), 83190.5, apertura=83500.0, minimo=83187.1),
    ])
    merval.armar_diarias(conexion, {"2026-11-27": 83902.8})
    assert cierre_del_indice(conexion, "2026-11-27") == 83902.8
    # Cuando el día sale de la ventana de Yahoo, la diaria queda como estaba
    assert merval.armar_diarias(conexion, {}) == 0
    assert cierre_del_indice(conexion, "2026-11-27") == 83902.8


# --- los huecos, con la canasta ---


def precios_de_la_canasta(conexion):
    guardar_velas(conexion, diarias("GGAL", {
        "2026-10-16": 100, "2026-10-19": 110, "2026-10-20": 121, "2026-10-21": 121,
    }) + diarias("YPFD", {
        "2026-10-16": 100, "2026-10-19": 100, "2026-10-20": 100, "2026-10-21": 110,
    }))


def test_un_hueco_sigue_a_la_canasta_y_empalma_con_la_real(conexion, canasta_de_dos):
    precios_de_la_canasta(conexion)
    # La canasta vale 1; 1,05; 1,105 y 1,155. El índice real terminó 2% arriba de eso
    guardar_velas(conexion, diarias("MERVAL", {"2026-10-16": 100_000, "2026-10-21": 117_810}))
    assert merval.estimar_huecos(conexion) == 2
    assert cierre_del_indice(conexion, "2026-10-19") == pytest.approx(100_000 * 1.05 * 1.02 ** (1 / 3), abs=0.01)
    assert cierre_del_indice(conexion, "2026-10-20") == pytest.approx(100_000 * 1.105 * 1.02 ** (2 / 3), abs=0.01)
    # Se guardan como velas del índice: el benchmark de la cartera las usa
    assert all(v["es_faltante"] == 0 for v in obtener_velas(conexion, "MERVAL", "D"))


def test_apertura_y_extremos_salen_de_los_de_la_canasta(conexion, canasta_de_dos):
    guardar_velas(conexion, diarias("GGAL", {"2026-10-16": 100, "2026-10-20": 100}) + diarias(
        "YPFD", {"2026-10-16": 100, "2026-10-20": 100}
    ) + [
        vela("GGAL", "D", DIA("2026-10-19"), 100, apertura=96, maximo=104, minimo=94),
        vela("YPFD", "D", DIA("2026-10-19"), 100, apertura=100, maximo=100, minimo=100),
    ] + diarias("MERVAL", {"2026-10-16": 100_000, "2026-10-20": 100_000}))
    merval.estimar_huecos(conexion)
    [estimada] = [v for v in obtener_velas(conexion, "MERVAL", "D") if v["ts"] == DIA("2026-10-19")]
    assert (estimada["apertura"], estimada["maximo"], estimada["minimo"], estimada["cierre"]) == (
        98_000, 102_000, 97_000, 100_000,
    )


def test_un_hueco_sin_vela_real_despues_espera_al_dato(conexion, canasta_de_dos):
    precios_de_la_canasta(conexion)
    guardar_velas(conexion, diarias("MERVAL", {"2026-10-16": 100_000}))
    assert merval.estimar_huecos(conexion) == 0
    assert cierre_del_indice(conexion, "2026-10-19") is None


def test_un_feriado_con_volumen_cero_no_es_rueda(conexion, canasta_de_dos):
    """Yahoo repite el cierre con volumen 0 en todos los papeles (el 10/11)."""
    for ticker in ("GGAL", "YPFD"):
        guardar_velas(conexion, diarias(ticker, {"2026-10-16": 100, "2026-11-06": 100, "2026-11-11": 100})
                      + diarias(ticker, {"2026-11-10": 100}, volumen=0))
    guardar_velas(conexion, diarias("MERVAL", {"2026-10-16": 100_000, "2026-11-06": 84_000, "2026-11-11": 83_000}))
    assert merval.estimar_huecos(conexion) == 0
    assert cierre_del_indice(conexion, "2026-11-10") is None


def test_los_papeles_que_faltan_no_entran_y_los_pesos_se_renormalizan(conexion, monkeypatch):
    monkeypatch.setattr(merval, "COMPOSICION", {"GGAL": 50, "YPFD": 30, "BBAR": 20})
    precios_de_la_canasta(conexion)
    assert merval.Canasta(conexion).pesos == {"GGAL": 0.625, "YPFD": 0.375}


def test_la_composicion_publicada_suma_lo_que_dijeron_los_diarios():
    assert len(merval.COMPOSICION) == 19
    assert sum(merval.COMPOSICION.values()) == pytest.approx(99.15)


# --- semanas y meses ---


def test_semanas_y_meses_reemplazan_a_las_del_merv_sin_duplicarse(conexion):
    guardar_velas(conexion, [
        # Las que había dado Yahoo del ^MERV, ya en base 100.000
        vela("MERVAL", "S", DIA("2026-10-12"), 100_000),
        vela("MERVAL", "M", DIA("2026-10-01"), 100_000),
    ] + diarias("MERVAL", {
        "2026-10-01": 96_837, "2026-10-15": 100_355, "2026-10-16": 100_000,
        "2026-10-19": 98_172, "2026-10-30": 92_130, "2026-11-02": 89_026,
    }))
    merval.armar_periodos(conexion)
    semanas = {v["ts"]: v["cierre"] for v in obtener_velas(conexion, "MERVAL", "S")}
    meses = {v["ts"]: v for v in obtener_velas(conexion, "MERVAL", "M")}
    assert semanas[DIA("2026-10-12")] == 100_000
    assert semanas[DIA("2026-10-19")] == 98_172
    assert set(meses) == {DIA("2026-10-01"), DIA("2026-11-01")}
    octubre = meses[DIA("2026-10-01")]
    assert (octubre["apertura"], octubre["maximo"], octubre["cierre"]) == (96_837, 100_355, 92_130)


# --- el paso del sync ---


def test_corre_antes_de_reparar_y_de_los_retornos(conexion):
    etapas = [paso.etapa for paso in pasos_posteriores(conexion)]
    assert etapas.index("MERVAL") < etapas.index("Reparación de huecos") < etapas.index("Retornos")


def test_actualizar_dos_veces_no_cambia_nada(conexion, canasta_de_dos):
    precios_de_la_canasta(conexion)
    guardar_velas(conexion, diarias("MERVAL", {"2026-10-16": 2_848_945.25}) + horarias_del_19_11())
    guardar_velas(conexion, diarias("GGAL", {"2026-11-19": 90}) + diarias("YPFD", {"2026-11-19": 90}))
    primera = merval.actualizar(conexion, cierres={"2026-11-19": 80_775.0})
    assert primera["empalme"] == 1 and primera["diarias"] == 1 and primera["estimadas"] == 3
    segunda = merval.actualizar(conexion, cierres={"2026-11-19": 80_775.0})
    assert segunda == {"empalme": 0, "diarias": 0, "estimadas": 0, "periodos": 0}
