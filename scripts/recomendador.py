"""Recomendador v1.2: dada la ficha de un producto (una fila de fichas_pdf.normalizar), sugiere los productos
Interlub que mejor encajan y explica por qué.

Capas:
1. Filtros (descartan): misma familia (si la ficha no la dice, fichas_pdf la deduce); la temperatura máxima de
   servicio de Interlub llega a la de la ficha (tolerancia de 5 °C); si la ficha es grado alimenticio (NSF/H1),
   solo productos con registro NSF. La temperatura mínima no filtra (con una ficha de −40 °C dejaría muy pocos
   candidatos), pero puntúa: ver 2.
2. Parecido técnico (ordena): cada propiedad que tienen ambos productos aporta una similitud entre 0 y 1 con
   tolerancias técnicas (ver COMPARACIONES); la temperatura máxima también suma. La temperatura mínima es una
   propiedad más de COMPARACIONES: dice hasta dónde la grasa sigue bombeable y deja arrancar el equipo en frío. Espesante y aceite base suman si
   coinciden. Los datos faltantes no castigan, pero un producto comparado en pocas propiedades pesa menos
   (cobertura).
3. Propiedades críticas (NLGI, viscosidad, temperatura máxima): además de promediarse, multiplican el puntaje por
   (0.5 + 0.5 × similitud), para que un ✗ en una de ellas no se compense con ✓ en todo lo demás.
   técnico = parecido × √cobertura × factor_critico
4. Similitud coseno (similitud.py): las propiedades de la ficha y de cada producto como vectores estandarizados;
   coseno = qué tanto apuntan hacia el mismo lado. Ayuda cuando la ficha trae pocos datos, pero sola no mide
   cercanía (un producto "igual pero más extremo" también da casi 1), así que se mezcla con el técnico:
   puntaje = (1 − ALFA_COSENO) × técnico + ALFA_COSENO × max(coseno, 0)
   El peso se eligió comparando varios valores (similitud.evaluar, notebooks/05_coseno.ipynb).
4b. Texto (opcional): similitud de embeddings, informativa. Con peso_texto=0 (default) no cambia el orden,
   porque las fichas en texto se parecen demasiado entre sí para distinguir productos.

5. Advertencias (no cambian el puntaje): si cambia el espesante o el aceite base, avisa que hay que limpiar o
   probar la compatibilidad antes de mezclar.
6. Producto nuevo (propuesta_nuevo): si ningún producto Interlub es sustituto directo, arma la especificación
   de un producto a desarrollar: requisitos de la ficha, el producto Interlub más cercano como base, qué hay que
   cambiarle y qué muestra el catálogo sobre cómo lograrlo. No inventa formulaciones: solo usa la ficha y el
   catálogo.

Las tolerancias son criterio técnico propuesto por el equipo: validarlas con Interlub.

Uso:
    recs, avisos = recomendar(ficha, interlub, k=5)
    if necesita_nuevo(recs):
        propuesta = propuesta_nuevo(ficha, interlub, recs)
"""

import re

import fichas_pdf as F
import numpy as np
import pandas as pd
import similitud as S

# Temperatura máxima: filtra y puntúa. La vida de una grasa/aceite se reduce a la mitad por cada ~10 °C de más
# (oxidación). La mínima (arranque y bombeo en frío) puntúa como las demás propiedades, en COMPARACIONES.
TOL_TEMP_ARRIBA = 5  # °C: el filtro acepta productos a los que les falte hasta esto en el límite superior
MITAD_VIDA_C = 10  # °C faltantes arriba con los que la similitud baja a la mitad (0.5 ** (falta / 10))
PESO_TEMPERATURA = 1.5
# properties a substitute cannot get wrong: each multiplies the score by (PISO_CRITICO + (1 - PISO_CRITICO) × sim),
# i.e. ✓ ≈ ×1, ~ ≈ ×0.75, ✗ = ×0.5. Temperature is critical too (see recomendar).
CRITICAS = {"nlgi", "viscosidad_del_aceite_base_a_40c_cst", "viscosidad_a_40c_cst"}
PISO_CRITICO = 0.5
PASO_ISO_VG = 1.5  # razón entre grados ISO VG consecutivos (32, 46, 68, 100, 150, 220, 320, 460, 680...)
ALFA_COSENO = 0.2  # peso del coseno en el puntaje (0 = solo técnico, 1 = solo coseno); ver similitud.evaluar

