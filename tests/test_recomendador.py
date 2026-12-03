"""Pruebas del recomendador con datos ficticios (tests/datos/), para no depender de los datos cifrados.

Correr desde la raíz del repo:
    uv run pytest
"""

import sys
from pathlib import Path

import pandas as pd
import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import fichas_pdf as F  # noqa: E402
import recomendador as R  # noqa: E402
import recomendar as CLI  # noqa: E402

DATOS = Path(__file__).parent / "datos"
JSON = DATOS / "ficha_ejemplo.json"


@pytest.fixture
def interlub():
    return pd.read_csv(DATOS / "interlub_ejemplo.csv")


@pytest.fixture
def fichas():
    return CLI.cargar_fichas(JSON)


def ficha(fichas, nombre):
    return fichas.loc[fichas["nombre_producto"] == nombre].iloc[0]


# --- normalización de la ficha -------------------------------------------------------------------------------


def test_parse_valor():
    assert F.parse_valor("> 260") == (260.0, ">")
    assert F.parse_valor("265-295") == (280.0, "rango")
    assert F.parse_valor("0,45") == (0.45, "=")
    x, tipo = F.parse_valor("3923", "N")  # newtons -> kgf
    assert tipo == "=" and x == pytest.approx(400, abs=0.1)


def test_normalizar(fichas):
    f = ficha(fichas, "FICTIGRASA EP 2")
    assert f["familia"] == "grasa"
    assert f["espesante"] == "complejo de litio"  # "Lithium complex" -> vocabulario Interlub
    assert f["aceite_base"] == "mineral"
    assert f["grado_nlgi_por_penetracion"] == 2  # 265-295 -> NLGI 2
    assert f["viscosidad_del_aceite_base_a_40c_cst"] == 220  # en grasa, viscosidad 40 °C = del aceite base
    assert bool(ficha(fichas, "FICTIFOOD 2")["tiene_registro_nsf"])


def test_reemplazado_no_vigente(fichas):
    # "reemplaza_a: Fictigrasa Vieja" marca como no vigente a FICTIGRASA VIEJA 2
    assert not ficha(fichas, "FICTIGRASA VIEJA 2")["vigente"]
    assert ficha(fichas, "FICTIGRASA EP 2")["vigente"]


# --- filtros ---------------------------------------------------------------------------------------------------


def test_filtra_familia(fichas, interlub):
    recs, _ = R.recomendar(ficha(fichas, "FICTIGRASA EP 2"), interlub, k=10)
    assert "A-ENGR-220" not in set(recs["codigoproducto"])  # aceite, la ficha es grasa


def test_deduce_la_familia_si_la_ficha_no_la_trae(interlub):
    sin_familia = [
        {"nombre_producto": "GRASA X", "propiedades": {"grado_nlgi": {"valor": "2"}}},
        {"nombre_producto": "LUBE 220", "propiedades": {"viscosidad_40c": {"valor": "220", "unidad": "cSt"}}},
        {"nombre_producto": "FLUIDO Y", "propiedades": {}},
        {"nombre_producto": "Z", "propiedades": {}},
        {"nombre_producto": "W", "familia": "grasa", "propiedades": {}},
    ]
    f = F.normalizar(sin_familia).set_index("nombre_producto")
    assert f.at["GRASA X", "familia"] == "grasa" and "grado NLGI" in f.at["GRASA X", "familia_deducida"]
    assert f.at["LUBE 220", "familia"] == "aceite" and f.at["LUBE 220", "viscosidad_a_40c_cst"] == 220
    assert f.at["FLUIDO Y", "familia"] == "aceite"
    assert pd.isna(f.at["Z", "familia"])
    assert f.at["W", "familia"] == "grasa" and pd.isna(f.at["W", "familia_deducida"])

    recs, avisos = R.recomendar(f.loc["GRASA X"], interlub, k=10)
    assert "A-ENGR-220" not in set(recs["codigoproducto"])  # aceite: no se le recomienda a una grasa
    assert any("se tomó como grasa" in a for a in avisos)
    _, avisos = R.recomendar(f.loc["Z"], interlub, k=10)
    assert any("todo el catálogo" in a for a in avisos)


def test_filtra_temperatura(fichas, interlub):
    # la ficha pide hasta 150 °C; G-FRIA-2 llega a 100 (le faltan 50 > tolerancia de 10)
    recs, _ = R.recomendar(ficha(fichas, "FICTIGRASA EP 2"), interlub, k=10)
    assert "G-FRIA-2" not in set(recs["codigoproducto"])


