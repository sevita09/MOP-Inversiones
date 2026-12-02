"""Validaciones de la cartera: ventas de más, fechas futuras y la curva (C1, C2, C6, C7)."""
from datetime import date, datetime, timedelta, timezone

from app.repositorios import splits as repo_splits
from app.repositorios import transacciones as repo
from app.repositorios.velas import guardar_velas
from app.servicios.cartera.benchmarks import comparacion
from app.servicios.cartera.curva import serie_valor
from app.servicios.cartera.posiciones import tenencias, venta_descubierta


def peticion(tipo="compra", cantidad=100, fecha="2026-03-10", ticker="GGAL"):
    return {"ticker": ticker, "tipo": tipo, "fecha": fecha, "cantidad": cantidad, "precio": 1000}


def operar(conexion, tipo, cantidad, fecha, ticker="GGAL", precio=1000):
    return repo.crear(conexion, ticker, tipo, fecha, cantidad, precio, 0)


def velas(conexion, ticker, cierres, hora=3):
    """Diarias a la medianoche de su bolsa: BYMA a las 03:00 UTC, Nueva York a las 05:00."""
    guardar_velas(conexion, [
        {
            "ticker": ticker, "temporalidad": "D",
            "ts": int(datetime.strptime(fecha, "%Y-%m-%d").replace(hour=hora, tzinfo=timezone.utc).timestamp()),
            "apertura": cierre, "maximo": cierre, "minimo": cierre, "cierre": cierre,
            "volumen": 1000, "es_faltante": 0,
        }
        for fecha, cierre in cierres.items()
    ])


# --- C1: no se vende más de lo que había ---


