"""Pruebas de scripts/similitud.py (similitud coseno sobre propiedades técnicas)."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import similitud as S


@pytest.fixture
def catalogo():
    rng = np.random.default_rng(3)
    n = 60
    return pd.DataFrame({
        "codigoproducto": [f"G-{i}" for i in range(n)], "familia": "grasa",
        "espesante": rng.choice(["complejo de litio", "poliurea"], n),
        "aceite_base": rng.choice(["mineral", "pao"], n),
        "grado_nlgi_por_penetracion": rng.choice([1.0, 2.0, 3.0], n),
        "viscosidad_del_aceite_base_a_40c_cst": rng.choice([100.0, 220.0, 460.0], n),
        "temperatura_de_servicio_c_min": rng.choice([-40.0, -20.0], n),
        "temperatura_de_servicio_c_max": rng.choice([120.0, 150.0, 180.0], n),
        "punto_de_gota_c": rng.uniform(180, 300, n).round(),
    })


def test_el_mismo_producto_da_uno(catalogo):
    s = S.coseno(catalogo.iloc[5], catalogo, catalogo)
    assert s.iloc[5] == pytest.approx(1.0)
    assert s.between(-1 - 1e-9, 1 + 1e-9).all()


def test_estandariza_para_que_las_unidades_no_dominen(catalogo):
    v, m = S.vectores(catalogo.iloc[0], catalogo, catalogo)
    num = [c for c in S.NUMERICAS if c in v.index]
    assert m[num].mean().abs().max() < 1e-9  # centradas en la media del catálogo
    assert m[num].std().sub(1).abs().max() < 1e-9  # misma escala: °C, cSt y NLGI pesan igual


def test_solo_usa_lo_que_trae_la_ficha(catalogo):
    ficha = pd.Series({"familia": "grasa", "grado_nlgi_por_penetracion": 2.0, "espesante": "poliurea"})
    v, m = S.vectores(ficha, catalogo, catalogo)
    assert list(v.index) == ["grado_nlgi_por_penetracion", "espesante"]
    assert (m["espesante"] == (catalogo["espesante"] == "poliurea")).all()


def test_dato_faltante_no_suma_ni_resta(catalogo):
    con_hueco = catalogo.copy()
    con_hueco.loc[3, "punto_de_gota_c"] = np.nan
    _, m = S.vectores(catalogo.iloc[0], con_hueco, catalogo)
    assert m.loc[3, "punto_de_gota_c"] == 0


def test_ficha_sin_datos_comparables_da_cero(catalogo):
    s = S.coseno(pd.Series({"familia": "grasa"}), catalogo, catalogo)
    assert (s == 0).all()


def test_mide_direccion_no_distancia(catalogo):
    """La limitación que justifica mezclarlo con el parecido técnico: el doble de lejos en la misma dirección
    da el mismo coseno."""
    v, _ = S.vectores(catalogo.iloc[0], catalogo, catalogo)
    num = [c for c in S.NUMERICAS if c in v.index]
    media, desv = S._transformar(catalogo).mean(), S._transformar(catalogo).std()
    ficha = catalogo.iloc[[0]].copy()
    extremo = catalogo.iloc[[0]].copy()
    for c in num:
        z = (S._transformar(ficha)[c].iloc[0] - media[c]) / desv[c]
        valor = media[c] + 2 * z * desv[c]
        extremo[c] = np.exp(valor) if c in S.LOGARITMO else valor
    extremo[["espesante", "aceite_base"]] = None  # solo las numéricas
    f = ficha.iloc[0].drop(["espesante", "aceite_base"])
    assert S.coseno(f, extremo, catalogo).iloc[0] == pytest.approx(1.0)


def test_respeta_criticas():
    ficha = pd.Series({"grado_nlgi_por_penetracion": 2.0, "viscosidad_del_aceite_base_a_40c_cst": 460.0})
    assert S.respeta_criticas(ficha, pd.Series({"grado_nlgi_por_penetracion": 2.0,
                                                "viscosidad_del_aceite_base_a_40c_cst": 500.0}))
    assert not S.respeta_criticas(ficha, pd.Series({"grado_nlgi_por_penetracion": 2.0,
                                                    "viscosidad_del_aceite_base_a_40c_cst": 2800.0}))
    assert not S.respeta_criticas(ficha, pd.Series({"grado_nlgi_por_penetracion": 1.0}))