# propiedad: (peso, tipo de comparación, tolerancia)
#   "nlgi":       0.5 grados de diferencia ~, 1 grado ✗
#   "viscosidad": ±10 % = mismo grado ISO ✓; un grado ISO de diferencia ~; dos o más ✗
#   "mayor_abs":  propiedad de desempeño en °C; si Interlub es igual o mayor ✓; si es menor, la similitud
#                 baja linealmente y llega a 0 cuando le faltan `tolerancia` °C
#   "mayor_rel":  igual pero relativa (0.4 = le falta un 40 %)
#   "menor_rel":  propiedad donde menos es mejor (desgaste); castiga si Interlub es mayor
#   "menor_abs":  en °C, donde menos es mejor (temperatura mínima): si Interlub llega igual de abajo o más ✓; si
#                 se queda arriba, baja linealmente y llega a 0 cuando le faltan `tolerancia` °C (4 °C ✓, 10 °C ~)
COMPARACIONES = {
    "nlgi": (2.0, "nlgi", None),
    "viscosidad_del_aceite_base_a_40c_cst": (1.5, "viscosidad", None),
    "viscosidad_a_40c_cst": (2.0, "viscosidad", None),
    "temperatura_de_servicio_c_min": (1.0, "menor_abs", 20),
    "indice_de_viscosidad": (0.5, "mayor_rel", 0.3),
    "punto_de_gota_c": (1.0, "mayor_abs", 20),  # 10 °C por debajo -> ~
    "punto_de_flama_c": (0.5, "mayor_abs", 40),
    "punto_de_soldadura_cuatro_bolas_kgf": (
        1.0,
        "mayor_rel",
        0.4,
    ),  # un escalón (620 -> 500) -> ~
    "desgaste_cuatro_bolas_mm": (0.5, "menor_rel", 0.5),
    "carga_timken_ok_lb": (0.5, "mayor_rel", 0.4),
}
CATEGORICAS = {"espesante": 1.5, "aceite_base": 1.0}

ETIQUETAS = {
    "nlgi": "NLGI",
    "viscosidad_del_aceite_base_a_40c_cst": "visc. aceite base",
    "viscosidad_a_40c_cst": "visc. 40 °C",
    "temperatura_de_servicio_c_min": "temperatura mín.",
    "indice_de_viscosidad": "índice visc.",
    "punto_de_gota_c": "punto de gota",
    "punto_de_flama_c": "punto de flama",
    "punto_de_soldadura_cuatro_bolas_kgf": "soldadura 4 bolas",
    "desgaste_cuatro_bolas_mm": "desgaste 4 bolas",
    "carga_timken_ok_lb": "Timken",
    "espesante": "espesante",
    "aceite_base": "aceite base",
}


def _con_nlgi(df):
    """NLGI from penetration (tells 00/000 apart), else the declared grade."""
    df = df.reindex(
        columns=df.columns.union(
            ["grado_nlgi_por_penetracion", "grado_nlgi_consistencia"], sort=False
        )
    )
    df["nlgi"] = df["grado_nlgi_por_penetracion"].fillna(df["grado_nlgi_consistencia"])
    return df


def _fmt(x):
    return f"{x:g}" if isinstance(x, (int, float, np.floating)) else str(x)


def _marca(s):
    return "✓" if s >= 0.8 else ("~" if s >= 0.4 else "✗")


def _similitud(tipo, a, b, tol):
    """Similarity in [0, 1] between the ficha value `a` (float) and the Interlub values `b` (Series)."""
    if tipo == "nlgi":
        sim = 1 - 0.7 * (b - a).abs()
    elif tipo == "viscosidad":
        razon = np.maximum(b, a) / np.minimum(b, a)
        pasos = np.log(razon) / np.log(PASO_ISO_VG)
        sim = (1 - 0.5 * pasos).where(razon > 1.1, 1.0)
    elif tipo == "mayor_abs":
        sim = 1 - (a - b).clip(lower=0) / tol
    elif tipo == "mayor_rel":
        sim = 1 - ((a - b) / abs(a)).clip(lower=0) / tol
    elif tipo == "menor_rel":
        sim = 1 - ((b - a) / abs(a)).clip(lower=0) / tol
    elif tipo == "menor_abs":
        sim = 1 - (b - a).clip(lower=0) / tol
    else:
        raise ValueError(tipo)
    return sim.clip(0, 1)


