"""El ratio de cada ADR se corrige solo con los splits (M2)."""
from app.repositorios.tasas_dolar import CCL, guardar_tasas, obtener_tasas
from app.repositorios.velas import guardar_velas
from app.servicios.adr import ajustar_por_split, info_adr, ratio_adr
from app.servicios.dolar import precio_para_vista, sincronizar_ccl

UN_DIA = 86400


def vela(ticker, ts, cierre):
    return {
        "ticker": ticker, "temporalidad": "D", "ts": ts,
        "apertura": cierre, "maximo": cierre, "minimo": cierre,
        "cierre": cierre, "volumen": 1000.0,
    }


def test_sin_splits_rige_el_ratio_de_config(conexion):
    assert ratio_adr(conexion, "PAMP") == 25
    assert info_adr(conexion, "SUPV") == {"simbolo": "SUPV", "ratio": 5}
    assert ratio_adr(conexion, "ALUA") is None
    assert info_adr(conexion, "ALUA") is None


def test_ypf_vale_diez_acciones_desde_su_split_local():
    """Con el split 10:1 de YPFD del 3/8/2026 un ADR pasó de 1 a 10 acciones."""
    from app.config import ADR

    assert ADR["YPFD"] == ("YPF", 10)


def test_un_split_de_la_accion_local_multiplica_el_ratio(conexion):
    assert ajustar_por_split(conexion, "SUPV", 2) == 10
    assert ratio_adr(conexion, "SUPV") == 10


def test_un_split_del_adr_divide_el_ratio(conexion):
    assert ajustar_por_split(conexion, "PAMP.ADR", 5) == 5
    assert info_adr(conexion, "PAMP") == {"simbolo": "PAM", "ratio": 5}


def test_los_splits_se_acumulan(conexion):
    ajustar_por_split(conexion, "SUPV", 2)  # 5 → 10
    ajustar_por_split(conexion, "SUPV.ADR", 4)  # 10 → 2,5
    assert ratio_adr(conexion, "SUPV") == 2.5


def test_un_papel_sin_adr_no_toca_nada(conexion):
    assert ajustar_por_split(conexion, "ALUA", 10) is None
    assert ajustar_por_split(conexion, "AAPL", 4) is None


def test_el_ccl_usa_el_ratio_al_dia(conexion):
    guardar_velas(conexion, [vela("GGAL", UN_DIA, 800.0), vela("GGALD", UN_DIA, 55.0)])
    ajustar_por_split(conexion, "GGAL", 10)  # 10 → 100 acciones por ADR
    sincronizar_ccl(conexion)
    assert obtener_tasas(conexion, CCL)[0]["valor"] == round(800.0 * 100 / 55.0, 4)


def test_las_marcas_en_usd_usan_el_ratio_al_dia(conexion):
    guardar_tasas(conexion, [{"fecha": "2026-06-10", "tipo": CCL, "valor": 1000.0}])
    assert precio_para_vista(conexion, "SUPV", 2000.0, "2026-06-10", "USD") == 10.0  # 2000 × 5 / 1000
    ajustar_por_split(conexion, "SUPV", 2)
    assert precio_para_vista(conexion, "SUPV", 2000.0, "2026-06-10", "USD") == 20.0


def test_el_endpoint_del_adr_devuelve_el_ratio_al_dia(cliente, conexion):
    ajustar_por_split(conexion, "BMA", 2)
    assert cliente.get("/api/adr", params={"ticker": "bma"}).json() == {
        "adr": {"simbolo": "BMA", "ratio": 20}
    }
