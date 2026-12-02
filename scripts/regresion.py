"""Regresión lineal del punto de gota de las grasas Interlub, para especificar qué modificar en la grasa base.

Cuando ningún producto Interlub sustituye directo a la ficha de la competencia, el recomendador propone partir de la
grasa Interlub más parecida (recomendador.propuesta_nuevo). Este módulo estima con el catálogo cuánto cambiaría el
punto de gota de esa grasa si se modifica su formulación, y dice qué cambios alcanzan lo que pide la ficha.

Modelo (una fila por grasa del catálogo):

    punto_de_gota = b0 + b_espesante + b_aceite_base + b1 * NLGI + b2 * log(viscosidad del aceite base a 40 °C) + error

- Espesante y aceite base entran como variables indicadoras (referencia en REF: complejo de litio y mineral), así cada
  coeficiente es "cuántos °C cambia el punto de gota al pasar de la referencia a esa opción, con lo demás igual".
- La viscosidad va en logaritmo: los grados ISO VG crecen en proporción (220, 320, 460…), no en suma.
- El catálogo no trae la formulación (% de espesante, aditivos), solo propiedades del producto terminado. Por eso
  el modelo relaciona propiedades entre sí: es una asociación en el catálogo, no causalidad, y hay que validarla
  en el laboratorio.
- Tope de medición: en el catálogo, 304 °C significa "304 °C o más" (un tercio de las grasas). Mínimos cuadrados
  (OLS, `ajustar`) trata ese tope como valor exacto y subestima los efectos. Por eso las predicciones usan un
  **Tobit** (`ajustar_tobit`): la misma regresión lineal, estimada por máxima verosimilitud sabiendo que esas grasas
  están "en 304 o más". OLS se queda para los diagnósticos (residuos, VIF, prueba F) y como comparación.
- Intervalos: los errores estándar son **robustos** (sándwich de Huber-White; HC3 en OLS), porque los residuos no
  son normales. `errores_bootstrap` los compara con un bootstrap. Para cada cambio se reporta el intervalo de
  confianza del **efecto** (cuánto cambia en promedio) y el intervalo de **predicción** de la grasa nueva (suma la
  variación entre grasas que el modelo no explica, sigma), con la probabilidad de que alcance la ficha.

Uso:
    modelo = ajustar_tobit(interlub)
    tabla = modificaciones(modelo, base, ficha=ficha)   # base: fila del catálogo; ficha: fila de fichas_pdf
    tabla, recomendado = ordenar(tabla)
"""

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import optimize, stats

PROB_SEGURA = 0.8  # probabilidad de alcanzar la ficha desde la que un cambio "cumple" (abajo de 0.5, "no llega")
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


class Modelo:
    """Lo que necesitan las predicciones de cualquier ajuste (OLS o Tobit): coeficientes, su covarianza (robusta),
    sigma (la variación entre grasas que el modelo no explica) y cuántas grasas lo respaldan."""

    def __init__(self, metodo, params, cov, sigma, nobs, censurados, cov_clasica=None, errores="robustos"):
        self.metodo, self.params, self.cov, self.sigma = metodo, params, cov, float(sigma)
        self.nobs, self.censurados, self.errores = int(nobs), int(censurados), errores
        self.cov_clasica = cov if cov_clasica is None else cov_clasica

    @property
    def bse(self):
        return pd.Series(np.sqrt(np.diag(self.cov)), index=self.params.index)

    def predict(self, X):
        return pd.Series(np.asarray(X, float) @ self.params.to_numpy(), index=getattr(X, "index", None))

    def __repr__(self):
        return f"Modelo({self.metodo}, n={self.nobs}, censurados={self.censurados}, sigma={self.sigma:.1f})"


def _como_modelo(m):
    """Acepta un Modelo o un resultado OLS de statsmodels (lo envuelve con errores robustos HC3)."""
    if isinstance(m, Modelo):
        return m
    def tabla(c):
        return pd.DataFrame(np.asarray(c), index=m.params.index, columns=m.params.index)

    return Modelo("ols", m.params, tabla(m.cov_HC3), np.sqrt(m.scale), m.nobs, (m.model.endog >= TOPE).sum(),
                  cov_clasica=tabla(m.cov_params()))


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