def test_grado_alimenticio_solo_nsf(fichas, interlub):
    recs, avisos = R.recomendar(ficha(fichas, "FICTIFOOD 2"), interlub, k=10)
    assert set(recs["codigoproducto"]) == {"G-ALIM-2"}
    assert any("grado alimenticio" in a for a in avisos)


# --- orden ---------------------------------------------------------------------------------------------------------


def test_el_mas_parecido_gana(fichas, interlub):
    # misma familia, espesante, aceite, NLGI y viscosidad: G-LITIO-2 debe quedar primero
    recs, _ = R.recomendar(ficha(fichas, "FICTIGRASA EP 2"), interlub, k=5)
    assert recs.iloc[0]["codigoproducto"] == "G-LITIO-2"
    assert recs["puntaje"].is_monotonic_decreasing
    assert recs["puntaje"].between(0, 1).all()


def test_critica_penaliza(fichas, interlub):
    # G-LITIO-1 es NLGI 1 y otra viscosidad: el factor crítico debe bajar
    recs, _ = R.recomendar(ficha(fichas, "FICTIGRASA EP 2"), interlub, k=10)
    fac = recs.set_index("codigoproducto")["factor_critico"]
    assert fac["G-LITIO-2"] > fac["G-LITIO-1"]


def test_sin_datos_no_truena(interlub):
    vacia = pd.Series({"nombre_producto": "VACIA", "familia": "grasa"})
    recs, avisos = R.recomendar(vacia, interlub, k=3)
    assert len(recs) == 3
    assert any("no tiene temperatura" in a for a in avisos)


def test_ninguno_pasa_filtros(interlub):
    extrema = pd.Series({"nombre_producto": "X", "familia": "grasa", "temperatura_de_servicio_c_max": 900.0})
    recs, _ = R.recomendar(extrema, interlub)
    assert recs.empty


def test_comparar(fichas, interlub):
    f = ficha(fichas, "FICTIGRASA EP 2")
    recs, _ = R.recomendar(f, interlub, k=2)
    tabla = R.comparar(f, interlub, recs)
    assert list(tabla.columns) == ["FICTIGRASA EP 2", *recs["codigoproducto"]]
    assert "nlgi" in tabla.index


# --- comando de terminal -----------------------------------------------------------------------------------


def test_cli_un_producto(capsys):
    assert CLI.main([str(JSON), "-p", "fictigrasa ep 2", "--interlub", str(DATOS / "interlub_ejemplo.csv")]) == 0
    salida = capsys.readouterr().out
    assert "G-LITIO-2" in salida and "Por qué" in salida


def test_cli_lista_si_hay_varios(capsys):
    assert CLI.main([str(JSON), "--interlub", str(DATOS / "interlub_ejemplo.csv")]) == 1
    assert "(reemplazado)" in capsys.readouterr().out


def test_cli_producto_inexistente():
    with pytest.raises(SystemExit):
        CLI.main([str(JSON), "-p", "NO EXISTE", "--interlub", str(DATOS / "interlub_ejemplo.csv")])


# --- criterios de temperatura y advertencias -----------------------------------------------------------------


def _prod(cod, **k):
    base = dict(codigoproducto=cod, familia="grasa", espesante="complejo de litio", aceite_base="mineral",
                grado_nlgi_consistencia=2, grado_nlgi_por_penetracion=2, temperatura_de_servicio_c_min=-20,
                temperatura_de_servicio_c_max=150, viscosidad_del_aceite_base_a_40c_cst=220, tiene_registro_nsf=False)
    base.update(k)
    return base


def _ficha():
    return pd.Series(_prod("FICHA", nombre_producto="FICHA"))


def test_la_temperatura_minima_puntua_pero_no_filtra():
    cat = pd.DataFrame([_prod("IGUAL"), _prod("MAS-FRIA", temperatura_de_servicio_c_min=-40),
                        _prod("FRIO-10", temperatura_de_servicio_c_min=-10), _prod("FRIO-40", temperatura_de_servicio_c_min=20)])
    recs, _ = R.recomendar(_ficha(), cat, k=4)
    p = recs.set_index("codigoproducto")
    assert set(p.index) == {"IGUAL", "MAS-FRIA", "FRIO-10", "FRIO-40"}  # no descarta a nadie
    assert p.at["IGUAL", "tecnico"] == p.at["MAS-FRIA", "tecnico"]  # bajar más que la ficha no resta
    assert p.at["IGUAL", "tecnico"] > p.at["FRIO-10", "tecnico"] > p.at["FRIO-40", "tecnico"]
    assert "temperatura mín. -20 vs -10 ~" in p.at["FRIO-10", "por_que"]

    fila = _props(_ficha(), _prod("FRIO-10", temperatura_de_servicio_c_min=-10))["temperatura_de_servicio_c_min"]
    assert fila["estado"] == "cerca" and fila["sim"] == 0.5 and fila["banda"] == [None, -16.0]
    prod = R._con_nlgi(pd.DataFrame([_prod("FRIO-40", temperatura_de_servicio_c_min=20)])).iloc[0]
    assert R.faltantes(_ficha(), prod) == ["temperatura_de_servicio_c_min"]
    assert any("bajar de 20 a -20 °C o menos" in c for c in R._cambios(_ficha(), prod))


