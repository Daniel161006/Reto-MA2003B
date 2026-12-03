"""Pruebas de scripts/regresion.py con un catálogo sintético cuyos efectos se conocen de antemano."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import regresion as RG

EFECTOS = {"complejo de litio": 0.0, "complejo sulfonato de calcio": 35.0, "poliurea": -20.0,
           "mineral": 0.0, "pao": 5.0, "ester": -15.0}
B_NLGI, B_LOGV = 20.0, -4.0


@pytest.fixture(scope="module")
def catalogo():
    rng = np.random.default_rng(7)
    n = 160
    esp = rng.choice(["complejo de litio", "complejo sulfonato de calcio", "poliurea"], n)
    ace = rng.choice(["mineral", "pao", "ester"], n)
    nlgi = rng.choice([0.0, 1.0, 2.0, 3.0], n)
    visc = np.exp(rng.uniform(np.log(50), np.log(1000), n))
    gota = (200 + np.vectorize(EFECTOS.get)(esp) + np.vectorize(EFECTOS.get)(ace) + B_NLGI * nlgi
            + B_LOGV * np.log(visc) + rng.normal(0, 4, n))
    return pd.DataFrame({"codigoproducto": [f"G-{i}" for i in range(n)], "familia": "grasa", "espesante": esp,
                         "aceite_base": ace, "grado_nlgi_por_penetracion": nlgi,
                         "viscosidad_del_aceite_base_a_40c_cst": visc, "punto_de_gota_c": gota.round()})


@pytest.fixture(scope="module")
def modelo(catalogo):
    return RG.ajustar(catalogo)


def base(catalogo, **cambios):
    fila = catalogo.iloc[0].copy()
    fila.update(pd.Series({"espesante": "complejo de litio", "aceite_base": "mineral",
                           "grado_nlgi_por_penetracion": 2.0, "viscosidad_del_aceite_base_a_40c_cst": 220.0,
                           "punto_de_gota_c": 230.0, **cambios}))
    return fila


def test_recupera_los_efectos(modelo):
    p = modelo.params
    assert p["espesante: complejo sulfonato de calcio"] == pytest.approx(35, abs=3)
    assert p["espesante: poliurea"] == pytest.approx(-20, abs=3)
    assert p["aceite_base: ester"] == pytest.approx(-15, abs=3)
    assert p["nlgi"] == pytest.approx(B_NLGI, abs=2)
    assert modelo.rsquared > 0.9


def test_niveles_con_la_referencia_primero(modelo):
    nv = RG.niveles(modelo)
    assert nv["espesante"][0] == "complejo de litio" and set(nv["espesante"]) == {
        "complejo de litio", "complejo sulfonato de calcio", "poliurea"}
    assert nv["aceite_base"][0] == "mineral"


def test_valida_mejor_que_el_promedio(catalogo):
    v = RG.validar(catalogo, k=4)
    assert len(v) == 4
    assert (v["rmse_modelo"] < v["rmse_promedio"]).all()


def test_dice_que_cambio_alcanza_el_objetivo(catalogo, modelo):
    t = RG.modificaciones(modelo, base(catalogo), objetivo=255)
    fila = t.set_index("cambio")
    sulf = fila.loc["Espesante complejo de litio → complejo sulfonato de calcio"]
    assert sulf["efecto"] == pytest.approx(35, abs=3)
    assert sulf["esperado"] == pytest.approx(230 + sulf["efecto"])
    assert sulf["cumple"] and sulf["cumple_seguro"]
    assert not fila.loc["Espesante complejo de litio → poliurea", "cumple"]
    assert t.iloc[0]["cambio"] == "Sin cambios" and t.iloc[0]["efecto"] == 0


def test_primero_ajusta_lo_que_pide_la_ficha(catalogo, modelo):
    ficha = pd.Series({"grado_nlgi_por_penetracion": 3.0, "viscosidad_del_aceite_base_a_40c_cst": 220.0,
                       "punto_de_gota_c": 240.0})
    t = RG.modificaciones(modelo, base(catalogo), ficha=ficha)
    assert t.attrs["objetivo"] == 240
    assert t.iloc[0]["cambio"] == "Ajustar a la ficha (NLGI 2 → 3)"
    assert t.iloc[0]["efecto"] == pytest.approx(modelo.params["nlgi"])
    assert t.iloc[1]["cambio"].endswith("+ ajustar a la ficha")


def test_objetivo_sobre_el_tope_no_se_puede_confirmar(catalogo, modelo):
    t = RG.modificaciones(modelo, base(catalogo, punto_de_gota_c=304.0), objetivo=318)
    assert t.attrs["objetivo_sobre_tope"] and t.attrs["base_en_tope"]
    assert t["cumple"].isna().all()
    assert (t["esperado"] <= RG.TOPE).all()


def test_sin_tabla_para_aceites_o_espesantes_desconocidos(catalogo, modelo):
    assert RG.modificaciones(modelo, base(catalogo, familia="aceite")).empty
    assert RG.modificaciones(modelo, base(catalogo, espesante="bentonita")).empty


def test_tobit_con_tope(catalogo):
    con_tope = catalogo.assign(punto_de_gota_c=catalogo["punto_de_gota_c"].clip(upper=RG.TOPE))
    t = RG.comparar_tobit(con_tope)
    assert {"ols", "tobit"} <= set(t.columns)
    assert t.loc["espesante: complejo sulfonato de calcio", "tobit"] == pytest.approx(35, abs=6)


def test_recomienda_lo_que_llega_sin_cambiar_lo_de_la_ficha(catalogo, modelo):
    ficha = pd.Series({"espesante": "complejo de litio", "aceite_base": "mineral", "punto_de_gota_c": 255.0})
    tabla, rec = RG.ordenar(RG.modificaciones(modelo, base(catalogo), ficha=ficha))
    assert tabla.iloc[0]["cambio"] == "Sin cambios"  # la base queda siempre primero
    assert rec["cambio"] == "Espesante complejo de litio → complejo sulfonato de calcio"
    assert rec["se_aleja_de_la_ficha"]  # es el único que llega, aunque cambie el espesante de la ficha

    # si un cambio de aceite base también llega con margen, se prefiere porque no toca el espesante de la ficha
    ficha_pao = pd.Series({**ficha.to_dict(), "aceite_base": "pao", "punto_de_gota_c": 222.5})
    tabla, rec = RG.ordenar(RG.modificaciones(modelo, base(catalogo, punto_de_gota_c=222.0), ficha=ficha_pao))
    assert rec["cambio"] == "Aceite base mineral → pao" and not rec["se_aleja_de_la_ficha"]


def test_sin_recomendacion_si_la_base_ya_llega_o_nada_llega(catalogo, modelo):
    _, rec = RG.ordenar(RG.modificaciones(modelo, base(catalogo), objetivo=220))
    assert rec is None  # la base (230 °C) ya llega
    _, rec = RG.ordenar(RG.modificaciones(modelo, base(catalogo), objetivo=300))
    assert rec is None  # ningún cambio solo alcanza


@pytest.fixture(scope="module")
def con_tope(catalogo):
    """El mismo catálogo 60 °C más arriba, con el tope de medición: así una buena parte queda en 304."""
    return catalogo.assign(punto_de_gota_c=(catalogo["punto_de_gota_c"] + 60).clip(upper=RG.TOPE))


def test_tobit_corrige_el_sesgo_del_tope(con_tope):
    """Con muchas grasas en el tope, OLS achica los efectos y el Tobit los recupera."""
    assert (con_tope["punto_de_gota_c"] >= RG.TOPE).mean() > 0.1
    ols, tob = RG.ajustar(con_tope), RG.ajustar_tobit(con_tope)
    for nombre, real in [("espesante: complejo sulfonato de calcio", 35), ("nlgi", B_NLGI)]:
        assert abs(tob.params[nombre] - real) < abs(ols.params[nombre] - real)
        assert tob.params[nombre] == pytest.approx(real, abs=4)
    assert tob.sigma == pytest.approx(4, abs=1.5)
    assert tob.censurados == (con_tope["punto_de_gota_c"] >= RG.TOPE).sum()


def test_intervalo_de_prediccion_y_probabilidad(con_tope):
    m = RG.ajustar_tobit(con_tope)
    t = RG.modificaciones(m, base(con_tope), objetivo=255)
    fila = t.set_index("cambio")
    sin = fila.loc["Sin cambios"]
    assert sin["pi_bajo"] == sin["pi_alto"] == 230 and sin["prob_cumple"] == 0  # medida: nada que predecir
    sulf = fila.loc["Espesante complejo de litio → complejo sulfonato de calcio"]
    # la predicción de una grasa concreta es más ancha que el intervalo del efecto promedio
    assert sulf["pi_alto"] - sulf["pi_bajo"] > sulf["ic_alto"] - sulf["ic_bajo"]
    assert sulf["prob_cumple"] > RG.PROB_SEGURA and sulf["cumple_seguro"]
    poli = fila.loc["Espesante complejo de litio → poliurea"]
    assert poli["prob_cumple"] < 0.01 and not poli["cumple"]


def test_errores_robustos_y_bootstrap(con_tope):
    e = RG.errores_bootstrap(con_tope, n=60)
    assert {"ee_clasico", "ee_robusto", "ee_bootstrap"} <= set(e.columns)
    assert ((e["ee_bootstrap"] / e["ee_robusto"]).between(0.5, 2)).all()  # con datos bien portados coinciden
    m = RG.ajustar_tobit(con_tope, bootstrap=60)
    assert m.errores.startswith("bootstrap")
    assert np.allclose(np.sqrt(np.diag(m.cov)), e["ee_bootstrap"].to_numpy(), rtol=1e-6)


def test_validacion_tobit(con_tope):
    v = RG.validar(con_tope, k=4, metodo="tobit")
    assert (v["rmse_modelo"] < v["rmse_promedio"]).all()


@pytest.fixture(scope="module")
def con_otras(catalogo):
    """El catálogo sintético con Timken (efecto aditivo) y soldadura (efecto multiplicativo) conocidos."""
    rng = np.random.default_rng(11)
    sulf = (catalogo["espesante"] == "complejo sulfonato de calcio").to_numpy()
    timken = 45 + 10 * sulf + 2 * catalogo["grado_nlgi_por_penetracion"] + rng.normal(0, 2, len(catalogo))
    soldadura = 300 * np.exp(0.5 * sulf + rng.normal(0, 0.05, len(catalogo)))
    return catalogo.assign(carga_timken_ok_lb=timken.round(), punto_de_soldadura_cuatro_bolas_kgf=soldadura.round())


def test_otras_propiedades(con_otras):
    timken = RG.ajustar_modelo(con_otras, "timken")
    assert timken.metodo == "ols" and timken.prop == "timken"  # sin tope de medición no hace falta el Tobit
    assert timken.params["espesante: complejo sulfonato de calcio"] == pytest.approx(10, abs=1.5)
    t, rec = RG.ordenar(RG.modificaciones(timken, base(con_otras, carga_timken_ok_lb=50.0), objetivo=58))
    assert t.attrs["unidad"] == "lb" and not t.attrs["relativo"]
    assert rec["cambio"] == "Espesante complejo de litio → complejo sulfonato de calcio"
    assert rec["esperado"] == pytest.approx(50 + rec["efecto"])


def test_propiedad_en_logaritmo_da_efectos_en_porcentaje(con_otras):
    m = RG.ajustar_modelo(con_otras, "soldadura")
    t = RG.modificaciones(m, base(con_otras, punto_de_soldadura_cuatro_bolas_kgf=300.0), objetivo=450)
    assert t.attrs["relativo"]
    sulf = t.set_index("cambio").loc["Espesante complejo de litio → complejo sulfonato de calcio"]
    assert sulf["efecto"] == pytest.approx(np.expm1(0.5), abs=0.06)  # +65 %
    assert sulf["esperado"] == pytest.approx(300 * (1 + sulf["efecto"]))
    assert sulf["ic_bajo"] < sulf["efecto"] < sulf["ic_alto"] and sulf["cumple_seguro"]
    v = RG.validar(con_otras, k=4, prop="soldadura")
    assert (v["rmse_modelo"] < v["rmse_promedio"]).all()


def test_menos_es_mejor_con_valores_negativos(catalogo):
    """Temperatura mínima: valores bajo cero (no se descartan) y "llegar" es quedar en el objetivo o más abajo."""
    rng = np.random.default_rng(3)
    pao = (catalogo["aceite_base"] == "pao").to_numpy()
    tmin = -20 - 10 * pao + rng.normal(0, 2, len(catalogo))
    cat = catalogo.assign(temperatura_de_servicio_c_min=tmin.round())
    assert len(RG.datos(cat, "tmin")) == len(cat)
    m = RG.ajustar_modelo(cat, "tmin")
    assert m.params["aceite_base: pao"] == pytest.approx(-10, abs=1.5)
    t, rec = RG.ordenar(RG.modificaciones(m, base(cat, temperatura_de_servicio_c_min=-20.0), objetivo=-26))
    assert t.attrs["menor"] and not t.iloc[0]["cumple"]
    assert rec["cambio"] == "Aceite base mineral → pao" and rec["cumple_seguro"]
    assert t.set_index("cambio").loc["Aceite base mineral → ester", "prob_cumple"] < 0.01
    _, rec = RG.ordenar(RG.modificaciones(m, base(cat, temperatura_de_servicio_c_min=-20.0), objetivo=-10))
    assert rec is None  # la base ya llega: -20 está abajo de -10