def ajustar_tobit(interlub, bootstrap=0, semilla=0):
    """Tobit del punto de gota (las grasas en el tope cuentan como "304 o más"). Es el que usan las predicciones.
    bootstrap > 0: la covarianza de los coeficientes sale de ese número de remuestreos en vez de la fórmula robusta.
    Conviene cuando una categoría está casi toda en el tope (bentonita): la fórmula subestima su incertidumbre."""
    g = datos(interlub)
    m = _ajustar_tobit(g)
    if bootstrap:
        boot = _remuestrear(g, _ajustar_tobit, bootstrap, semilla)
        m.cov, m.errores = boot.cov().loc[m.params.index, m.params.index], f"bootstrap ({len(boot)} remuestreos)"
    return m


def _ajustar_tobit(g):
    niveles_ = {v: sorted(set(g[v]) - {REF[v]}) for v in REF}
    X = matriz(g, niveles_)
    b, ls, robusta, clasica = _tobit(X, g["gota"])
    nombres = X.columns
    return Modelo("tobit", pd.Series(b, index=nombres),
                  pd.DataFrame(robusta[:-1, :-1], index=nombres, columns=nombres), np.exp(ls), len(g),
                  g["censurado"].sum(), cov_clasica=pd.DataFrame(clasica[:-1, :-1], index=nombres, columns=nombres))


def predecir(modelo, g):
    """Punto de gota que predice el modelo para un DataFrame con espesante, aceite_base, nlgi y log_visc
    (en el Tobit es el valor sin el tope: puede pasar de 304)."""
    nv = {v: o[1:] for v, o in niveles(modelo).items()}
    return modelo.predict(matriz(g, nv))


def validar(interlub, k=5, semilla=42, metodo="ols"):
    """Validación cruzada en k partes: error del modelo (metodo "ols" o "tobit") contra predecir siempre el
    promedio (la línea base). Las predicciones se recortan al tope de medición, como se leería el resultado."""
    from sklearn.model_selection import KFold

    g = datos(interlub)
    ajuste = _ajustar if metodo == "ols" else _ajustar_tobit
    filas = []
    for i, (tr, te) in enumerate(KFold(k, shuffle=True, random_state=semilla).split(g), 1):
        m = ajuste(g.iloc[tr])
        real = g["gota"].iloc[te]
        pred = predecir(m, g.iloc[te]).clip(upper=TOPE).to_numpy()
        prom = g["gota"].iloc[tr].mean()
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