def _filtrar(f, cand):
    avisos = []
    if pd.notna(f.get("familia")):
        cand = cand[cand["familia"] == f["familia"]]
        if pd.notna(f.get("familia_deducida")):
            avisos.append(f"La ficha no decía si es grasa o aceite: se tomó como {f['familia']} porque "
                          f"{f['familia_deducida']}.")
    else:
        avisos.append("No se sabe si la ficha es de grasa o de aceite: se comparó contra todo el catálogo.")

    tmax = f.get("temperatura_de_servicio_c_max")
    if pd.isna(tmax):
        avisos.append(
            "La ficha no tiene temperatura máxima de servicio: no se filtró por temperatura."
        )
    else:
        sin_dato = cand["temperatura_de_servicio_c_max"].isna()
        cubre = cand["temperatura_de_servicio_c_max"] >= tmax - TOL_TEMP_ARRIBA
        if sin_dato.any():
            avisos.append(
                f"{sin_dato.sum()} productos Interlub sin temperatura de servicio se conservaron."
            )
        cand = cand[cubre | sin_dato]

    nsf = f.get("tiene_registro_nsf")
    if pd.notna(nsf) and bool(nsf):
        cand = cand[cand["tiene_registro_nsf"].astype(bool)]
        avisos.append(
            "La ficha es grado alimenticio: solo se consideran productos con registro NSF."
        )

    avisos.append(f"Quedan {len(cand)} candidatos después de los filtros.")
    return cand, avisos


def _advertencias(f, prod):
    """Avisos que no cambian el puntaje pero hay que leer antes de cambiar de producto.
    No se usa una tabla fija de compatibilidad: las tablas publicadas se contradicen entre sí y dependen de la
    formulación, así que solo se avisa cuando cambia el espesante o el aceite base."""
    avisos = []
    for col, nombre in [("espesante", "espesante"), ("aceite_base", "aceite base")]:
        a, b = f.get(col), prod.get(col)
        if pd.notna(a) and pd.notna(b) and a != b:
            avisos.append(f"Cambia el {nombre} ({a} → {b}).")
    if avisos:
        avisos.append("Si el equipo ya tiene otra grasa/aceite, hay que limpiar o purgar, o probar la compatibilidad.")
    return avisos


def _temperatura(f, cand):
    """Similarity of the maximum service temperature (1 = reaches the ficha's) and the reason text per product.
    The minimum is scored with the other properties (COMPARACIONES, "menor_abs")."""
    fhi = f.get("temperatura_de_servicio_c_max")
    hi = cand["temperatura_de_servicio_c_max"]
    falta = (fhi - hi).clip(lower=0) if pd.notna(fhi) else hi * 0
    sim = 0.5 ** (falta / MITAD_VIDA_C)  # 5 °C -> 0.71, 10 °C -> 0.5, 20 °C -> 0.25

    razones, detalle = {}, {}
    for i in cand.index:
        if pd.isna(hi[i]):
            razones[i] = "temperatura máx.: sin dato en Interlub"
            detalle[i] = None
            continue
        if pd.isna(fhi):
            razones[i] = f"temperatura máx. Interlub {_fmt(hi[i])} °C"
            detalle[i] = None
            continue
        nota = f"le faltan {_fmt(falta[i])} °C" if falta[i] > 0 else ""
        razones[i] = f"temperatura máx. {_fmt(hi[i])} vs {_fmt(fhi)} °C {_marca(sim[i])}" + (f" ({nota})" if nota else "")
        detalle[i] = {"propiedad": "temperatura máxima", "ficha": f"{_fmt(fhi)} °C", "interlub": f"{_fmt(hi[i])} °C",
                      "marca": _marca(sim[i]), "nota": nota}
    return sim, razones, detalle


