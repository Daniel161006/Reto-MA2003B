"""Regresión lineal del punto de gota de las grasas Interlub, para especificar qué modificar en la grasa base.

Cuando ningún producto Interlub sustituye directo a la ficha de la competencia, el recomendador propone partir de la
grasa Interlub más parecida (recomendador.propuesta_nuevo). Este módulo estima con el catálogo cuánto cambiaría el
punto de gota de esa grasa si se modifica su formulación, y dice qué cambios alcanzan lo que pide la ficha.

Modelo (mínimos cuadrados ordinarios, una fila por grasa del catálogo):

    punto_de_gota = b0 + b_espesante + b_aceite_base + b1 * NLGI + b2 * log(viscosidad del aceite base a 40 °C)

- Espesante y aceite base entran como variables indicadoras (referencia en REF: complejo de litio y mineral), así cada
  coeficiente es "cuántos °C cambia el punto de gota al pasar de la referencia a esa opción, con lo demás igual".
- La viscosidad va en logaritmo: los grados ISO VG crecen en proporción (220, 320, 460…), no en suma.
- El catálogo no trae la formulación (% de espesante, aditivos), solo propiedades del producto terminado. Por eso
  el modelo relaciona propiedades entre sí: es una asociación en el catálogo, no causalidad, y hay que validarla
  en el laboratorio.
- Tope de medición: en el catálogo, 304 °C significa "304 °C o más" (un tercio de las grasas). Mínimos cuadrados
  trata ese tope como valor exacto y subestima los efectos; `comparar_tobit` lo cuantifica. Las predicciones de
  este módulo son, por eso, conservadoras.

Uso:
    modelo = ajustar(interlub)
    tabla = modificaciones(modelo, base, ficha=ficha)   # base: fila del catálogo; ficha: fila de fichas_pdf
"""

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import optimize, stats

TOPE = 304.0  # °C: el catálogo anota así el punto de gota de las grasas que no gotean en la prueba
REF = {"espesante": "complejo de litio", "aceite_base": "mineral"}  # categorías de referencia
COLUMNAS = {"punto_de_gota_c": "gota", "grado_nlgi_por_penetracion": "nlgi",
            "viscosidad_del_aceite_base_a_40c_cst": "visc"}


def datos(interlub):
    """Grasas del catálogo con todo lo que usa el modelo, en columnas cortas: gota, espesante, aceite_base, nlgi,
    visc, log_visc y censurado (punto de gota en el tope de medición)."""
    g = interlub[interlub["familia"] == "grasa"].rename(columns=COLUMNAS)
    g = g[["codigoproducto", "gota", "espesante", "aceite_base", "nlgi", "visc"]].dropna()
    g = g[g["visc"] > 0].assign(log_visc=lambda x: np.log(x["visc"]), censurado=lambda x: x["gota"] >= TOPE)
    return g.reset_index(drop=True)


def matriz(g, niveles):
    """Matriz de diseño: constante, una indicadora por opción de espesante y de aceite base (menos la de referencia),
    NLGI y log de la viscosidad. Los nombres de columna son los que se leen en la tabla de coeficientes."""
    X = pd.DataFrame({"constante": 1.0}, index=g.index)
    for var, opciones in niveles.items():
        for o in opciones:
            X[f"{var}: {o}"] = (g[var] == o).astype(float)
    X["nlgi"] = g["nlgi"].astype(float)
    X["log_visc"] = g["log_visc"].astype(float)
    return X


def ajustar(interlub):
    """Regresión lineal (OLS) del punto de gota con el catálogo. Devuelve el resultado de statsmodels; sus
    coeficientes se llaman "espesante: <opción>", "aceite_base: <opción>", "nlgi" y "log_visc"."""
    return _ajustar(datos(interlub))


def _ajustar(g):
    niveles = {v: sorted(set(g[v]) - {REF[v]}) for v in REF}
    return sm.OLS(g["gota"], matriz(g, niveles)).fit()


def niveles(modelo):
    """Opciones de espesante y aceite base que conoce el modelo (la de referencia primero)."""
    return {v: [REF[v]] + [n.split(": ", 1)[1] for n in modelo.params.index if n.startswith(v + ": ")] for v in REF}


def predecir(modelo, g):
    """Punto de gota que predice el modelo para un DataFrame con espesante, aceite_base, nlgi y log_visc."""
    nv = {v: o[1:] for v, o in niveles(modelo).items()}
    return modelo.predict(matriz(g, nv))


