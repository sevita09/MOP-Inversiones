"""A la cartera se le propone el split que informó Yahoo; lo registrás vos (C4)."""
from app.repositorios import splits as repo_splits
from app.repositorios import transacciones


def detectar(conexion, ticker="YPFD", fecha="2026-08-03", ratio=10.0):
    repo_splits.registrar_detectado(conexion, ticker, fecha, ratio)
    return repo_splits.listar_detectados(conexion)[0]["id"]


def test_se_propone_si_hay_operaciones_de_antes(cliente, conexion):
    transacciones.crear(conexion, "YPFD", "compra", "2026-06-10", 10, 40000)
    id_detectado = detectar(conexion)
    assert cliente.get("/api/cartera/splits/propuestos").json() == [
        {"id": id_detectado, "ticker": "YPFD", "fecha": "2026-08-03", "ratio": 10.0}
    ]


def test_sin_operaciones_de_antes_no_se_propone(cliente, conexion):
    transacciones.crear(conexion, "YPFD", "compra", "2026-09-01", 10, 4000)  # ya en la escala nueva
    detectar(conexion)
    detectar(conexion, ticker="MIRG")  # ni una operación
    assert cliente.get("/api/cartera/splits/propuestos").json() == []


def test_registrarlo_lo_carga_en_la_cartera(cliente, conexion):
    transacciones.crear(conexion, "YPFD", "compra", "2026-06-10", 10, 40000)
    id_detectado = detectar(conexion)

    respuesta = cliente.post(f"/api/cartera/splits/propuestos/{id_detectado}/registrar")

    assert respuesta.status_code == 201
    split = respuesta.json()
    assert (split["ticker"], split["fecha"], split["ratio"], split["nota"]) == (
        "YPFD", "2026-08-03", 10.0, "Informado por Yahoo"
    )
    assert cliente.get("/api/cartera/splits/propuestos").json() == []
    # Las tenencias ya ven 100 papeles (10 × 10)
    tenencia = cliente.get("/api/cartera/tenencias").json()["posiciones"][0]
    assert tenencia["cantidad"] == 100


def test_descartarlo_no_lo_vuelve_a_proponer(cliente, conexion):
    transacciones.crear(conexion, "YPFD", "compra", "2026-06-10", 10, 40000)
    id_detectado = detectar(conexion)
    assert cliente.post(f"/api/cartera/splits/propuestos/{id_detectado}/descartar").json() == {"ok": True}
    assert cliente.get("/api/cartera/splits/propuestos").json() == []
    assert repo_splits.listar(conexion) == []


def test_si_ya_estaba_cargado_a_mano_no_se_propone(cliente, conexion):
    transacciones.crear(conexion, "YPFD", "compra", "2026-06-10", 10, 40000)
    repo_splits.crear(conexion, "YPFD", "2026-08-03", 10.0)
    detectar(conexion)
    assert cliente.get("/api/cartera/splits/propuestos").json() == []


def test_un_propuesto_ya_resuelto_da_404(cliente, conexion):
    transacciones.crear(conexion, "YPFD", "compra", "2026-06-10", 10, 40000)
    id_detectado = detectar(conexion)
    cliente.post(f"/api/cartera/splits/propuestos/{id_detectado}/descartar")
    assert cliente.post(f"/api/cartera/splits/propuestos/{id_detectado}/registrar").status_code == 404
    assert cliente.post("/api/cartera/splits/propuestos/999/descartar").status_code == 404