def recomendar(ficha, interlub, k=5, sim_texto=None, peso_texto=0.0, alfa=None):
    """ficha: Series (one row of fichas_pdf.normalizar). interlub: DataFrame of DATOS_TEC_clean.csv.
    alfa: weight of the cosine similarity in the score (default ALFA_COSENO).
    sim_texto: optional Series (index = interlub.index) with text similarity; shown as a column and
    mixed into the score with weight peso_texto (0 by default).
    Returns (DataFrame of the top k with score and reasons, list of warnings)."""
    alfa = ALFA_COSENO if alfa is None else alfa
    f = _con_nlgi(ficha.to_frame().T).iloc[0]
    catalogo = _con_nlgi(interlub)
    cand, avisos = _filtrar(f, catalogo)
    if cand.empty:
        return pd.DataFrame(), avisos

    num = pd.Series(0.0, index=cand.index)  # weighted sum of similarities
    den = pd.Series(0.0, index=cand.index)  # weight of the properties actually compared
    posible = 0.0  # weight of every property the ficha has
    razones = {i: [] for i in cand.index}
    detalle = {i: [] for i in cand.index}  # the same reasons, structured (for the web page)
    factor = pd.Series(1.0, index=cand.index)  # product of the critical penalties

    def critica(sim):
        """Multiply the score by the critical penalty; missing values (NaN) do not penalize."""
        factor.update(factor * (PISO_CRITICO + (1 - PISO_CRITICO) * sim.dropna()))

    # maximum temperature: also a score, not only a filter (reaching it beats reaching it "almost")
    sim_t, razon_t, det_t = _temperatura(f, cand)
    if pd.notna(f.get("temperatura_de_servicio_c_max")):
        posible += PESO_TEMPERATURA
        hay = sim_t.notna()
        num[hay] += PESO_TEMPERATURA * sim_t[hay]
        den[hay] += PESO_TEMPERATURA
        critica(sim_t)

    for col, (peso, tipo_cmp, tol) in COMPARACIONES.items():
        a = f.get(col)
        if pd.isna(a) or col not in cand:
            continue
        a = float(a)
        posible += peso
        b = cand[col]
        sim = _similitud(tipo_cmp, a, b, tol)
        # ">"/"<" in the ficha (e.g. "punto de gota > 300") means at least / at most that value
        tipo = f.get(col + "_tipo")
        if tipo == ">":
            sim = sim.where(b < a, 1.0)
        elif tipo == "<":
            sim = sim.where(b > a, 1.0)
        hay = b.notna()
        num[hay] += peso * sim[hay]
        den[hay] += peso
        if col in CRITICAS:
            critica(sim)
        signo = tipo if tipo in (">", "<", "~") else ""
        for i in cand.index[hay]:
            razones[i].append(
                f"{ETIQUETAS[col]} {signo}{_fmt(a)} vs {_fmt(b[i])} {_marca(sim[i])}"
            )
            detalle[i].append({"propiedad": ETIQUETAS[col], "ficha": f"{signo}{_fmt(a)}",
                               "interlub": _fmt(b[i]), "marca": _marca(sim[i]), "nota": ""})

    vocab_espesante = {v for _, v in F.ESPESANTES}
    for col, peso in CATEGORICAS.items():
        a = f.get(col)
        if pd.isna(a):
            continue
        if col == "espesante" and a not in vocab_espesante:
            avisos.append(
                f"Espesante '{a}' no existe en Interlub: no se usa para comparar."
            )
            continue
        posible += peso
        hay = cand[col].notna()
        igual = (cand[col] == a).astype(float)
        num[hay] += peso * igual[hay]
        den[hay] += peso
        for i in cand.index[hay]:
            razones[i].append(
                f"{ETIQUETAS[col]} " + ("✓" if igual[i] else f"✗ ({cand.at[i, col]})")
            )
            detalle[i].append({"propiedad": ETIQUETAS[col], "ficha": str(a), "interlub": str(cand.at[i, col]),
                               "marca": "✓" if igual[i] else "✗", "nota": ""})

    media = (num / den).fillna(0.0)
    cobertura = (den / posible) if posible else den * 0
    tecnico = media * np.sqrt(cobertura) * factor
    cos = S.coseno(f, cand, catalogo)
    puntaje = (1 - alfa) * tecnico + alfa * cos.clip(lower=0)
    if sim_texto is not None:
        puntaje = (1 - peso_texto) * puntaje + peso_texto * sim_texto.loc[cand.index]

    advertencias = {i: _advertencias(f, cand.loc[i]) for i in cand.index}

    out = pd.DataFrame(
        {
            "codigoproducto": cand["codigoproducto"],
            "puntaje": puntaje.round(3),
            "tecnico": tecnico.round(3),
            "coseno": cos.round(3),
            "parecido_tecnico": media.round(3),
            "cobertura": cobertura.round(2),
            "factor_critico": factor.round(2),
            "por_que": [" · ".join([razon_t[i], *razones[i]]) for i in cand.index],
            "advertencias": [" ".join(advertencias[i]) for i in cand.index],
            "detalle": [[d for d in [det_t[i], *detalle[i]] if d] for i in cand.index],
        }
    )
    if sim_texto is not None:
        out.insert(2, "sim_texto", sim_texto.loc[cand.index].round(3))
    return out.sort_values("puntaje", ascending=False).head(k), avisos


def similitud_texto(ficha, interlub, modelo, emb_interlub):
    """Cosine similarity between the ficha's text template and every Interlub product's template.
    emb_interlub: rows aligned with interlub (embeddings.npz -> interlub_ficha)."""
    texto = F.texto_ficha(ficha.to_frame().T).iloc[0]
    q = modelo.encode([texto], normalize_embeddings=True)[0]
    return pd.Series(emb_interlub @ q, index=interlub.index)