def test_una_venta_de_mas_es_422(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    respuesta = cliente.post("/api/cartera/transacciones", json=peticion("venta", 500, "2026-03-20"))
    assert respuesta.status_code == 422
    assert respuesta.json()["detail"] == (
        "La venta del 20/03/2026 de 500 GGAL supera los 100 papeles que había a esa fecha"
    )
    assert len(repo.listar(conexion)) == 1  # no se guardó


def test_vender_todo_lo_que_hay_se_puede(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    assert cliente.post(
        "/api/cartera/transacciones", json=peticion("venta", 100, "2026-03-20")
    ).status_code == 201


def test_cuenta_la_tenencia_a_la_fecha_de_la_venta_no_la_de_hoy(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    respuesta = cliente.post("/api/cartera/transacciones", json=peticion("venta", 50, "2026-03-05"))
    assert respuesta.status_code == 422
    assert "supera los 0 papeles" in respuesta.json()["detail"]


def test_una_venta_vieja_no_puede_dejar_sin_papeles_a_una_posterior(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    operar(conexion, "venta", 100, "2026-03-20")
    respuesta = cliente.post("/api/cartera/transacciones", json=peticion("venta", 50, "2026-03-15"))
    assert respuesta.status_code == 422
    assert respuesta.json()["detail"].startswith("La venta del 20/03/2026 de 100 GGAL")


def test_editar_una_venta_de_mas_es_422(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    venta = operar(conexion, "venta", 60, "2026-03-20")
    respuesta = cliente.put(f"/api/cartera/transacciones/{venta['id']}", json={"cantidad": 150})
    assert respuesta.status_code == 422
    assert repo.obtener(conexion, venta["id"])["cantidad"] == 60


def test_achicar_la_compra_o_cambiarle_el_papel_tambien_se_controla(cliente, conexion):
    compra = operar(conexion, "compra", 100, "2026-03-10")
    operar(conexion, "venta", 80, "2026-03-20")
    ruta = f"/api/cartera/transacciones/{compra['id']}"
    assert cliente.put(ruta, json={"cantidad": 50}).status_code == 422
    assert cliente.put(ruta, json={"fecha": "2026-03-25"}).status_code == 422
    assert cliente.put(ruta, json={"ticker": "ALUA"}).status_code == 422
    assert cliente.put(ruta, json={"cantidad": 80}).status_code == 200


def test_borrar_la_compra_de_una_venta_es_409(cliente, conexion):
    compra = operar(conexion, "compra", 100, "2026-03-10")
    operar(conexion, "venta", 100, "2026-03-20")
    respuesta = cliente.delete(f"/api/cartera/transacciones/{compra['id']}")
    assert respuesta.status_code == 409
    assert respuesta.json()["detail"].startswith("Sin esa operación, la venta del 20/03/2026")
    assert len(repo.listar(conexion)) == 2


def test_borrar_una_venta_siempre_se_puede(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    venta = operar(conexion, "venta", 100, "2026-03-20")
    assert cliente.delete(f"/api/cartera/transacciones/{venta['id']}").status_code == 200


def test_compra_venta_en_el_dia_aunque_se_cargue_primero_la_venta(cliente, conexion):
    operar(conexion, "venta", 100, "2026-03-10", precio=1100)
    operar(conexion, "compra", 100, "2026-03-10")
    operaciones = repo.listar_cronologicas(conexion, "GGAL")
    assert venta_descubierta(operaciones, []) is None
    realizado = cliente.get("/api/cartera/realizado").json()["papeles"][0]
    assert (realizado["costo"], realizado["pnl"]) == (100_000, 10_000)


def test_los_splits_cuentan_para_la_tenencia(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    split = repo_splits.crear(conexion, "GGAL", "2026-03-15", 10.0)
    assert cliente.post(
        "/api/cartera/transacciones", json=peticion("venta", 1000, "2026-03-20")
    ).status_code == 201

    # Sin el split, esa venta queda sin papeles
    respuesta = cliente.delete(f"/api/cartera/splits/{split['id']}")
    assert respuesta.status_code == 409
    assert respuesta.json()["detail"].startswith("Sin ese split, la venta del 20/03/2026 de 1.000 GGAL")

    # Y un split inverso antes de la venta tampoco entra
    inverso = {"ticker": "GGAL", "fecha": "2026-03-18", "ratio": 0.5, "nota": ""}
    respuesta = cliente.post("/api/cartera/splits", json=inverso)
    assert respuesta.status_code == 422
    assert respuesta.json()["detail"].startswith("Con ese split, la venta del 20/03/2026")


def test_un_split_propuesto_que_deja_una_venta_sin_papeles_es_409(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10", ticker="UL")
    operar(conexion, "venta", 100, "2026-03-20", ticker="UL")
    repo_splits.registrar_detectado(conexion, "UL", "2026-03-15", 0.888)
    id_detectado = repo_splits.listar_detectados(conexion)[0]["id"]
    respuesta = cliente.post(f"/api/cartera/splits/propuestos/{id_detectado}/registrar")
    assert respuesta.status_code == 409
    assert "supera los 88,8 papeles" in respuesta.json()["detail"]
    assert repo_splits.listar(conexion) == []


def test_las_cantidades_con_decimales_cierran(cliente, conexion):
    operar(conexion, "compra", 100, "2026-03-10")
    repo_splits.crear(conexion, "GGAL", "2026-03-15", 0.888)
    assert cliente.post(
        "/api/cartera/transacciones", json=peticion("venta", 88.8, "2026-03-20")
    ).status_code == 201


def test_un_papel_ya_descuadrado_se_puede_arreglar(cliente, conexion):
    """Cargado antes de este control: no se traba, hay que poder corregirlo."""
    venta = operar(conexion, "venta", 500, "2026-03-20")
    assert cliente.put(f"/api/cartera/transacciones/{venta['id']}", json={"nota": "revisar"}).status_code == 200
    assert cliente.post("/api/cartera/transacciones", json=peticion("compra", 500, "2026-03-10")).status_code == 201
    assert venta_descubierta(repo.listar_cronologicas(conexion, "GGAL"), []) is None


# --- C2: no se cargan fechas futuras ---


def test_una_fecha_futura_es_422(cliente):
    manana = (date.today() + timedelta(days=1)).isoformat()
    for fecha in ("2030-01-01", manana):
        respuesta = cliente.post("/api/cartera/transacciones", json=peticion(fecha=fecha))
        assert respuesta.status_code == 422
        assert respuesta.json()["detail"] == f"La fecha {fecha} todavía no llegó"
    assert cliente.post(
        "/api/cartera/transacciones", json=peticion(fecha=date.today().isoformat())
    ).status_code == 201


def test_tampoco_al_editar_ni_en_los_splits(cliente, conexion):
    compra = operar(conexion, "compra", 100, "2026-03-10")
    assert cliente.put(
        f"/api/cartera/transacciones/{compra['id']}", json={"fecha": "2030-01-01"}
    ).status_code == 422
    split = {"ticker": "GGAL", "fecha": "2030-01-01", "ratio": 2, "nota": ""}
    assert cliente.post("/api/cartera/splits", json=split).status_code == 422


# --- C6: una fecha por rueda ---


def test_un_papel_local_y_uno_del_exterior_no_repiten_fechas(conexion):
    ruedas = {"2026-03-10": 1000, "2026-03-11": 1100, "2026-03-12": 1200}
    velas(conexion, "GGAL", ruedas, hora=3)
    velas(conexion, "AAPL", {fecha: cierre / 10 for fecha, cierre in ruedas.items()}, hora=4)
    operar(conexion, "compra", 10, "2026-03-10")
    operar(conexion, "compra", 10, "2026-03-10", ticker="AAPL", precio=100)

    serie = serie_valor(conexion)
    assert [punto["fecha"] for punto in serie] == list(ruedas)
    assert [punto["valor"] for punto in serie] == [11_000, 12_100, 13_200]


# --- C7: el mismo valor actual en Rendimiento y en Tenencias ---


def test_una_compra_despues_de_la_ultima_rueda_entra_en_la_curva(conexion):
    velas(conexion, "GGAL", {"2026-03-12": 1000, "2026-03-13": 1480})  # jueves y viernes
    operar(conexion, "compra", 40, "2026-03-12")
    operar(conexion, "compra", 60, "2026-03-14")  # sábado: todavía no hay rueda después

    totales = comparacion(conexion)["totales"]
    assert totales["hasta"] == "2026-03-14"
    assert totales["valor_actual"] == tenencias(conexion)["totales"]["valor_actual"] == 148_000
    assert totales["aportado_neto"] == 100_000


def test_con_la_rueda_siguiente_el_punto_del_sabado_desaparece(conexion):
    velas(conexion, "GGAL", {"2026-03-13": 1000, "2026-03-16": 1100})
    operar(conexion, "compra", 100, "2026-03-14")
    assert [punto["fecha"] for punto in serie_valor(conexion)] == ["2026-03-16"]