def errores_bootstrap(interlub, n=300, semilla=0, metodo="tobit"):
    """Errores estándar de los coeficientes de tres formas: clásicos (suponen residuos normales), robustos
    (sándwich, los que usan las predicciones) y por bootstrap (se reajusta el modelo con `n` remuestreos de las
    grasas). Si robusto y bootstrap se parecen, los intervalos de la página son confiables."""
    g = datos(interlub)
    ajuste = _ajustar if metodo == "ols" else _ajustar_tobit
    m = _como_modelo(ajuste(g))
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
    """Qué cambiarle a la grasa base para llegar al punto de gota que pide la ficha, según el modelo.

    base: fila del catálogo (DATOS_TEC_clean) de la grasa Interlub de partida.
    ficha: fila de la ficha de la competencia (opcional). Si trae NLGI o viscosidad del aceite base, el primer
        escenario ajusta la base a esos valores (son requisitos de la ficha, no opciones), y los demás escenarios
        parten de ahí. Si trae punto de gota, es el objetivo.
    objetivo: punto de gota a alcanzar (°C); tiene prioridad sobre el de la ficha.

    modelo: Modelo (ajustar_tobit, recomendado) o resultado OLS de `ajustar`.

    Devuelve una fila por escenario con:
    - cambio (texto) y efecto estimado sobre el punto de gota (°C) con su intervalo de confianza (ic_*: dónde está
      el efecto promedio, con errores robustos);
    - esperado_c: punto de gota medido de la base + efecto, recortado al tope; pi_*: intervalo de predicción de la
      grasa nueva (además suma sigma, lo que varían entre sí grasas con la misma receta);
    - prob_cumple: probabilidad de que la grasa nueva alcance el objetivo; cumple (≥ 0.5) y cumple_seguro
      (≥ PROB_SEGURA). Si el objetivo pasa del tope de medición quedan en None: el catálogo no puede confirmarlo;
    - se_aleja_de_la_ficha: cambia el espesante o el aceite base a uno distinto del que usa la ficha.
    Vacía si la base no es una grasa o el modelo no conoce su espesante o aceite base.
    """
    modelo = _como_modelo(modelo)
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
    hay_medido = pd.notna(b.get("gota"))
    medido = float(b["gota"]) if hay_medido else float(x_base @ modelo.params.to_numpy())
    beta, cov = modelo.params.to_numpy(), modelo.cov.to_numpy()
    z = stats.norm.ppf(1 - (1 - nivel) / 2)
    # arriba del tope el catálogo no distingue valores: ni el modelo ni los datos pueden confirmar el objetivo
    verificable = objetivo is not None and objetivo <= TOPE
    filas = []
    for texto, e, a in escenarios:
        cambio = texto if texto == inicio or not ajustes else f"{texto} + ajustar a la ficha"
        contraste = _x(modelo, _fila(e, a, nlgi, visc)) - x_base
        efecto = float(contraste @ beta)
        ee = float(np.sqrt(contraste @ cov @ contraste))
        lo, hi = efecto - z * ee, efecto + z * ee
        esperado = medido + efecto
        # la grasa nueva no es "la grasa promedio" con esa receta: varía como varían entre sí las del catálogo.
        # Sin ningún cambio sobre una base medida no hay nada que predecir.
        ruido = modelo.sigma if (np.any(contraste != 0) or not hay_medido) else 0.0
        ee_pred = float(np.hypot(ee, ruido))
        if not verificable:
            prob = None
        elif ee_pred == 0:
            prob = float(esperado >= objetivo)
        else:
            prob = float(stats.norm.sf((objetivo - esperado) / ee_pred))
        # cambiar el espesante o el aceite base a uno distinto del de la ficha obliga a limpiar el equipo del
        # cliente o probar compatibilidad: se marca para preferir los cambios que no lo hacen
        aleja = any(pd.notna(f.get(c)) and v != b[c] and v != f[c]
                    for c, v in (("espesante", e), ("aceite_base", a)))
        filas.append({"cambio": cambio, "efecto_c": efecto, "ic_bajo_c": lo, "ic_alto_c": hi,
                      "esperado_c": min(esperado, TOPE), "en_tope": esperado >= TOPE,
                      "pi_bajo_c": min(esperado - z * ee_pred, TOPE), "pi_alto_c": min(esperado + z * ee_pred, TOPE),
                      "prob_cumple": prob,
                      "cumple": None if prob is None else prob >= 0.5,
                      "cumple_seguro": None if prob is None else prob >= PROB_SEGURA,
                      "se_aleja_de_la_ficha": aleja})
    tabla = pd.DataFrame(filas)
    tabla.attrs.update(objetivo=objetivo, medido_base=medido, base_en_tope=medido >= TOPE,
                       objetivo_sobre_tope=objetivo is not None and objetivo > TOPE, metodo=modelo.metodo,
                       sigma=modelo.sigma, nobs=modelo.nobs, censurados=modelo.censurados)
    return tabla


def ordenar(tabla):
    """Primera fila (la base ajustada a la ficha) fija y el resto de mejor a peor opción, más el cambio recomendado
    (None si ninguno alcanza el objetivo o no hay objetivo verificable).

    Orden: alcanza con probabilidad ≥ PROB_SEGURA > probable (≥ 0.5) > no alcanza; luego, los que no cambian el
    espesante o el aceite base de la ficha (no obligan a limpiar el equipo del cliente); luego la estimación más
    precisa (intervalo más angosto: la que más grasas del catálogo respaldan) y, a igualdad, la más probable. No se
    elige por la probabilidad primero porque los efectos más grandes suelen ser los peor medidos (bentonita: casi
    todas sus grasas están en el tope). Sin objetivo, de mayor a menor efecto.
    """
    if tabla.empty:
        return tabla, None
    resto = tabla.iloc[1:].assign(_ancho=lambda t: t["ic_alto_c"] - t["ic_bajo_c"])
    verificable = tabla.attrs["objetivo"] is not None and not tabla.attrs["objetivo_sobre_tope"]
    if verificable:
        resto = resto.sort_values(["cumple_seguro", "cumple", "se_aleja_de_la_ficha", "_ancho", "prob_cumple"],
                                  ascending=[False, False, True, True, False])
    else:
        resto = resto.sort_values("efecto_c", ascending=False)
    ordenada = pd.concat([tabla.iloc[:1], resto.drop(columns="_ancho")]).reset_index(drop=True)
    ordenada.attrs = dict(tabla.attrs)
    recomendado = None
    if verificable and not tabla.iloc[0]["cumple"]:
        recomendado = next((r for _, r in ordenada.iloc[1:].iterrows() if r["cumple"]), None)
    return ordenada, recomendado