def comparar(ficha, interlub, recs):
    """Side-by-side table: the ficha vs each recommended product, on the columns the recommender uses."""
    cols = [
        "familia",
        "espesante",
        "aceite_base",
        "nlgi",
        "temperatura_de_servicio_c_min",
        "temperatura_de_servicio_c_max",
        *[c for c in COMPARACIONES if c not in ("nlgi", "temperatura_de_servicio_c_min")],
        "tiene_registro_nsf",
    ]
    f = _con_nlgi(ficha.to_frame().T).iloc[0]
    top = _con_nlgi(interlub.loc[recs.index])
    tabla = pd.concat(
        [
            # a PDF only has the columns its sheet reports: missing ones show as empty
            f.reindex(cols).rename(f.get("nombre_producto", "ficha")),
            top.set_index("codigoproducto").reindex(columns=cols).T,
        ],
        axis=1,
    )
    return tabla.loc[tabla.notna().any(axis=1)]


# ---------------------------------------------------------------------------------------------- propiedad por propiedad

CUMPLE = 0.8  # similitud desde la que una propiedad cuenta como ✓ (la misma frontera que _marca)
NOMBRES = {
    "nlgi": ("Grado NLGI", ""), "viscosidad_del_aceite_base_a_40c_cst": ("Visc. aceite base a 40 °C", "cSt"),
    "viscosidad_a_40c_cst": ("Viscosidad a 40 °C", "cSt"), "temperatura_de_servicio_c_min": ("Temp. mínima", "°C"),
    "indice_de_viscosidad": ("Índice de viscosidad", ""),
    "punto_de_gota_c": ("Punto de gota", "°C"), "punto_de_flama_c": ("Punto de flama", "°C"),
    "punto_de_soldadura_cuatro_bolas_kgf": ("4 bolas, soldadura", "kgf"),
    "desgaste_cuatro_bolas_mm": ("4 bolas, desgaste", "mm"), "carga_timken_ok_lb": ("Timken OK", "lb"),
}


def _num(x, unidad=""):
    """Número con signo menos tipográfico y su unidad: '−20 °C', '220 cSt'."""
    return (_fmt(x).replace("-", "−") + (f" {unidad}" if unidad else "")).strip()


def _dif(a, b, relativa, unidad=""):
    d = (b - a) / abs(a) * 100 if relativa and a else b - a
    if abs(d) < 0.05:
        return "0 %" if relativa else "0"
    txt = f"{d:+.1f}".rstrip("0").rstrip(".") if relativa else f"{d:+g}"
    return txt.replace("-", "−") + (" %" if relativa else (f" {unidad}" if unidad else ""))


def _estado(sim):
    return "ok" if sim >= CUMPLE else ("cerca" if sim >= 0.4 else "no")


def _banda(tipo_cmp, a, tol, tipo):
    """Rango del valor Interlub con el que la propiedad sale ✓ (None = sin límite de ese lado)."""
    if (tipo == ">" and tipo_cmp.startswith("menor")) or (tipo == "<" and tipo_cmp.startswith("mayor")):
        return [None, None]  # con ese signo en la ficha cualquier valor cumple
    falta = 1 - CUMPLE
    if tipo_cmp == "nlgi":
        return [a - falta / 0.7, a + falta / 0.7]
    if tipo_cmp == "viscosidad":
        r = PASO_ISO_VG ** (falta / 0.5)
        return [a / r, a * r]
    if tipo_cmp == "mayor_abs":
        return [a - falta * tol, None]
    if tipo_cmp == "mayor_rel":
        return [a - falta * tol * abs(a), None]
    if tipo_cmp == "menor_abs":
        return [None, a + falta * tol]
    return [None, a + falta * tol * abs(a)]  # menor_rel


