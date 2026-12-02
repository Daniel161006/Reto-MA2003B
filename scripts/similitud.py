"""Similitud coseno entre la ficha de la competencia y los productos Interlub, sobre sus propiedades técnicas.

Cada producto se vuelve un vector:
- Propiedades numéricas (NUMERICAS), estandarizadas con la media y la desviación del catálogo de su familia
  (grasa o aceite), para que °C, cSt, kgf y mm pesen lo mismo. Las viscosidades van en logaritmo porque los grados
  ISO VG crecen en proporción.
- Espesante y aceite base como indicadoras: 1 si el producto tiene el mismo que la ficha.

Solo entran las propiedades que trae la ficha. Si a un producto Interlub le falta una, vale 0 (el promedio del
catálogo): no suma ni resta. La similitud es

    coseno(ficha, producto) = (ficha · producto) / (‖ficha‖ ‖producto‖),   entre -1 y 1.

El coseno mide si los dos vectores apuntan hacia el mismo lado, no si están cerca: un producto "igual pero más
extremo" (p. ej. viscosidad 2800 contra 460) puede dar casi 1. Por eso el recomendador no lo usa solo: lo combina con
el parecido técnico, que sí mide la cercanía con tolerancias (ver recomendador.ALFA_COSENO y notebooks/05_coseno.ipynb).

Uso:
    s = coseno(ficha, candidatos, interlub)            # Series alineada con candidatos
    tabla = evaluar(interlub, fichas, alfas=[0, .25, 1])   # para elegir el peso del coseno
"""

import numpy as np
import pandas as pd

NUMERICAS = [
    "grado_nlgi_por_penetracion",
    "viscosidad_del_aceite_base_a_40c_cst",
    "viscosidad_a_40c_cst",
    "temperatura_de_servicio_c_max",
    "punto_de_gota_c",
    "punto_de_soldadura_cuatro_bolas_kgf",
    "desgaste_cuatro_bolas_mm",
    "carga_timken_ok_lb",
    "punto_de_flama_c",
    "indice_de_viscosidad",
]
LOGARITMO = {"viscosidad_del_aceite_base_a_40c_cst", "viscosidad_a_40c_cst"}
CATEGORICAS = ["espesante", "aceite_base"]


def _transformar(df):
    x = df.reindex(columns=NUMERICAS)
    try:
        x = x.astype(float)
    except (TypeError, ValueError):  # algún texto suelto en una columna numérica
        x = x.apply(pd.to_numeric, errors="coerce").astype(float)
    for c in LOGARITMO:
        v = x[c].to_numpy()
        x[c] = np.log(np.where(v > 0, v, np.nan))
    return x


def vectores(ficha, candidatos, interlub):
    """El vector de la ficha (Series) y el de cada candidato (DataFrame, una fila por candidato), con las mismas
    columnas: las propiedades numéricas que trae la ficha (estandarizadas) y una indicadora por cada categórica
    que trae la ficha."""
    fam = ficha.get("familia")
    ref = interlub[interlub["familia"] == fam] if pd.notna(fam) and (interlub["familia"] == fam).any() else interlub
    t = _transformar(ref)
    media, desv = t.mean(), t.std()
    f = (_transformar(ficha.to_frame().T).iloc[0] - media) / desv
    dims = [c for c in NUMERICAS if pd.notna(f[c]) and pd.notna(desv[c]) and desv[c] > 0]
    v_ficha = f[dims].astype(float)
    m = ((_transformar(candidatos)[dims] - media[dims]) / desv[dims]).fillna(0.0)
    for c in CATEGORICAS:
        if pd.notna(ficha.get(c)) and c in candidatos:
            v_ficha[c] = 1.0
            m[c] = (candidatos[c] == ficha[c]).astype(float)
    return v_ficha, m