def validar(interlub, k=5, semilla=42):
    """Validación cruzada en k partes: error del modelo contra predecir siempre el promedio (la línea base).
    Las predicciones se recortan al tope de medición, como se leería el resultado."""
    from sklearn.model_selection import KFold

    g = datos(interlub)
    filas = []
    for i, (tr, te) in enumerate(KFold(k, shuffle=True, random_state=semilla).split(g), 1):
        m = _ajustar(g.iloc[tr])
        real = g["gota"].iloc[te]
        pred = predecir(m, g.iloc[te]).clip(upper=TOPE)
        prom = g["gota"].iloc[tr].mean()
        filas.append({"parte": i, "n_prueba": len(te),
                      "rmse_modelo": np.sqrt(((pred - real) ** 2).mean()),
                      "mae_modelo": (pred - real).abs().mean(),
                      "rmse_promedio": np.sqrt(((prom - real) ** 2).mean()),
                      "r2_prueba": 1 - ((pred - real) ** 2).sum() / ((real - real.mean()) ** 2).sum()})
    return pd.DataFrame(filas)


def comparar_tobit(interlub):
    """Coeficientes de OLS contra un Tobit (regresión lineal que sabe que 304 °C es "304 o más").
    Si el Tobit da efectos más grandes con el mismo signo, OLS es conservador."""
    m = ajustar(interlub)
    X, y = m.model.exog, m.model.endog
    tope = y >= TOPE

    def menos_logver(p):
        b, s = p[:-1], np.exp(p[-1])
        mu = X @ b
        return -(stats.norm.logpdf(y[~tope], mu[~tope], s).sum() + stats.norm.logsf(TOPE, mu[tope], s).sum())

    r = optimize.minimize(menos_logver, np.r_[m.params, np.log(np.sqrt(m.scale))], method="BFGS")
    ee = np.sqrt(np.diag(r.hess_inv))
    tabla = pd.DataFrame({"ols": m.params, "ee_ols": m.bse, "tobit": r.x[:-1], "ee_tobit": ee[:-1]})
    tabla.loc["sigma (error)"] = [np.sqrt(m.scale), np.nan, np.exp(r.x[-1]), np.nan]
    return tabla


def _fila(espesante, aceite_base, nlgi, visc):
    return pd.DataFrame({"espesante": [espesante], "aceite_base": [aceite_base], "nlgi": [float(nlgi)],
                         "log_visc": [np.log(float(visc))]})


def _x(modelo, fila):
    nv = {v: o[1:] for v, o in niveles(modelo).items()}
    return matriz(fila, nv).to_numpy()[0]