def propiedades(ficha, prod):
    """La comparación de una ficha con un producto Interlub, una fila por propiedad que trae la ficha, con lo que
    necesita la página para dibujarla: valores, diferencia, estado y la banda de valores Interlub que cumplen.

    estado: ok (cumple), cerca (algo distinto), no (no cumple), cambio (espesante o aceite base distintos) o
    sin (Interlub no tiene el dato). Usa las mismas similitudes y tolerancias que recomendar()."""
    f = _con_nlgi(ficha.to_frame().T).iloc[0] if "nlgi" not in ficha else ficha
    filas = []

    def fila(id_, nombre, a_txt, b_txt, dif, estado, a=None, b=None, banda=None, sim=None):
        filas.append({"id": id_, "propiedad": nombre, "ficha": a_txt, "interlub": b_txt, "diferencia": dif,
                      "estado": estado, "a": a, "b": b, "banda": banda, "sim": None if sim is None else round(sim, 3)})

    fam = str(f.get("familia", ""))
    fila("familia", "Tipo", fam.capitalize(), str(prod.get("familia", "")).capitalize(), "Igual", "ok")

    def numerica(col, tipo_cmp, tol):
        a = f.get(col)
        if pd.isna(a):
            return
        a = float(a)
        nombre, unidad = NOMBRES[col]
        tipo = f.get(col + "_tipo")
        signo = tipo if tipo in (">", "<") else ""
        a_txt = signo + (_nlgi_txt(a) if col == "nlgi" else _num(a, unidad))
        b = prod.get(col)
        if pd.isna(b):
            fila(col, nombre, a_txt, "—", "—", "sin", a=a)
            return
        b = float(b)
        sim = float(_similitud(tipo_cmp, a, pd.Series([b]), tol).iloc[0])
        if (tipo == ">" and b >= a) or (tipo == "<" and b <= a):
            sim = 1.0
        b_txt = _nlgi_txt(b) if col == "nlgi" else _num(b, unidad)
        relativa = tipo_cmp in ("viscosidad", "mayor_rel", "menor_rel")
        fila(col, nombre, a_txt, b_txt, _dif(a, b, relativa, unidad), _estado(sim), a=a, b=b,
             banda=_banda(tipo_cmp, a, tol, tipo), sim=sim)

    if fam == "grasa":
        numerica("nlgi", "nlgi", None)
    for col, nombre in [("espesante", "Espesante"), ("aceite_base", "Aceite base")]:
        a, b = f.get(col), prod.get(col)
        if pd.isna(a):
            continue
        if pd.isna(b):
            fila(col, nombre, str(a), "—", "—", "sin")
        else:
            fila(col, nombre, str(a), str(b), "Igual" if a == b else "Distinto", "ok" if a == b else "cambio")
    visc = "viscosidad_del_aceite_base_a_40c_cst" if fam == "grasa" else "viscosidad_a_40c_cst"
    numerica(visc, "viscosidad", None)

    # temperatura: la mínima (como las demás propiedades) y la máxima, con la misma similitud que _temperatura
    numerica(TEMP_COLS[0], *COMPARACIONES[TEMP_COLS[0]][1:])
    col = TEMP_COLS[1]
    a, b = f.get(col), prod.get(col)
    if pd.notna(a):
        a = float(a)
        if pd.isna(b):
            fila(col, "Temp. máxima", _num(a, "°C"), "—", "—", "sin", a=a)
        else:
            b = float(b)
            sim = 0.5 ** (max(a - b, 0) / MITAD_VIDA_C)
            banda = [a - MITAD_VIDA_C * np.log2(1 / CUMPLE), None]
            fila(col, "Temp. máxima", _num(a, "°C"), _num(b, "°C"), _dif(a, b, False, "°C"), _estado(sim), a=a,
                 b=b, banda=banda, sim=sim)

    if bool(f.get("tiene_registro_nsf")) and pd.notna(f.get("tiene_registro_nsf")):
        tiene = bool(prod.get("tiene_registro_nsf")) and pd.notna(prod.get("tiene_registro_nsf"))
        fila("tiene_registro_nsf", "NSF H1", "Requerido", "Sí" if tiene else "No", "Igual" if tiene else "Falta",
             "ok" if tiene else "no")

    for col, (_, tipo_cmp, tol) in COMPARACIONES.items():
        if col not in ("nlgi", "viscosidad_del_aceite_base_a_40c_cst", "viscosidad_a_40c_cst", TEMP_COLS[0]):
            numerica(col, tipo_cmp, tol)
    return filas


# ---------------------------------------------------------------------------------------------- producto nuevo

UMBRAL_DIRECTO = 0.75  # puntaje desde el que un producto Interlub cuenta como sustituto directo
TEMP_COLS = ["temperatura_de_servicio_c_min", "temperatura_de_servicio_c_max"]
# cómo se expresa el requisito de cada propiedad numérica en la especificación del producto nuevo
SENTIDO = {"nlgi": "=", "viscosidad": "≈", "mayor_abs": "≥", "mayor_rel": "≥", "menor_rel": "≤", "menor_abs": "≤"}
NOMBRES_REQ = {
    "nlgi": "Grado NLGI", "viscosidad_del_aceite_base_a_40c_cst": "Viscosidad del aceite base a 40 °C (cSt)",
    "viscosidad_a_40c_cst": "Viscosidad a 40 °C (cSt)", "temperatura_de_servicio_c_min": "Temperatura mínima de uso (°C)",
    "indice_de_viscosidad": "Índice de viscosidad",
    "punto_de_gota_c": "Punto de gota (°C)", "punto_de_flama_c": "Punto de flama (°C)",
    "punto_de_soldadura_cuatro_bolas_kgf": "Soldadura 4 bolas (kgf)", "desgaste_cuatro_bolas_mm": "Desgaste 4 bolas (mm)",
    "carga_timken_ok_lb": "Carga Timken OK (lb)",
}


def necesita_nuevo(recs, umbral=UMBRAL_DIRECTO):
    """True si ningún producto Interlub es sustituto directo (no hay candidatos o el mejor no llega al umbral)."""
    return recs.empty or float(recs["puntaje"].max()) < umbral