def test_filtro_temperatura_maxima():
    cat = pd.DataFrame([
        _prod("ARRIBA-5", temperatura_de_servicio_c_max=145),  # se toleran 5 °C
        _prod("ARRIBA-10", temperatura_de_servicio_c_max=140),
    ])
    recs, _ = R.recomendar(_ficha(), cat, k=5)
    assert set(recs["codigoproducto"]) == {"ARRIBA-5"}


def test_advierte_cambio_de_espesante():
    cat = pd.DataFrame([_prod("IGUAL"), _prod("POLIUREA", espesante="poliurea")])
    recs, _ = R.recomendar(_ficha(), cat, k=2)
    adv = recs.set_index("codigoproducto")["advertencias"]
    assert adv["IGUAL"] == ""
    assert "espesante" in adv["POLIUREA"] and "compatibilidad" in adv["POLIUREA"]


# --- producto nuevo ------------------------------------------------------------------------------------------


def test_no_propone_nuevo_si_hay_sustituto_directo(fichas, interlub):
    recs, _ = R.recomendar(ficha(fichas, "FICTIGRASA EP 2"), interlub)
    assert not R.necesita_nuevo(recs)


def test_propone_nuevo_si_nadie_cumple_temperatura(interlub):
    f = pd.Series(_prod("CALIENTE", nombre_producto="CALIENTE", temperatura_de_servicio_c_max=230.0,
                        temperatura_de_servicio_c_min=-30.0, punto_de_gota_c=300.0))
    recs, _ = R.recomendar(f, interlub)
    assert recs.empty and R.necesita_nuevo(recs)
    p = R.propuesta_nuevo(f, interlub, recs)
    assert p["base"] == "G-LITIO-2"  # lo más parecido en lo demás
    assert any("Temperatura máxima: subir de 160 a 230" in c for c in p["cambios"])
    assert any("Temperatura mínima de uso: bajar de -20 a -30 °C o menos" in c for c in p["cambios"])
    assert {"propiedad": "Temperatura mínima de uso (°C)", "valor": "≤ -30"} in p["requisitos"]
    assert any("Punto de gota: subir de 280 a 300" in c for c in p["cambios"])
    assert any("Ningún producto del catálogo llega a 230" in t for t in p["pistas"])
    assert {"propiedad": "Temperatura máxima de uso", "valor": "≥ 230 °C"} in p["requisitos"]


def test_propone_nuevo_si_el_mejor_no_es_directo(interlub):
    f = pd.Series({"nombre_producto": "ESPESA", "familia": "grasa", "grado_nlgi_por_penetracion": 1.0,
                   "temperatura_de_servicio_c_max": 160.0, "viscosidad_del_aceite_base_a_40c_cst": 460.0,
                   "tiene_registro_nsf": True})
    recs, _ = R.recomendar(f, interlub)
    assert not recs.empty and R.necesita_nuevo(recs)
    p = R.propuesta_nuevo(f, interlub, recs)
    assert p["base"] == "G-ALIM-2" and p["base_puntaje"] == recs.iloc[0]["puntaje"]
    assert any("NLGI 2 a NLGI 1" in c for c in p["cambios"])
    assert any("de 220 a 460 cSt" in c for c in p["cambios"])
    assert not any("NSF" in c for c in p["cambios"])  # la base ya tiene NSF


def test_nuevo_sin_productos_nsf_lo_dice():
    cat = pd.DataFrame([_prod("SIN-NSF")])
    f = pd.Series(_prod("ALIM", nombre_producto="ALIM", tiene_registro_nsf=True))
    recs, _ = R.recomendar(f, cat)
    p = R.propuesta_nuevo(f, cat, recs)
    assert p["base"] == "SIN-NSF"
    assert any("registro NSF H1" in c for c in p["cambios"])
    assert any("sería el primero" in t for t in p["pistas"])


def test_cli_muestra_producto_nuevo(tmp_path, capsys):
    import json
    reg = [{"nombre_producto": "CALIENTE 2", "familia": "grasa", "propiedades": {
        "grado_nlgi": {"valor": "2"}, "temperatura_servicio_max": {"valor": "230", "unidad": "°C"}}}]
    ruta = tmp_path / "f.json"
    ruta.write_text(json.dumps(reg), encoding="utf-8")
    CLI.main([str(ruta), "--interlub", str(DATOS / "interlub_ejemplo.csv")])
    out = capsys.readouterr().out
    assert "PRODUCTO NUEVO" in out and "Temperatura máxima: subir" in out