def modificaciones(modelo, base, ficha=None, objetivo=None, nivel=0.95):
    """Qué cambiarle a la grasa base para llegar al punto de gota que pide la ficha, según el modelo.

    base: fila del catálogo (DATOS_TEC_clean) de la grasa Interlub de partida.
    ficha: fila de la ficha de la competencia (opcional). Si trae NLGI o viscosidad del aceite base, el primer
        escenario ajusta la base a esos valores (son requisitos de la ficha, no opciones), y los demás escenarios
        parten de ahí. Si trae punto de gota, es el objetivo.
    objetivo: punto de gota a alcanzar (°C); tiene prioridad sobre el de la ficha.

    Devuelve una fila por escenario con: cambio (texto), efecto estimado sobre el punto de gota (°C) con su
    intervalo de confianza, punto de gota esperado (medido en la base + efecto, recortado al tope) y si alcanza el
    objetivo con el valor esperado (cumple) y con el extremo bajo del intervalo (cumple_seguro), y si cambia el
    espesante o el aceite base a uno distinto del que usa la ficha (se_aleja_de_la_ficha). Si el objetivo pasa
    del tope de medición, cumple y cumple_seguro quedan en None: el catálogo no puede confirmarlo. Vacía si la base
    no es una grasa o el modelo no conoce su espesante o aceite base.
    """
    b = base.rename(COLUMNAS)
    if b.get("familia") != "grasa" or pd.isna(b.get("nlgi")) or pd.isna(b.get("visc")):
        return pd.DataFrame()
    nv = niveles(modelo)
    esp, ace = nv["espesante"], nv["aceite_base"]
    if b["espesante"] not in esp or b["aceite_base"] not in ace:
        return pd.DataFrame()

    f = pd.Series(dtype=object) if ficha is None else ficha.rename(COLUMNAS)
    if objetivo is None and pd.notna(f.get("gota")):
        objetivo = float(f["gota"])
    nlgi = f["nlgi"] if pd.notna(f.get("nlgi")) else b["nlgi"]
    visc = f["visc"] if pd.notna(f.get("visc")) and f["visc"] > 0 else b["visc"]

    ajustes = []
    if nlgi != b["nlgi"]:
        ajustes.append(f"NLGI {b['nlgi']:g} → {nlgi:g}")
    if not np.isclose(visc, b["visc"]):
        ajustes.append(f"viscosidad del aceite base {b['visc']:g} → {visc:g} cSt")
    inicio = "Ajustar a la ficha (" + ", ".join(ajustes) + ")" if ajustes else "Sin cambios"
    escenarios = [(inicio, b["espesante"], b["aceite_base"])]
    escenarios += [(f"Espesante {b['espesante']} → {e}", e, b["aceite_base"]) for e in esp if e != b["espesante"]]
    escenarios += [(f"Aceite base {b['aceite_base']} → {a}", b["espesante"], a) for a in ace if a != b["aceite_base"]]

    x_base = _x(modelo, _fila(b["espesante"], b["aceite_base"], b["nlgi"], b["visc"]))
    medido = float(b["gota"]) if pd.notna(b.get("gota")) else float(predecir(
        modelo, _fila(b["espesante"], b["aceite_base"], b["nlgi"], b["visc"])).iloc[0])
    filas = []
    for texto, e, a in escenarios:
        cambio = texto if texto == inicio or not ajustes else f"{texto} + ajustar a la ficha"
        contraste = _x(modelo, _fila(e, a, nlgi, visc)) - x_base
        t = modelo.t_test(contraste)
        efecto = float(np.squeeze(t.effect))
        lo, hi = np.squeeze(t.conf_int(alpha=1 - nivel))
        esperado = medido + efecto
        # arriba del tope el catálogo no distingue valores: ni el modelo ni los datos pueden confirmar el objetivo
        verificable = objetivo is not None and objetivo <= TOPE
        # cambiar el espesante o el aceite base a uno distinto del de la ficha obliga a limpiar el equipo del
        # cliente o probar compatibilidad: se marca para preferir los cambios que no lo hacen
        aleja = any(pd.notna(f.get(c)) and v != b[c] and v != f[c]
                    for c, v in (("espesante", e), ("aceite_base", a)))
        filas.append({"cambio": cambio, "efecto_c": efecto, "ic_bajo_c": float(lo), "ic_alto_c": float(hi),
                      "esperado_c": min(esperado, TOPE), "en_tope": esperado >= TOPE,
                      "cumple": esperado >= objetivo if verificable else None,
                      "cumple_seguro": medido + lo >= objetivo if verificable else None,
                      "se_aleja_de_la_ficha": aleja})
    tabla = pd.DataFrame(filas)
    tabla.attrs.update(objetivo=objetivo, medido_base=medido, base_en_tope=medido >= TOPE,
                       objetivo_sobre_tope=objetivo is not None and objetivo > TOPE)
    return tabla


def ordenar(tabla):
    """Primera fila (la base ajustada a la ficha) fija y el resto de mejor a peor opción, más el cambio recomendado
    (None si ninguno alcanza el objetivo o no hay objetivo verificable).

    Orden: alcanza con margen > alcanza > no alcanza; luego, los que no cambian el espesante o el aceite base de la
    ficha (no obligan a limpiar el equipo del cliente); luego la estimación más precisa (intervalo más angosto, o
    sea, más grasas del catálogo que la respaldan). Sin objetivo, de mayor a menor efecto.
    """
    if tabla.empty:
        return tabla, None
    resto = tabla.iloc[1:].assign(_ancho=lambda t: t["ic_alto_c"] - t["ic_bajo_c"])
    verificable = tabla.attrs["objetivo"] is not None and not tabla.attrs["objetivo_sobre_tope"]
    if verificable:
        resto = resto.sort_values(["cumple_seguro", "cumple", "se_aleja_de_la_ficha", "_ancho"],
                                  ascending=[False, False, True, True])
    else:
        resto = resto.sort_values("efecto_c", ascending=False)
    ordenada = pd.concat([tabla.iloc[:1], resto.drop(columns="_ancho")]).reset_index(drop=True)
    ordenada.attrs = dict(tabla.attrs)
    recomendado = None
    if verificable and not tabla.iloc[0]["cumple"]:
        recomendado = next((r for _, r in ordenada.iloc[1:].iterrows() if r["cumple"]), None)
    return ordenada, recomendado
