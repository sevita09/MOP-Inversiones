"""Las velas en cero no llegan a ningún lado; las interpoladas sí, marcadas (D4)."""
from app.repositorios.tasas_dolar import CCL, guardar_tasas
from app.repositorios.velas import guardar_velas
from app.servicios.dolar import velas_para_vista

UN_DIA = 86400


def vela(ts, cierre, ticker="GGAL", es_faltante=0):
    return {
        "ticker": ticker, "temporalidad": "D", "ts": ts,
        "apertura": cierre, "maximo": cierre, "minimo": cierre,
        "cierre": cierre, "volumen": 0.0 if es_faltante else 100.0, "es_faltante": es_faltante,
    }


def placeholder(ts, ticker="GGAL"):
    """Hueco que el reparador no pudo estimar: queda en cero."""
    return vela(ts, 0.0, ticker, es_faltante=1)


def test_la_vista_saca_las_velas_en_cero_y_deja_las_interpoladas(conexion):
    guardar_velas(conexion, [
        vela(1 * UN_DIA, 100.0), placeholder(2 * UN_DIA), vela(3 * UN_DIA, 102.0, es_faltante=1),
        vela(4 * UN_DIA, 104.0),
    ])
    velas = velas_para_vista(conexion, "GGAL", "D", "ARS")
    assert [(v["ts"] // UN_DIA, v["es_faltante"]) for v in velas] == [(1, 0), (3, 1), (4, 0)]


def test_tampoco_en_dolares_ni_en_la_serie_del_adr(conexion):
    guardar_tasas(conexion, [{"fecha": "1970-01-02", "tipo": CCL, "valor": 1000.0}])
    guardar_velas(conexion, [vela(1 * UN_DIA, 1000.0), placeholder(2 * UN_DIA), vela(3 * UN_DIA, 1100.0)])
    guardar_velas(conexion, [vela(1 * UN_DIA, 50.0, "GGAL.ADR"), placeholder(2 * UN_DIA, "GGAL.ADR")])
    assert all(v["cierre"] > 0 for v in velas_para_vista(conexion, "ALUA", "D", "USD"))
    assert [v["cierre"] for v in velas_para_vista(conexion, "GGAL", "D", "USD")] == [50.0]


def test_la_ema_no_se_va_al_piso_con_placeholders(cliente, conexion):
    """Antes, cada placeholder en cero tiraba la EMA hacia 0."""
    guardar_velas(conexion, [vela(i * UN_DIA, 100.0) for i in range(1, 6)])
    guardar_velas(conexion, [placeholder(i * UN_DIA) for i in range(6, 9)])
    guardar_velas(conexion, [vela(9 * UN_DIA, 100.0)])
    datos = cliente.get("/api/indicadores", params={"ticker": "GGAL", "incluir": "ema"}).json()
    ema = [valor for valor in datos["indicadores"]["ema"]["ema"] if valor is not None]
    assert len(ema) == 6  # las 6 velas reales
    assert min(ema) == 100.0


def test_el_endpoint_de_velas_no_las_manda(cliente, conexion):
    guardar_velas(conexion, [vela(1 * UN_DIA, 100.0), placeholder(2 * UN_DIA), vela(3 * UN_DIA, 101.0)])
    velas = cliente.get("/api/velas", params={"ticker": "GGAL"}).json()["velas"]
    assert [v["cierre"] for v in velas] == [100.0, 101.0]