def _nlgi_txt(n):
    return {-2: "000", -1: "00"}.get(n, _fmt(n))


def _requisitos(f):
    """Lo que debe cumplir el producto nuevo, tomado tal cual de la ficha."""
    req = [{"propiedad": "Tipo de producto", "valor": str(f.get("familia", "")).capitalize()}]
    for col, nombre in [("espesante", "Espesante"), ("aceite_base", "Aceite base")]:
        if pd.notna(f.get(col)):
            req.append({"propiedad": nombre, "valor": f"{f[col]} (como la ficha; se puede cambiar si cumple lo demás)"})
    hi = f.get(TEMP_COLS[1])
    if pd.notna(hi):
        req.append({"propiedad": "Temperatura máxima de uso", "valor": f"≥ {_fmt(hi)} °C"})
    for col, (_, tipo_cmp, _) in COMPARACIONES.items():
        a = f.get(col)
        if pd.isna(a):
            continue
        sentido = SENTIDO[tipo_cmp]
        if f.get(col + "_tipo") == ">" and sentido == "≈":
            sentido = "≥"
        valor = _nlgi_txt(a) if col == "nlgi" else _fmt(a)
        if col.startswith("viscosidad"):
            valor += " (mismo grado ISO VG, ±10 %)"
        req.append({"propiedad": NOMBRES_REQ[col], "valor": f"{sentido} {valor}".replace("= ", "")})
    if pd.notna(f.get("tiene_registro_nsf")) and bool(f.get("tiene_registro_nsf")):
        req.append({"propiedad": "Grado alimenticio", "valor": "registro NSF H1"})
    return req


def _base_cercana(f, interlub):
    """Producto Interlub más parecido aunque no cumpla la temperatura (o el NSF si no hay ninguno con NSF)."""
    sin_t = f.drop(labels=[c for c in TEMP_COLS if c in f.index])
    recs, _ = recomendar(sin_t, interlub, k=1)
    if recs.empty and pd.notna(f.get("tiene_registro_nsf")) and bool(f.get("tiene_registro_nsf")):
        recs, _ = recomendar(sin_t.drop(labels="tiene_registro_nsf"), interlub, k=1)
    return None if recs.empty else recs.index[0]


def faltantes(f, prod):
    """Propiedades de COMPARACIONES (en orden) en que el producto no cumple la ficha: su similitud queda abajo de
    0.8 (fuera de lo que se marca ✓) y el > o < de la ficha no lo deja pasar. Es el mismo criterio de _cambios."""
    faltan = []
    for col, (_, tipo_cmp, tol) in COMPARACIONES.items():
        a, b = f.get(col), prod.get(col)
        if pd.isna(a) or pd.isna(b):
            continue
        sim = float(_similitud(tipo_cmp, float(a), pd.Series([float(b)]), tol).iloc[0])
        tipo = f.get(col + "_tipo")
        if (tipo == ">" and b >= a) or (tipo == "<" and b <= a) or sim >= 0.8:
            continue
        faltan.append(col)
    return faltan


def _cambios(f, prod):
    """Qué le falta al producto base para cumplir la ficha, propiedad por propiedad."""
    cambios = []
    hi, phi = f.get(TEMP_COLS[1]), prod.get(TEMP_COLS[1])
    if pd.notna(hi) and pd.notna(phi) and phi < hi:
        cambios.append(f"Temperatura máxima: subir de {_fmt(phi)} a {_fmt(hi)} °C (le faltan {_fmt(hi - phi)} °C).")
    for col in faltantes(f, prod):
        tipo_cmp = COMPARACIONES[col][1]
        a, b = f[col], prod[col]
        m = re.fullmatch(r"(.*?)\s*\((.*)\)", NOMBRES_REQ[col])
        nombre, unidad = (m[1], " " + m[2]) if m else (NOMBRES_REQ[col], "")
        if col == "nlgi":
            cambios.append(f"Consistencia: pasar de NLGI {_nlgi_txt(b)} a NLGI {_nlgi_txt(a)} (cantidad de espesante).")
        elif tipo_cmp == "viscosidad":
            cambios.append(f"{nombre}: pasar de {_fmt(b)} a {_fmt(a)}{unidad} (grado o mezcla del aceite base).")
        elif tipo_cmp == "menor_rel":
            cambios.append(f"{nombre}: bajar de {_fmt(b)} a {_fmt(a)}{unidad} o menos (aditivos antidesgaste).")
        elif tipo_cmp == "menor_abs":
            cambios.append(f"{nombre}: bajar de {_fmt(b)} a {_fmt(a)}{unidad} o menos (aceite base de menor "
                           "viscosidad o sintético, como PAO o éster).")
        else:
            cambios.append(f"{nombre}: subir de {_fmt(b)} a {_fmt(a)}{unidad} o más.")
    for col, nombre in [("espesante", "espesante"), ("aceite_base", "aceite base")]:
        a, b = f.get(col), prod.get(col)
        if pd.notna(a) and pd.notna(b) and a != b:
            cambios.append(f"{nombre.capitalize()}: la ficha usa {a} y la base {b}. Decidir si se cambia o se conserva.")
    if pd.notna(f.get("tiene_registro_nsf")) and bool(f.get("tiene_registro_nsf")) and not bool(prod.get("tiene_registro_nsf")):
        cambios.append("Reformular con componentes aprobados para contacto incidental con alimentos y tramitar el registro NSF H1.")
    return cambios