# --- propiedad por propiedad (página web) --------------------------------------------------------------------


def _props(ficha_, prod):
    return {p["id"]: p for p in R.propiedades(ficha_, R._con_nlgi(pd.DataFrame([prod])).iloc[0])}


def test_propiedades_igual_cumple_todo():
    p = _props(_ficha(), _prod("IGUAL"))
    assert {"familia", "nlgi", "espesante", "aceite_base", "viscosidad_del_aceite_base_a_40c_cst",
            "temperatura_de_servicio_c_max"} <= set(p)
    assert p["temperatura_de_servicio_c_min"]["ficha"] == "−20 °C"
    assert all(x["estado"] == "ok" for x in p.values())
    assert p["temperatura_de_servicio_c_max"]["ficha"] == "150 °C"


def test_propiedades_estados_y_banda():
    prod = _prod("OTRO", espesante="poliurea", temperatura_de_servicio_c_max=140, punto_de_gota_c=None,
                 viscosidad_del_aceite_base_a_40c_cst=460)
    f = _ficha()
    f["punto_de_gota_c"] = 280.0
    p = _props(f, prod)
    assert p["espesante"]["estado"] == "cambio"
    assert p["temperatura_de_servicio_c_max"]["estado"] != "ok"  # le faltan 10 °C arriba
    assert p["temperatura_de_servicio_c_max"]["diferencia"] == "−10 °C"
    assert p["punto_de_gota_c"]["estado"] == "sin"
    v = p["viscosidad_del_aceite_base_a_40c_cst"]
    assert v["estado"] == "no" and v["banda"][0] < 220 < v["banda"][1] < 460


def test_propiedades_coinciden_con_las_marcas_del_recomendador(interlub, fichas):
    """La banda y el estado de cada fila dicen lo mismo que la ✓/~/✗ de recomendar()."""
    f = ficha(fichas, "FICTIGRASA EP 2")
    recs, _ = R.recomendar(f, interlub, k=5)
    cat = R._con_nlgi(interlub)
    marca = {"ok": "✓", "cerca": "~", "no": "✗", "cambio": "✗"}
    # etiqueta corta de recomendar() -> nombre de la fila en propiedades()
    nombre = {R.ETIQUETAS[c]: R.NOMBRES[c][0] if c in R.NOMBRES else c.replace("_", " ").capitalize()
              for c in R.ETIQUETAS}
    revisadas = 0
    for i, fila in recs.iterrows():
        nuestras = {p["propiedad"]: p for p in R.propiedades(f, cat.loc[i])}
        for d in fila["detalle"]:
            p = nuestras["Temp. máxima" if d["propiedad"] == "temperatura máxima" else nombre[d["propiedad"]]]
            assert marca[p["estado"]] == d["marca"], (fila["codigoproducto"], d, p)
            revisadas += 1
    assert revisadas > 5


def test_puntaje_mezcla_tecnico_y_coseno(interlub):
    ficha = interlub.iloc[0].copy()
    recs, _ = R.recomendar(ficha, interlub, k=len(interlub))
    esperado = (1 - R.ALFA_COSENO) * recs["tecnico"] + R.ALFA_COSENO * recs["coseno"].clip(lower=0)
    assert (recs["puntaje"] - esperado).abs().max() < 2e-3  # columnas redondeadas a 3 decimales
    assert recs["coseno"].between(-1, 1).all()
    solo_tecnico, _ = R.recomendar(ficha, interlub, k=len(interlub), alfa=0)
    assert (solo_tecnico["puntaje"] == solo_tecnico["tecnico"]).all()


def test_que_le_falta_al_sustituto():
    ficha = pd.Series({**_prod("FICHA", nombre_producto="FICHA"), "carga_timken_ok_lb": 50.0,
                       "punto_de_gota_c": 260.0, "punto_de_soldadura_cuatro_bolas_kgf": 400.0})
    cat = pd.DataFrame([_prod("P", carga_timken_ok_lb=45.0, punto_de_gota_c=258.0,
                              punto_de_soldadura_cuatro_bolas_kgf=500.0)])
    q = R.que_le_falta(ficha, cat, "P")
    # Timken 10 % abajo sí falta; 2 °C de punto de gota quedan dentro de la tolerancia; soldadura de más no falta
    assert q["faltan"] == ["carga_timken_ok_lb"]
    assert q["cambios"] == ["Carga Timken OK: subir de 45 a 50 lb o más."]