def coseno(ficha, candidatos, interlub):
    """Similitud coseno (-1 a 1) entre la ficha y cada candidato. 0 si alguno de los dos vectores es nulo
    (la ficha no trae ninguna propiedad comparable o el producto no tiene ninguna)."""
    v, m = vectores(ficha, candidatos, interlub)
    if v.empty:
        return pd.Series(0.0, index=candidatos.index)
    norma = np.linalg.norm(m.to_numpy(), axis=1) * np.linalg.norm(v.to_numpy())
    producto = m.to_numpy() @ v.to_numpy()
    return pd.Series(np.divide(producto, norma, out=np.zeros_like(producto), where=norma > 0), index=candidatos.index)


# ---------------------------------------------------------------- evaluación (para elegir el peso del coseno)

def respeta_criticas(ficha, producto):
    """True si el producto no se aleja de la ficha en lo que un sustituto no puede fallar: menos de un grado NLGI
    y, en viscosidad, a lo más un grado ISO VG (razón ≤ 1.5)."""
    a, b = ficha.get("grado_nlgi_por_penetracion"), producto.get("grado_nlgi_por_penetracion")
    if pd.notna(a) and pd.notna(b) and abs(a - b) >= 1:
        return False
    for c in LOGARITMO:
        a, b = ficha.get(c), producto.get(c)
        if pd.notna(a) and pd.notna(b) and a > 0 and b > 0 and max(a, b) / min(a, b) > 1.5:
            return False
    return True


def _puntajes(ficha, interlub):
    """Parecido técnico y coseno de todos los candidatos que pasan los filtros (una sola corrida del recomendador)."""
    import recomendador as R

    recs, _ = R.recomendar(ficha, interlub, k=len(interlub), alfa=0.0)
    return recs[["codigoproducto", "tecnico", "coseno"]] if not recs.empty else recs


def _top(p, alfa, k):
    puntaje = (1 - alfa) * p["tecnico"] + alfa * p["coseno"].clip(lower=0)
    return list(p.loc[puntaje.sort_values(ascending=False, kind="stable").index[:k], "codigoproducto"])


def evaluar(interlub, fichas, alfas, n=100, faltante=0.3, repeticiones=2, semilla=0):
    """Compara pesos del coseno (alfa) con dos pruebas, una fila por alfa:

    - Datos faltantes: se toma un producto Interlub, se le borra `faltante` de sus datos y se usa como ficha. Un
      buen recomendador lo encuentra (sale_primero, en_top3). Es la situación de las fichas en PDF, que casi nunca
      traen todo.
    - Fichas reales (`fichas`, de fichas_pdf.normalizar): qué parte de los primeros lugares respeta NLGI y viscosidad
      (respeta_criticas). Vigila que el coseno no elija productos "parecidos en dirección" pero lejanos.
    """
    rng = np.random.default_rng(semilla)
    idx = interlub.index.to_numpy()
    if len(idx) > n:
        idx = rng.choice(idx, n, replace=False)
    columnas = [c for c in [*NUMERICAS, *CATEGORICAS] if c in interlub]

    variantes = []
    for i in idx:
        original = interlub.loc[i]
        con_dato = [c for c in columnas if pd.notna(original[c])]
        if len(con_dato) < 4:
            continue
        for _ in range(repeticiones):
            v = original.copy()
            v[list(rng.choice(con_dato, round(len(con_dato) * faltante), replace=False))] = np.nan
            variantes.append((original["codigoproducto"], _puntajes(v, interlub)))
    reales = [(f, _puntajes(f, interlub)) for _, f in fichas.iterrows()]
    por_codigo = interlub.set_index("codigoproducto")

    filas = []
    for alfa in alfas:
        tops = [(cod, _top(p, alfa, 3)) for cod, p in variantes if not p.empty]
        primeros = [_top(p, alfa, 1) for _, p in reales if not p.empty]
        ok = [respeta_criticas(f, por_codigo.loc[t[0]]) for (f, p), t in
              zip([r for r in reales if not r[1].empty], primeros)]
        filas.append({"alfa": alfa, "intentos": len(tops),
                      "sale_primero": np.mean([t[:1] == [c] for c, t in tops]),
                      "en_top3": np.mean([c in t for c, t in tops]),
                      "fichas_reales": len(ok), "primero_respeta_criticas": np.mean(ok)})
    return pd.DataFrame(filas)