def _pistas(f, interlub, prod=None):
    """Lo que el catálogo de Interlub muestra sobre cómo lograr los requisitos que la base no cumple."""
    pistas = []
    fam = interlub[interlub["familia"] == f.get("familia")] if pd.notna(f.get("familia")) else interlub
    hi = f.get(TEMP_COLS[1])
    falta_temp = prod is None or pd.isna(prod.get(TEMP_COLS[1])) or prod[TEMP_COLS[1]] < hi
    if pd.notna(hi) and falta_temp and "temperatura_de_servicio_c_max" in fam:
        llegan = fam[fam["temperatura_de_servicio_c_max"] >= hi]
        if llegan.empty:
            top = fam.loc[fam["temperatura_de_servicio_c_max"].idxmax()] if fam["temperatura_de_servicio_c_max"].notna().any() else None
            if top is not None:
                pistas.append(f"Ningún producto del catálogo llega a {_fmt(hi)} °C. El que más alto llega es "
                              f"{top['codigoproducto']} ({_fmt(top['temperatura_de_servicio_c_max'])} °C"
                              + (f", espesante {top['espesante']}" if pd.notna(top.get('espesante')) else "") + ").")
        else:
            if "espesante" in llegan and llegan["espesante"].notna().any():
                txt = ", ".join(f"{v} ({n})" for v, n in llegan["espesante"].value_counts().head(3).items())
                pistas.append(f"Los productos del catálogo que llegan a {_fmt(hi)} °C usan estos espesantes: {txt}.")
    if pd.notna(f.get("tiene_registro_nsf")) and bool(f.get("tiene_registro_nsf")) and not (
            prod is not None and bool(prod.get("tiene_registro_nsf"))):
        nsf = fam[fam["tiene_registro_nsf"].astype(bool)]
        if nsf.empty:
            pistas.append("No hay productos con registro NSF en esta familia: sería el primero.")
        elif "espesante" in nsf and nsf["espesante"].notna().any():
            txt = ", ".join(f"{v} ({n})" for v, n in nsf["espesante"].value_counts().head(3).items())
            pistas.append(f"Los productos con registro NSF de esta familia usan: {txt}.")
    return pistas


def que_le_falta(ficha, interlub, codigo):
    """Lo que le falta al producto Interlub `codigo` para cumplir la ficha (para el mejor sustituto cuando no es
    perfecto): cambios (textos, como en propuesta_nuevo) y faltan (columnas numéricas en que se queda corto)."""
    f = _con_nlgi(ficha.to_frame().T).iloc[0]
    prod = _con_nlgi(interlub[interlub["codigoproducto"] == codigo]).iloc[0]
    return {"cambios": _cambios(f, prod), "faltan": faltantes(f, prod)}


def propuesta_nuevo(ficha, interlub, recs=None):
    """Especificación de un producto a desarrollar cuando Interlub no tiene un sustituto directo.
    Devuelve un dict con: requisitos (lista de {propiedad, valor}), base (codigoproducto o None), base_puntaje,
    cambios (lista de textos), faltan (columnas numéricas en que la base se queda corta) y pistas (lista de
    textos)."""
    f = _con_nlgi(ficha.to_frame().T).iloc[0]
    cat = _con_nlgi(interlub)
    i_base = _base_cercana(f, interlub)
    prod = cat.loc[i_base] if i_base is not None else None
    puntaje = None
    if recs is not None and not recs.empty and i_base in recs.index:
        puntaje = float(recs.at[i_base, "puntaje"])
    return {
        "requisitos": _requisitos(f),
        "base": None if prod is None else prod["codigoproducto"],
        "base_puntaje": puntaje,
        "cambios": [] if prod is None else _cambios(f, prod),
        "faltan": [] if prod is None else faltantes(f, prod),
        "pistas": _pistas(f, cat, prod),
    }
