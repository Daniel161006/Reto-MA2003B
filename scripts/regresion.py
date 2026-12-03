"""Regresión lineal de propiedades de las grasas Interlub, para especificar qué modificar en una grasa.

Cuando a la grasa Interlub elegida (el mejor sustituto, o la base de un producto nuevo) le falta alguna propiedad de
la ficha de la competencia, este módulo estima con el catálogo cuánto cambiaría esa propiedad si se modifica su
formulación, y dice qué cambios alcanzan lo que pide la ficha.

Propiedades que se predicen (PROPIEDADES): las que el catálogo explica razonablemente con estas variables en grasas
que el modelo no vio (validación cruzada, notebooks/04_regresion.ipynb sección 8):

    punto de gota        R² ≈ 0.59   (Tobit: 304 °C significa "304 o más")
    carga Timken OK      R² ≈ 0.53
    temperatura mínima   R² ≈ 0.46   (menos es mejor: "llegar" es quedar igual o más abajo)
    soldadura 4 bolas    R² ≈ 0.39   (en logaritmo: sube por escalones proporcionales, 250, 315, 400, 500, 620…)

Temperatura máxima (≈ 0.26) y desgaste 4 bolas (≈ 0) no se predicen: dependen sobre todo de aditivos y de cómo
declara cada fabricante, que el catálogo no trae.

Modelo (una fila por grasa del catálogo; "propiedad" es cualquiera de las de arriba):

    propiedad = b0 + b_espesante + b_aceite_base + b1 * NLGI + b2 * log(viscosidad del aceite base a 40 °C) + error

- Espesante y aceite base entran como variables indicadoras (referencia en REF: complejo de litio y mineral), así cada
  coeficiente es "cuántos °C cambia el punto de gota al pasar de la referencia a esa opción, con lo demás igual".
- La viscosidad va en logaritmo: los grados ISO VG crecen en proporción (220, 320, 460…), no en suma.
- El catálogo no trae la formulación (% de espesante, aditivos), solo propiedades del producto terminado. Por eso
  el modelo relaciona propiedades entre sí: es una asociación en el catálogo, no causalidad, y hay que validarla
  en el laboratorio.
- Escala logarítmica (soldadura): el modelo se ajusta sobre log(propiedad), así que cada efecto es un porcentaje
  ("+40 %") en vez de una cantidad fija.
- Tope de medición del punto de gota: en el catálogo, 304 °C significa "304 °C o más" (un tercio de las grasas). Mínimos cuadrados
  (OLS, `ajustar`) trata ese tope como valor exacto y subestima los efectos. Por eso las predicciones usan un
  **Tobit** (`ajustar_tobit`): la misma regresión lineal, estimada por máxima verosimilitud sabiendo que esas grasas
  están "en 304 o más". OLS se queda para los diagnósticos (residuos, VIF, prueba F) y como comparación.
- Intervalos: los errores estándar son **robustos** (sándwich de Huber-White; HC3 en OLS), porque los residuos no
  son normales. `errores_bootstrap` los compara con un bootstrap. Para cada cambio se reporta el intervalo de
  confianza del **efecto** (cuánto cambia en promedio) y el intervalo de **predicción** de la grasa nueva (suma la
  variación entre grasas que el modelo no explica, sigma), con la probabilidad de que alcance la ficha.

Uso:
    modelo = ajustar_modelo(interlub, "timken")         # "gota" (Tobit), "timken", "tmin" o "soldadura"
    tabla = modificaciones(modelo, base, ficha=ficha)   # base: fila del catálogo; ficha: fila de fichas_pdf
    tabla, recomendado = ordenar(tabla)
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import optimize, stats

PROB_SEGURA = 0.8  # probabilidad de alcanzar la ficha desde la que un cambio "cumple" (abajo de 0.5, "no llega")
REF = {"espesante": "complejo de litio", "aceite_base": "mineral"}  # categorías de referencia
PREDICTORAS = {"grado_nlgi_por_penetracion": "nlgi", "viscosidad_del_aceite_base_a_40c_cst": "visc"}


@dataclass(frozen=True)
class Propiedad:
    clave: str     # nombre corto (columna en `datos`)
    columna: str   # columna del catálogo y de la ficha
    nombre: str    # para los textos
    unidad: str
    tope: float | None = None  # tope de medición: el catálogo anota así "este valor o más" (se ajusta con Tobit)
    log: bool = False          # se ajusta en logaritmo: los efectos son porcentajes
    menor: bool = False        # menos es mejor: alcanzar la ficha es quedar en su valor o abajo


PROPIEDADES = {p.clave: p for p in [
    Propiedad("gota", "punto_de_gota_c", "punto de gota", "°C", tope=304.0),
    Propiedad("timken", "carga_timken_ok_lb", "carga Timken OK", "lb"),
    Propiedad("tmin", "temperatura_de_servicio_c_min", "temperatura mínima", "°C", menor=True),
    Propiedad("soldadura", "punto_de_soldadura_cuatro_bolas_kgf", "punto de soldadura 4 bolas", "kgf", log=True),
]}
TOPE = PROPIEDADES["gota"].tope  # °C: el catálogo anota así el punto de gota de las grasas que no gotean
COLUMNAS = {"punto_de_gota_c": "gota", **PREDICTORAS}  # compatibilidad: nombres cortos del punto de gota


def propiedad(p):
    """La Propiedad a partir de su clave ("gota", "timken", "tmin", "soldadura"), de su columna o de sí misma."""
    if isinstance(p, Propiedad):
        return p
    return PROPIEDADES.get(p) or next(x for x in PROPIEDADES.values() if x.columna == p)


def datos(interlub, prop="gota"):
    """Grasas del catálogo con todo lo que usa el modelo de `prop`, en columnas cortas: la propiedad con su clave
    (p. ej. gota), y (lo que se ajusta: la propiedad o su logaritmo), espesante, aceite_base, nlgi, visc, log_visc
    y censurado (en el tope de medición)."""
    p = propiedad(prop)
    g = interlub[interlub["familia"] == "grasa"].rename(columns={**PREDICTORAS, p.columna: p.clave})
    g = g.reindex(columns=["codigoproducto", p.clave, "espesante", "aceite_base", "nlgi", "visc"]).dropna()  # sin la columna: vacía
    g[[p.clave, "nlgi", "visc"]] = g[[p.clave, "nlgi", "visc"]].astype(float)
    g = g[(g["visc"] > 0) & ((g[p.clave] > 0) | (not p.log))].reset_index(drop=True)  # el log pide valores > 0
    valor = g[p.clave].astype(float)
    g = g.assign(log_visc=np.log(g["visc"].astype(float)), y=np.log(valor) if p.log else valor,
                 censurado=valor >= p.tope if p.tope is not None else False)
    g.attrs["prop"] = p.clave
    return g


def _tope_modelo(p):
    """El tope en la escala en que se ajusta el modelo."""
    return None if p.tope is None else (np.log(p.tope) if p.log else p.tope)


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


def ajustar(interlub, prop="gota"):
    """Regresión lineal (OLS) de `prop` con el catálogo. Devuelve el resultado de statsmodels; sus coeficientes se
    llaman "espesante: <opción>", "aceite_base: <opción>", "nlgi" y "log_visc"."""
    return _ajustar(datos(interlub, prop))


def _ajustar(g):
    niveles = {v: sorted(set(g[v]) - {REF[v]}) for v in REF}
    return sm.OLS(g["y"].rename(g.attrs.get("prop", "y")), matriz(g, niveles)).fit()


def niveles(modelo):
    """Opciones de espesante y aceite base que conoce el modelo (la de referencia primero)."""
    return {v: [REF[v]] + [n.split(": ", 1)[1] for n in modelo.params.index if n.startswith(v + ": ")] for v in REF}


class Modelo:
    """Lo que necesitan las predicciones de cualquier ajuste (OLS o Tobit): coeficientes, su covarianza (robusta),
    sigma (la variación entre grasas que el modelo no explica) y cuántas grasas lo respaldan."""

    def __init__(self, metodo, params, cov, sigma, nobs, censurados, cov_clasica=None, errores="robustos",
                 prop="gota"):
        self.metodo, self.params, self.cov, self.sigma = metodo, params, cov, float(sigma)
        self.nobs, self.censurados, self.errores = int(nobs), int(censurados), errores
        self.cov_clasica = cov if cov_clasica is None else cov_clasica
        self.prop = prop  # clave de PROPIEDADES; sigma y los coeficientes están en la escala del modelo (log si p.log)

    @property
    def bse(self):
        return pd.Series(np.sqrt(np.diag(self.cov)), index=self.params.index)

    def predict(self, X):
        return pd.Series(np.asarray(X, float) @ self.params.to_numpy(), index=getattr(X, "index", None))

    def __repr__(self):
        return (f"Modelo({self.prop}, {self.metodo}, n={self.nobs}, censurados={self.censurados}, "
                f"sigma={self.sigma:.3g})")


def _como_modelo(m, prop=None):
    """Acepta un Modelo o un resultado OLS de statsmodels (lo envuelve con errores robustos HC3). La propiedad sale
    del nombre de la variable que se ajustó (`datos` lo pone) si no se da."""
    if isinstance(m, Modelo):
        return m
    p = propiedad(prop or getattr(m.model, "endog_names", None) or "gota")

    def tabla(c):
        return pd.DataFrame(np.asarray(c), index=m.params.index, columns=m.params.index)

    tope = _tope_modelo(p)
    return Modelo("ols", m.params, tabla(m.cov_HC3), np.sqrt(m.scale), m.nobs,
                  0 if tope is None else (m.model.endog >= tope).sum(), cov_clasica=tabla(m.cov_params()),
                  prop=p.clave)


def _tobit(X, y, tope=TOPE):
    """Tobit con censura por arriba en `tope`, por máxima verosimilitud con gradiente analítico.
    Devuelve (coeficientes, log sigma, covarianza robusta, covarianza clásica) de (coeficientes, log sigma)."""
    X, y = np.asarray(X, float), np.asarray(y, float)
    c = y >= tope

    def evaluar(p):
        b, ls = p[:-1], p[-1]
        s = np.exp(ls)
        mu = X @ b
        z, zc = (y - mu) / s, (tope - mu) / s
        ll = np.where(c, stats.norm.logsf(zc), stats.norm.logpdf(z) - ls)
        lam = np.exp(stats.norm.logpdf(zc) - stats.norm.logsf(zc))  # razón inversa de Mills
        d_mu = np.where(c, lam / s, z / s)
        d_ls = np.where(c, lam * zc, z ** 2 - 1)
        puntajes = np.column_stack([X * d_mu[:, None], d_ls])  # derivada del log-verosímil de cada grasa
        return -ll.sum(), -puntajes.sum(axis=0), puntajes

    b0 = np.linalg.lstsq(X, y, rcond=None)[0]
    p0 = np.r_[b0, np.log(np.std(y - X @ b0))]
    r = optimize.minimize(lambda p: evaluar(p)[:2], p0, jac=True, method="BFGS", options={"gtol": 1e-8})
    # hessiano por diferencias centrales del gradiente analítico
    k, h = len(r.x), 1e-5
    H = np.empty((k, k))
    for j in range(k):
        e = np.zeros(k)
        e[j] = h
        H[:, j] = (evaluar(r.x + e)[1] - evaluar(r.x - e)[1]) / (2 * h)
    H = (H + H.T) / 2
    clasica = np.linalg.inv(H)
    puntajes = evaluar(r.x)[2]
    n = len(y)
    robusta = clasica @ (puntajes.T @ puntajes) @ clasica * n / (n - k)  # sándwich de Huber-White
    return r.x[:-1], r.x[-1], robusta, clasica


def ajustar_modelo(interlub, prop="gota", bootstrap=0, semilla=0):
    """El modelo que usan las predicciones de `prop`: Tobit si la propiedad tiene tope de medición (punto de gota:
    las grasas en el tope cuentan como "304 o más"), OLS con errores robustos si no.
    bootstrap > 0: la covarianza de los coeficientes sale de ese número de remuestreos en vez de la fórmula robusta.
    Conviene cuando una categoría está casi toda en el tope (bentonita): la fórmula subestima su incertidumbre."""
    p = propiedad(prop)
    g = datos(interlub, p)
    ajuste = _ajuste(p)
    m = ajuste(g)
    if bootstrap:
        boot = _remuestrear(g, ajuste, bootstrap, semilla)
        m.cov, m.errores = boot.cov().loc[m.params.index, m.params.index], f"bootstrap ({len(boot)} remuestreos)"
    return m


def ajustar_tobit(interlub, bootstrap=0, semilla=0):
    """Tobit del punto de gota (ver ajustar_modelo)."""
    return ajustar_modelo(interlub, "gota", bootstrap, semilla)


def _ajuste(p, metodo=None):
    """La función que ajusta `p` sobre la tabla de `datos`: Tobit si tiene tope (o metodo="tobit"), si no OLS."""
    if metodo == "ols" or (metodo is None and p.tope is None):
        return lambda g: _como_modelo(_ajustar(g), p)
    return lambda g: _ajustar_tobit(g, p)


def _ajustar_tobit(g, prop="gota"):
    p = propiedad(prop)
    niveles_ = {v: sorted(set(g[v]) - {REF[v]}) for v in REF}
    X = matriz(g, niveles_)
    tope = _tope_modelo(p)
    b, ls, robusta, clasica = _tobit(X, g["y"], np.inf if tope is None else tope)
    nombres = X.columns
    return Modelo("tobit", pd.Series(b, index=nombres),
                  pd.DataFrame(robusta[:-1, :-1], index=nombres, columns=nombres), np.exp(ls), len(g),
                  g["censurado"].sum(), cov_clasica=pd.DataFrame(clasica[:-1, :-1], index=nombres, columns=nombres),
                  prop=p.clave)


def predecir(modelo, g):
    """Lo que predice el modelo para un DataFrame con espesante, aceite_base, nlgi y log_visc, en la escala del
    modelo (logaritmo si la propiedad va en log; en el Tobit es el valor sin el tope: puede pasar de 304)."""
    nv = {v: o[1:] for v, o in niveles(modelo).items()}
    return modelo.predict(matriz(g, nv))


def validar(interlub, k=5, semilla=42, metodo="ols", prop="gota"):
    """Validación cruzada en k partes: error del modelo (metodo "ols" o "tobit") contra predecir siempre el
    promedio (la línea base), en las unidades de la propiedad. Las predicciones se recortan al tope de medición,
    como se leería el resultado."""
    from sklearn.model_selection import KFold

    p = propiedad(prop)
    g = datos(interlub, p)
    ajuste = _ajuste(p, metodo)
    filas = []
    for i, (tr, te) in enumerate(KFold(k, shuffle=True, random_state=semilla).split(g), 1):
        m = ajuste(g.iloc[tr])
        real = g[p.clave].iloc[te]
        pred = predecir(m, g.iloc[te])
        pred = (np.exp(pred) if p.log else pred).clip(upper=p.tope).to_numpy()
        prom = g[p.clave].iloc[tr].mean()
        filas.append({"parte": i, "n_prueba": len(te),
                      "rmse_modelo": np.sqrt(((pred - real) ** 2).mean()),
                      "mae_modelo": (pred - real).abs().mean(),
                      "rmse_promedio": np.sqrt(((prom - real) ** 2).mean()),
                      "r2_prueba": 1 - ((pred - real) ** 2).sum() / ((real - real.mean()) ** 2).sum()})
    return pd.DataFrame(filas)


def comparar_tobit(interlub):
    """Coeficientes de OLS contra el Tobit, con errores estándar robustos de cada uno.
    Si el Tobit da efectos más grandes con el mismo signo, OLS es conservador."""
    ols = _como_modelo(ajustar(interlub))
    tob = ajustar_tobit(interlub)
    tabla = pd.DataFrame({"ols": ols.params, "ee_ols": ols.bse, "tobit": tob.params, "ee_tobit": tob.bse})
    tabla.loc["sigma (error)"] = [ols.sigma, np.nan, tob.sigma, np.nan]
    return tabla


def _remuestrear(g, ajuste, n, semilla):
    """Coeficientes de `n` reajustes con remuestreos (con reemplazo) de las grasas. Se descartan los remuestreos
    que pierden alguna categoría, porque ahí el coeficiente de esa categoría no existe."""
    rng = np.random.default_rng(semilla)
    muestras = []
    for _ in range(n):
        gb = g.iloc[rng.integers(0, len(g), len(g))].reset_index(drop=True)
        if any(set(gb[v]) != set(g[v]) for v in REF):
            continue
        muestras.append(_como_modelo(ajuste(gb)).params)
    return pd.DataFrame(muestras)


def errores_bootstrap(interlub, n=300, semilla=0, metodo="tobit", prop="gota"):
    """Errores estándar de los coeficientes de tres formas: clásicos (suponen residuos normales), robustos
    (sándwich, los que usan las predicciones) y por bootstrap (se reajusta el modelo con `n` remuestreos de las
    grasas). Si robusto y bootstrap se parecen, los intervalos de la página son confiables."""
    p = propiedad(prop)
    g = datos(interlub, p)
    ajuste = _ajuste(p, metodo)
    m = ajuste(g)
    boot = _remuestrear(g, ajuste, n, semilla)
    return pd.DataFrame({"coef": m.params, "ee_clasico": np.sqrt(np.diag(m.cov_clasica)), "ee_robusto": m.bse,
                         "ee_bootstrap": boot.std(), "ic_bajo_boot": boot.quantile(0.025),
                         "ic_alto_boot": boot.quantile(0.975)}).assign(remuestreos=len(boot))


def _fila(espesante, aceite_base, nlgi, visc):
    return pd.DataFrame({"espesante": [espesante], "aceite_base": [aceite_base], "nlgi": [float(nlgi)],
                         "log_visc": [np.log(float(visc))]})


def _x(modelo, fila):
    nv = {v: o[1:] for v, o in niveles(modelo).items()}
    return matriz(fila, nv).to_numpy()[0]


def modificaciones(modelo, base, ficha=None, objetivo=None, nivel=0.95):
    """Qué cambiarle a la grasa base para llegar a lo que pide la ficha en la propiedad del modelo.

    base: fila del catálogo (DATOS_TEC_clean) de la grasa Interlub de partida.
    ficha: fila de la ficha de la competencia (opcional). Si trae NLGI o viscosidad del aceite base, el primer
        escenario ajusta la base a esos valores (son requisitos de la ficha, no opciones), y los demás escenarios
        parten de ahí. Si trae la propiedad, es el objetivo.
    objetivo: valor a alcanzar; tiene prioridad sobre el de la ficha.

    modelo: Modelo (ajustar_modelo, recomendado) o resultado OLS de `ajustar`.

    Devuelve una fila por escenario con:
    - cambio (texto) y efecto estimado con su intervalo de confianza (ic_*: dónde está el efecto promedio, con
      errores robustos o bootstrap). En unidades de la propiedad o, si va en logaritmo, como fracción (0.25 = +25 %);
    - esperado: valor medido de la base con el efecto, recortado al tope; pi_*: intervalo de predicción de la grasa
      nueva (además suma sigma, lo que varían entre sí grasas con la misma receta);
    - prob_cumple: probabilidad de que la grasa nueva alcance el objetivo; cumple (≥ 0.5) y cumple_seguro
      (≥ PROB_SEGURA). Si el objetivo pasa del tope de medición quedan en None: el catálogo no puede confirmarlo;
    - se_aleja_de_la_ficha: cambia el espesante o el aceite base a uno distinto del que usa la ficha.
    Los attrs dicen la propiedad (prop, nombre, unidad, relativo, tope), el objetivo y el valor medido de la base.
    Vacía si la base no es una grasa o el modelo no conoce su espesante o aceite base.
    """
    modelo = _como_modelo(modelo)
    p = propiedad(modelo.prop)
    nombres = {**PREDICTORAS, p.columna: "valor"}
    b = base.rename(nombres)
    if b.get("familia") != "grasa" or pd.isna(b.get("nlgi")) or pd.isna(b.get("visc")):
        return pd.DataFrame()
    nv = niveles(modelo)
    esp, ace = nv["espesante"], nv["aceite_base"]
    if b["espesante"] not in esp or b["aceite_base"] not in ace:
        return pd.DataFrame()

    f = pd.Series(dtype=object) if ficha is None else ficha.rename(nombres)
    if objetivo is None and pd.notna(f.get("valor")):
        objetivo = float(f["valor"])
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

    # todo se calcula en la escala del modelo (log si p.log) y se pasa a unidades al final
    def a_escala(v):
        return np.log(v) if p.log else v

    def a_unidades(v):
        return np.exp(v) if p.log else v

    tope = np.inf if p.tope is None else p.tope
    x_base = _x(modelo, _fila(b["espesante"], b["aceite_base"], b["nlgi"], b["visc"]))
    hay_medido = pd.notna(b.get("valor")) and (float(b["valor"]) > 0 or not p.log)
    medido = a_escala(float(b["valor"])) if hay_medido else float(x_base @ modelo.params.to_numpy())
    beta, cov = modelo.params.to_numpy(), modelo.cov.to_numpy()
    z = stats.norm.ppf(1 - (1 - nivel) / 2)
    # arriba del tope el catálogo no distingue valores: ni el modelo ni los datos pueden confirmar el objetivo
    verificable = objetivo is not None and (objetivo > 0 or not p.log) and objetivo <= tope
    filas = []
    for texto, e, a in escenarios:
        cambio = texto if texto == inicio or not ajustes else f"{texto} + ajustar a la ficha"
        contraste = _x(modelo, _fila(e, a, nlgi, visc)) - x_base
        efecto = float(contraste @ beta)
        ee = float(np.sqrt(contraste @ cov @ contraste))
        esperado = medido + efecto
        # la grasa nueva no es "la grasa promedio" con esa receta: varía como varían entre sí las del catálogo.
        # Sin ningún cambio sobre una base medida no hay nada que predecir.
        ruido = modelo.sigma if (np.any(contraste != 0) or not hay_medido) else 0.0
        ee_pred = float(np.hypot(ee, ruido))
        if not verificable:
            prob = None
        elif ee_pred == 0:
            prob = float(esperado <= a_escala(objetivo) if p.menor else esperado >= a_escala(objetivo))
        else:  # probabilidad de quedar arriba del objetivo (o abajo, si menos es mejor)
            z_obj = (a_escala(objetivo) - esperado) / ee_pred
            prob = float(stats.norm.cdf(z_obj) if p.menor else stats.norm.sf(z_obj))
        # cambiar el espesante o el aceite base a uno distinto del de la ficha obliga a limpiar el equipo del
        # cliente o probar compatibilidad: se marca para preferir los cambios que no lo hacen
        aleja = any(pd.notna(f.get(c)) and v != b[c] and v != f[c]
                    for c, v in (("espesante", e), ("aceite_base", a)))
        lo, hi = efecto - z * ee, efecto + z * ee
        if p.log:  # efecto como fracción: exp(0.22) - 1 = +25 %
            efecto, lo, hi = np.expm1(efecto), np.expm1(lo), np.expm1(hi)
        esp_u = a_unidades(esperado)
        filas.append({"cambio": cambio, "efecto": efecto, "ic_bajo": lo, "ic_alto": hi,
                      "esperado": min(esp_u, tope), "en_tope": esp_u >= tope,
                      "pi_bajo": min(a_unidades(esperado - z * ee_pred), tope),
                      "pi_alto": min(a_unidades(esperado + z * ee_pred), tope),
                      "prob_cumple": prob,
                      "cumple": None if prob is None else prob >= 0.5,
                      "cumple_seguro": None if prob is None else prob >= PROB_SEGURA,
                      "se_aleja_de_la_ficha": aleja})
    tabla = pd.DataFrame(filas)
    medido_u = a_unidades(medido)
    tabla.attrs.update(prop=p.clave, nombre=p.nombre, unidad=p.unidad, relativo=p.log, tope=p.tope, menor=p.menor,
                       objetivo=objetivo, medido_base=medido_u, base_medida=hay_medido,
                       base_en_tope=medido_u >= tope, objetivo_sobre_tope=objetivo is not None and objetivo > tope,
                       metodo=modelo.metodo, sigma=modelo.sigma, nobs=modelo.nobs, censurados=modelo.censurados)
    return tabla


def ordenar(tabla):
    """Primera fila (la base ajustada a la ficha) fija y el resto de mejor a peor opción, más el cambio recomendado
    (None si ninguno alcanza el objetivo o no hay objetivo verificable).

    Orden: alcanza con probabilidad ≥ PROB_SEGURA > probable (≥ 0.5) > no alcanza; luego, los que no cambian el
    espesante o el aceite base de la ficha (no obligan a limpiar el equipo del cliente); luego la estimación más
    precisa (intervalo más angosto: la que más grasas del catálogo respaldan) y, a igualdad, la más probable. No se
    elige por la probabilidad primero porque los efectos más grandes suelen ser los peor medidos (bentonita: casi
    todas sus grasas están en el tope). Sin objetivo, del efecto más favorable al menos (si menos es mejor, del más
    negativo al más positivo).
    """
    if tabla.empty:
        return tabla, None
    resto = tabla.iloc[1:].assign(_ancho=lambda t: t["ic_alto"] - t["ic_bajo"])
    verificable = tabla.attrs["objetivo"] is not None and not tabla.attrs["objetivo_sobre_tope"]
    if verificable:
        resto = resto.sort_values(["cumple_seguro", "cumple", "se_aleja_de_la_ficha", "_ancho", "prob_cumple"],
                                  ascending=[False, False, True, True, False])
    else:
        resto = resto.sort_values("efecto", ascending=bool(tabla.attrs.get("menor")))
    ordenada = pd.concat([tabla.iloc[:1], resto.drop(columns="_ancho")]).reset_index(drop=True)
    ordenada.attrs = dict(tabla.attrs)
    recomendado = None
    if verificable and not tabla.iloc[0]["cumple"]:
        recomendado = next((r for _, r in ordenada.iloc[1:].iterrows() if r["cumple"]), None)
    return ordenada, recomendado
