"""Recomendador Interlub: página web para encontrar el producto Interlub que sustituye a otra grasa o aceite.

Correr en tu compu (desde la raíz del repo):
    uv run streamlit run app/app.py

El catálogo se lee de data/processed/DATOS_TEC_clean.csv (o de la variable INTERLUB_CSV). Si no existe, la
página deja llenar la ficha igual y pide subir el catálogo para poder comparar.

Diseño: colores y letras en .streamlit/config.toml; el resto de estilos en CSS (abajo).
"""

import html
import json
import os
import sys
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import fichas_pdf as F  # noqa: E402
import recomendador as R  # noqa: E402

CATALOGO = Path(os.environ.get("INTERLUB_CSV", RAIZ / "data/processed/DATOS_TEC_clean.csv"))
NLGI = {"000": -2, "00": -1, "0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6}
NO_SE = "No lo dice la ficha"
MODOS = ["Llenar datos", "Subir JSON", "Autoprueba"]
CAMPOS = ["nombre", "nlgi", "espesante", "aceite_base", "visc", "tmin", "tmax", "nsf",
          *[f"{c}_{s}" for c in ["gota", "sold", "desg", "timken", "flama", "ivis"] for s in "vt"]]

# Paleta Pantone (hex = aproximaciones de pantalla; ver .streamlit/config.toml)
TINTA, ACERO, ACERO_2 = "#101820", "#333F48", "#5E6870"    # Black 6 C · 432 C · 432 C aclarado para texto chico
LIENZO, SUPERFICIE = "#F0EEE9", "#FBFAF7"                  # Cloud Dancer 11-4201 · su versión más clara
LINEA, LINEA_SUAVE = "#D9D9D6", "#E6E4DE"                  # Cool Gray 1 C
SENAL, SENAL_TXT = "#D69A2D", "#8A5A0B"                    # 7563 C · la misma, oscurecida para leerse como texto
VERDE, ROJO = "#007749", "#AB2328"                         # 3415 C · 7621 C
CURVA = "cubic-bezier(.2,.8,.2,1)"                         # la única curva de movimiento de toda la página

# Ejemplos de un clic para probar la página sin tener una ficha a la mano
EJEMPLOS = {
    "Grasa EP para rodamientos": {
        "desc": "NLGI 2, aceite de 220 cSt, de -20 a 150 °C",
        "valores": {"familia": "grasa", "nombre": "Grasa EP para rodamientos", "nlgi": "2", "visc": 220.0,
                    "tmin": -20.0, "tmax": 150.0}},
    "Grasa grado alimenticio": {
        "desc": "NLGI 2, de -20 a 120 °C, con registro NSF H1",
        "valores": {"familia": "grasa", "nombre": "Grasa grado alimenticio", "nlgi": "2", "tmin": -20.0,
                    "tmax": 120.0, "nsf": True}},
    "Aceite para engranes": {
        "desc": "ISO VG 220, de -10 a 100 °C",
        "valores": {"familia": "aceite", "nombre": "Aceite para engranes ISO 220", "visc": 220.0, "tmin": -10.0,
                    "tmax": 100.0}},
    "Grasa de muy alta temperatura": {
        "desc": "NLGI 2, aceite de 460 cSt, hasta 260 °C",
        "valores": {"familia": "grasa", "nombre": "Grasa para hornos", "nlgi": "2", "visc": 460.0, "tmax": 260.0}},
}

st.set_page_config(page_title="Recomendador Interlub", page_icon=":material/settings:", layout="wide",
                   initial_sidebar_state="collapsed")

# Tablero de resultados: componente propio que conserva su DOM entre recálculos y anima solo lo que cambia
COMPONENTES = Path(__file__).resolve().parent / "componentes"
_tablero = st.components.v2.component(
    "tablero_interlub",
    js=(COMPONENTES / "tablero.js").read_text(encoding="utf-8"),
    css=(COMPONENTES / "tablero.css").read_text(encoding="utf-8"),
)

CSS = f"""
<style>
/* =====================================================================  base */
.stApp {{ background: {LIENZO}; color: {TINTA}; }}
header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stStatusWidget"],
[data-testid="stSidebarCollapsedControl"], #MainMenu, footer {{ display: none !important; }}
.block-container {{ padding-top: 0; padding-bottom: 3rem; max-width: 1280px; }}
.stApp label p {{ font-size: .8rem; font-weight: 500; color: {ACERO}; }}
/* Streamlit opaca la página mientras recalcula; aquí nada parpadea: el engrane del tablero avisa que está trabajando */
.stApp [data-stale="true"] {{ opacity: 1 !important; transition: none !important; }}
:focus-visible {{ outline: 2px solid {SENAL} !important; outline-offset: 2px; }}
.mono {{ font-family: 'Geist Mono', ui-monospace, monospace; font-variant-numeric: tabular-nums; }}

/* =====================================================================  cabecera */
.barra {{ display: flex; justify-content: space-between; align-items: center; gap: 1rem;
         padding: 1.5rem 0 1.15rem; border-bottom: 1px solid {LINEA}; margin-bottom: 2.75rem; }}
.marca-interlub {{ font-weight: 600; font-size: .95rem; letter-spacing: .24em; color: {TINTA}; line-height: 1; }}
.marca-interlub img {{ display: block; height: 30px; width: auto; }}
.barra-meta {{ font-family: 'Geist Mono', monospace; font-size: .7rem; letter-spacing: .08em; text-transform: uppercase;
              color: {ACERO_2}; }}
.titulo h1 {{ font-size: clamp(2.1rem, 3.6vw, 3.1rem); font-weight: 600; letter-spacing: -.04em; line-height: 1;
             margin: 0 0 .75rem; padding: 0; color: {TINTA}; }}
.titulo p {{ color: {ACERO}; max-width: 52ch; font-size: 1.02rem; line-height: 1.55; margin: 0 0 2.5rem; }}

/* =====================================================================  paneles */
.st-key-panel_ficha, .st-key-panel_catalogo {{ background: {SUPERFICIE}; border: 1px solid {LINEA} !important;
  border-radius: 8px; padding: 1.35rem 1.35rem 1.4rem !important; box-shadow: none; }}
@media (min-width: 1100px) and (min-height: 820px) {{ .st-key-panel_ficha {{ position: sticky; top: 1rem; }} }}
.panel-titulo {{ font-weight: 600; font-size: 1.05rem; letter-spacing: -.01em; color: {TINTA}; margin: 0; }}
.panel-sub {{ color: {ACERO_2}; font-size: .88rem; margin: 0 0 .4rem; line-height: 1.5; }}
.grupo {{ font-family: 'Geist Mono', monospace; font-size: .68rem; letter-spacing: .08em; text-transform: uppercase;
         color: {ACERO_2}; border-top: 1px solid {LINEA_SUAVE}; padding-top: 1rem; margin: .8rem 0 .1rem; }}

/* campos de captura */
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-baseweb="select"] > div {{
  background: #fff !important; border: 1px solid {LINEA} !important; border-radius: 6px !important; min-height: 2.75rem;
  transition: border-color 180ms {CURVA}, box-shadow 180ms {CURVA}; }}
[data-testid="stTextInputRootElement"] *, [data-testid="stNumberInputContainer"] * {{ background: transparent !important;
  border: none !important; }}
[data-testid="stTextInputRootElement"]:hover, [data-testid="stNumberInputContainer"]:hover,
[data-baseweb="select"] > div:hover {{ border-color: #B9B8B3 !important; }}
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stNumberInputContainer"]:focus-within,
[data-baseweb="select"] > div:focus-within {{ border-color: {TINTA} !important; box-shadow: 0 0 0 3px rgba(16,24,32,.07) !important; }}
[data-testid="stNumberInputContainer"] input, [data-testid="stTextInputRootElement"] input {{ font-variant-numeric: tabular-nums; }}
[data-testid="stNumberInputContainer"] button {{ color: {ACERO_2} !important; transition: color 180ms {CURVA}; }}
[data-testid="stNumberInputContainer"] button:hover {{ color: {TINTA} !important; }}
input::placeholder {{ color: #9A9C9C !important; }}
[data-baseweb="select"] > div > div, [data-baseweb="select"] input {{ background: transparent !important; }}

/* interruptores (pestañas) */
div[data-testid="stButtonGroup"] [role="radiogroup"] {{ background: #E7E5DF; border: 0; border-radius: 7px; padding: 3px; gap: 2px; }}
div[data-testid="stButtonGroup"] button {{ border: none !important; background: transparent !important;
  border-radius: 5px !important; min-height: 2.25rem; color: {ACERO_2} !important; box-shadow: none !important;
  margin: 0 !important; transition: background-color 180ms {CURVA}, color 180ms {CURVA}, box-shadow 180ms {CURVA}; }}
div[data-testid="stButtonGroup"] button:hover {{ color: {TINTA} !important; }}
div[data-testid="stButtonGroup"] button[aria-checked="true"] {{ background: #fff !important;
  box-shadow: 0 1px 2px rgba(16,24,32,.12) !important; }}
div[data-testid="stButtonGroup"] button[aria-checked="true"] p {{ color: {TINTA} !important; font-weight: 500; }}
.st-key-modo [role="radiogroup"] button, .st-key-familia [role="radiogroup"] button {{ flex: 1 1 0; }}
.st-key-k {{ display: flex; justify-content: flex-end; }}

/* casilla y expansores */
[data-testid="stCheckbox"] label p {{ color: {TINTA}; }}
[data-testid="stExpander"] details {{ background: {SUPERFICIE}; border: 1px solid {LINEA}; border-radius: 8px; }}
[data-testid="stExpander"] summary {{ font-weight: 500; transition: color 180ms {CURVA}; }}
[data-testid="stExpander"] summary:hover {{ color: {TINTA}; }}

/* confianza de la comparación */
.confianza {{ border-top: 1px solid {LINEA_SUAVE}; padding-top: .95rem; margin-top: .9rem; }}
.conf-top {{ display: flex; justify-content: space-between; align-items: center; gap: .5rem; font-size: .84rem; color: {ACERO}; }}
.conf-top b {{ font-weight: 600; color: {TINTA}; }}
.conf-barra {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 3px; margin: .55rem 0 .6rem; }}
.conf-barra span {{ height: 3px; background: {LINEA}; transition: background-color 320ms {CURVA}; }}
.conf-barra span.on {{ background: {TINTA}; }}
.conf-barra.alta span.on {{ background: {VERDE}; }}
.conf-items {{ display: flex; flex-wrap: wrap; gap: .3rem 1rem; font-size: .78rem; }}
.conf-items .si {{ color: {VERDE}; }} .conf-items .no {{ color: {ACERO_2}; text-decoration: line-through; text-decoration-color: {LINEA}; }}
.conf-items .si::before {{ content: "✓ "; }}

/* =====================================================================  resultados */
.res-titulo {{ font-weight: 600; font-size: 1.4rem; letter-spacing: -.025em; color: {TINTA}; margin: 0; line-height: 1.2; }}
.res-ficha {{ font-family: 'Geist Mono', monospace; font-size: .76rem; color: {ACERO_2}; margin: .35rem 0 .1rem; }}
.res-ficha .nsf {{ color: {VERDE}; }}
details.mas summary {{ cursor: pointer; color: {TINTA}; font-size: .85rem; font-weight: 500; margin-top: .6rem;
                      width: fit-content; transition: color 180ms {CURVA}; }}
details.mas summary:hover {{ color: {SENAL_TXT}; }}
details.ayuda summary {{ list-style: none; color: {ACERO_2}; font-weight: 500; font-size: .8rem; margin-top: .35rem; }}
details.ayuda summary::-webkit-details-marker {{ display: none; }}
details.ayuda summary::before {{ content: "?"; display: inline-grid; place-items: center; width: 1.05rem; height: 1.05rem;
  border-radius: 50%; border: 1px solid {LINEA}; color: {ACERO}; font-size: .66rem; font-weight: 600; margin-right: .45rem; }}
details.ayuda p {{ margin: .35rem 0 0; max-width: 62ch; }}

.aviso {{ border-left: 2px solid; padding: .6rem .9rem; font-size: .88rem; margin: .7rem 0 .5rem; line-height: 1.5; }}
.aviso.ambar {{ background: #F7EEDC; border-color: {SENAL}; color: #5C3D06; }}
.aviso.info {{ background: {SUPERFICIE}; border-color: {ACERO}; color: {ACERO}; }}
.aviso.rojo {{ background: #F8E6E5; border-color: {ROJO}; color: #7A1B1F; }}

/* estado vacío */
.st-key-vacio {{ background: {SUPERFICIE}; border: 1px solid {LINEA}; border-radius: 8px; padding: 1.5rem 1.4rem 1.3rem; }}
.vacio b {{ display: block; font-size: 1.3rem; font-weight: 600; letter-spacing: -.025em; }}
.vacio p {{ color: {ACERO_2}; margin: .3rem 0 .6rem; font-size: .92rem; }}
.st-key-vacio {{ gap: 0 !important; }}
.st-key-vacio [data-testid="stElementContainer"]:last-child button {{ border-bottom: 1px solid {LINEA_SUAVE}; }}
.st-key-vacio button {{ background: transparent; border: 0; border-top: 1px solid {LINEA_SUAVE}; border-radius: 0;
  min-height: 3.6rem; padding: .7rem .2rem; justify-content: flex-start; box-shadow: none;
  transition: background-color 180ms {CURVA}, padding 180ms {CURVA}; }}
.st-key-vacio button > div, .st-key-vacio button > div > span {{ display: flex; justify-content: flex-start; width: 100%; }}
.st-key-vacio button [data-testid="stMarkdownContainer"] {{ overflow: visible; text-align: left; width: 100%; }}
.st-key-vacio button p {{ font-size: .84rem; text-align: left; white-space: normal; color: {ACERO_2}; line-height: 1.45; }}
.st-key-vacio button p strong {{ color: {TINTA}; font-size: .95rem; font-weight: 500; }}
.st-key-vacio button:hover {{ background: #fff; padding-left: .6rem; border-color: {LINEA_SUAVE}; }}
.st-key-vacio button:active {{ background: #F5F3EE; }}

/* producto nuevo: ficha de desarrollo */
.nuevo {{ background: #fff; border: 1px solid {LINEA}; border-top: 2px solid {SENAL}; border-radius: 0 0 8px 8px;
         padding: 1.35rem 1.5rem 1.3rem; margin: .9rem 0 .9rem; }}
.nuevo-tag {{ font-family: 'Geist Mono', monospace; font-size: .68rem; letter-spacing: .08em; text-transform: uppercase;
             color: {SENAL_TXT}; }}
.nuevo h3 {{ font-weight: 600; font-size: 1.45rem; letter-spacing: -.025em; color: {TINTA}; margin: .3rem 0 .3rem; padding: 0; }}
.nuevo h4 {{ font-family: 'Geist Mono', monospace; font-size: .7rem; letter-spacing: .08em; text-transform: uppercase;
            font-weight: 500; color: {ACERO_2}; margin: 1.3rem 0 .45rem; padding: 0; }}
.nuevo ul {{ margin: 0; padding-left: 1.1rem; }} .nuevo li {{ margin: .25rem 0; font-size: .92rem; }}
.nuevo li::marker {{ color: {SENAL}; }}
.stApp table.req th, .stApp table.req td, .stApp table.comp th, .stApp table.comp td {{ border-top: 0; border-left: 0; border-right: 0; }}
.stApp table.comp {{ border: 0; }}
table.req {{ width: 100%; border-collapse: collapse; font-size: .88rem; border: 0; }}
table.req th {{ text-align: left; font-weight: 400; color: {ACERO}; width: 45%; padding: .45rem 0; border-bottom: 1px solid {LINEA_SUAVE}; vertical-align: top; }}
table.req td {{ padding: .45rem 0; border-bottom: 1px solid {LINEA_SUAVE}; font-family: 'Geist Mono', monospace; font-size: .84rem; }}
.base {{ display: flex; align-items: baseline; gap: .8rem; flex-wrap: wrap; }}
.base .codigo-base {{ font-weight: 600; font-size: 1.25rem; letter-spacing: -.02em; }}

/* comparación lado a lado */
table.comp {{ width: 100%; border-collapse: collapse; font-size: .84rem; background: transparent; }}
table.comp th, table.comp td {{ padding: .5rem .7rem; border-bottom: 1px solid {LINEA_SUAVE}; text-align: left; }}
table.comp td {{ font-family: 'Geist Mono', monospace; font-size: .8rem; font-variant-numeric: tabular-nums; }}
table.comp thead th {{ white-space: nowrap; font-weight: 600; color: {TINTA}; font-size: .9rem; border-bottom: 1px solid {TINTA}; }}
table.comp tbody th {{ font-weight: 400; color: {ACERO}; }}
table.comp .ficha {{ background: #F7EEDC; }}
table.comp thead th.ficha {{ color: {SENAL_TXT}; }}
table.comp tbody tr {{ transition: background-color 180ms {CURVA}; }}
table.comp tbody tr:hover td, table.comp tbody tr:hover th {{ background: #F5F3EE; }}
.comp-wrap {{ overflow-x: auto; }}

/* botones */
.stDownloadButton button {{ background: {TINTA}; color: #fff; border: none; border-radius: 6px; min-height: 2.6rem;
  padding: 0 1.1rem; transition: background-color 180ms {CURVA}, transform 120ms {CURVA}; }}
.stDownloadButton button:hover {{ background: {ACERO}; color: #fff; }}
.stDownloadButton button:active {{ transform: translateY(1px); }}
.stDownloadButton button p {{ color: #fff; font-weight: 500; }}
.st-key-limpiar button {{ color: {ACERO_2}; justify-content: flex-end; transition: color 180ms {CURVA}; }}
.st-key-limpiar button:hover {{ color: {TINTA}; }}
.st-key-cabeza_panel [data-testid="stHorizontalBlock"] {{ flex-wrap: nowrap; align-items: center; }}
.st-key-cabeza_panel [data-testid="stColumn"] {{ min-width: 0 !important; width: auto !important; flex: 1 1 auto; }}

/* pie */
.pie {{ display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; color: {ACERO_2};
       font-size: .76rem; border-top: 1px solid {LINEA}; margin-top: 2rem; padding-top: 1rem; }}

@media (max-width: 640px) {{
  .barra {{ margin-bottom: 1.8rem; }} .barra-meta {{ display: none; }}
  .titulo p {{ margin-bottom: 1.6rem; }}
  .st-key-panel_ficha, .st-key-panel_catalogo {{ padding: 1rem .9rem 1.1rem !important; }}
  div[data-testid="stButtonGroup"] button {{ padding: 0 .35rem !important; }}
  div[data-testid="stButtonGroup"] button p {{ font-size: .8rem !important; }}
}}
@media (prefers-reduced-motion: reduce) {{ .stApp * {{ transition: none !important; }} }}
</style>
"""

st.markdown(CSS, unsafe_allow_html=True)


# ------------------------------------------------------------------ utilidades

def e(x):
    return html.escape(str(x))


def nota(texto, tipo="info"):
    st.markdown(f'<div class="aviso {tipo}">{texto}</div>', unsafe_allow_html=True)


def nivel(p):
    """Mismos cortes que el veredicto: ok (≥ 75 %), mid (≥ 50 %) o bad."""
    return "ok" if p >= 0.75 else ("mid" if p >= 0.5 else "bad")


def veredicto(p):
    if p >= 0.75:
        return "Sustituto directo"
    if p >= 0.5:
        return "Sustituto con ajustes"
    return "Revisar antes de usarlo"


def titular(p):
    if p >= 0.75:
        return "Te recomendamos"
    if p >= 0.5:
        return "La opción más cercana"
    return "Lo más parecido, con reservas"


def etiquetas(fila):
    """Lo que identifica a un producto (espesante, base, NLGI, viscosidad, temperatura) y si es grado alimenticio."""
    out = []
    if pd.notna(fila.get("espesante")):
        out.append(str(fila["espesante"]))
    if pd.notna(fila.get("aceite_base")):
        out.append(f"base {fila['aceite_base']}")
    n = fila.get("nlgi")
    if pd.isna(n):
        n = fila.get("grado_nlgi_por_penetracion")
    if pd.isna(n):
        n = fila.get("grado_nlgi_consistencia")
    if pd.notna(n):
        out.append("NLGI " + {-2: "000", -1: "00"}.get(n, f"{n:g}"))
    visc = fila.get("viscosidad_a_40c_cst")
    if pd.isna(visc):
        visc = fila.get("viscosidad_del_aceite_base_a_40c_cst")
    if pd.notna(visc):
        out.append(f"{visc:g} cSt")
    lo, hi = fila.get("temperatura_de_servicio_c_min"), fila.get("temperatura_de_servicio_c_max")
    if pd.notna(lo) or pd.notna(hi):
        out.append(R._rango(lo, hi))
    return out, fila.get("tiene_registro_nsf") in (True, np.True_)


def etiquetas_html(fila):
    out, nsf = etiquetas(fila)
    html_ = " · ".join(e(t) for t in out)
    return html_ + (' · <span class="nsf">NSF H1</span>' if nsf else "")


def avisos_producto(fila):
    out = []
    if fila.get("advertencias"):
        out.append(str(fila["advertencias"]))
    if fila["cobertura"] < 0.6:
        out.append(f"Solo se pudo comparar el {fila['cobertura'] * 100:.0f}% de los datos de tu ficha. "
                   "Confírmalo con la ficha completa del producto.")
    return out


def datos_tablero(ficha, recs, info):
    """Lo que necesita el tablero animado: el ranking ya ordenado, listo para dibujar (sin HTML)."""
    items = []
    for i, fila in recs.iterrows():
        p = float(fila["puntaje"])
        tags, nsf = etiquetas(info.loc[i])
        items.append({"codigo": str(fila["codigoproducto"]), "pct": round(p * 100, 1), "nivel": nivel(p),
                      "veredicto": veredicto(p), "etiquetas": tags, "nsf": bool(nsf),
                      "avisos": avisos_producto(fila), "detalle": list(fila["detalle"])})
    p0 = float(recs["puntaje"].iloc[0])
    return {"titular": titular(p0), "firma": str(ficha["nombre_producto"]), "items": items}


# ------------------------------------------------------------------ datos

@st.cache_data(show_spinner=False)
def leer_catalogo(origen, firma):
    """origen: ruta o bytes del CSV. `firma` hace que se relea si el archivo cambia."""
    return pd.read_csv(BytesIO(origen) if isinstance(origen, bytes) else origen)


def catalogo_local():
    if CATALOGO.exists():
        return leer_catalogo(str(CATALOGO), CATALOGO.stat().st_mtime)
    return None


def catalogo_subido():
    archivo = st.file_uploader("Catálogo de productos Interlub (DATOS_TEC_clean.csv)", type="csv", key="catalogo")
    if archivo is None:
        return None
    df = leer_catalogo(archivo.getvalue(), archivo.size)
    faltan = {"codigoproducto", "familia"} - set(df.columns)
    if faltan:
        nota(f"A ese archivo le faltan las columnas {', '.join(sorted(faltan))}. Sube DATOS_TEC_clean.csv, "
             "el que sale de notebooks/01_limpieza.ipynb.", "rojo")
        return None
    return df


def opciones(df, col):
    """Valores del catálogo; sin catálogo, el vocabulario conocido de espesantes y aceites base."""
    if df is None:
        pares = {"espesante": F.ESPESANTES, "aceite_base": F.ACEITES_BASE}.get(col, [])
        return sorted({v for _, v in pares})
    return sorted(df[col].dropna().astype(str).unique()) if col in df else []


def num(valor):
    return np.nan if valor is None else float(valor)


# ------------------------------------------------------------------ estado: ejemplos y limpiar

def limpiar():
    for k in CAMPOS:
        st.session_state.pop(k, None)


def cargar_ejemplo(nombre):
    limpiar()
    st.session_state["modo"] = MODOS[0]
    for k, v in EJEMPLOS[nombre]["valores"].items():
        st.session_state[k] = v


# ------------------------------------------------------------------ entrada de la ficha

def ayuda(titulo, texto):
    """Explicación que queda plegada hasta que alguien la pide."""
    return f'<details class="mas ayuda"><summary>{titulo}</summary><p class="panel-sub">{texto}</p></details>'


def grupo(texto):
    st.markdown(f'<div class="grupo">{texto}</div>', unsafe_allow_html=True)


def numero(etiqueta, clave, paso, **kw):
    return st.number_input(etiqueta, value=None, step=paso, key=clave, placeholder="Vacío", format="%g", **kw)


def campo_con_tipo(etiqueta, clave, paso=1.0):
    """Número opcional + si la ficha lo da como valor exacto, mínimo (>) o máximo (<)."""
    c1, c2 = st.columns([3, 2])
    with c1:
        valor = numero(etiqueta, f"{clave}_v", paso)
    tipo = c2.selectbox("Cómo lo dice", ["Exacto", "Al menos (>)", "Menos de (<)"], key=f"{clave}_t")
    return valor, {"Exacto": "=", "Al menos (>)": ">", "Menos de (<)": "<"}[tipo]


def confianza(ficha, es_grasa):
    """Qué tan confiable será la comparación según los datos clave que trae la ficha."""
    claves = [("Temperatura", pd.notna(ficha.get("temperatura_de_servicio_c_max"))
               or pd.notna(ficha.get("temperatura_de_servicio_c_min"))),
              ("Viscosidad", pd.notna(ficha.get("viscosidad_del_aceite_base_a_40c_cst"))
               or pd.notna(ficha.get("viscosidad_a_40c_cst")))]
    if es_grasa:
        claves.insert(0, ("NLGI", pd.notna(ficha.get("grado_nlgi_por_penetracion"))))
    n = sum(ok for _, ok in claves)
    total = len(claves)
    nivel = "alta" if n == total else ("media" if n >= total - 1 and n > 0 else "baja")
    encendidas = {"alta": 3, "media": 2, "baja": 1 if n else 0}[nivel]
    barra = "".join(f'<span class="{"on" if i < encendidas else ""}"></span>' for i in range(3))
    items = "".join(f'<span class="{"si" if ok else "no"}">{e(nombre)}</span>' for nombre, ok in claves)
    consejo = {"alta": "Tienes los datos clave.",
               "media": "Agrega el dato que falta para afinar el resultado.",
               "baja": "Con pocos datos el resultado es solo orientativo."}[nivel]
    return (f'<div class="confianza" title="{consejo}"><div class="conf-top"><span>Confianza de la comparación: <b>{nivel}</b></span>'
            f'</div><div class="conf-barra {nivel}">{barra}</div><div class="conf-items">{items}</div></div>')


def formulario(cat):
    """Panel de datos. Devuelve la ficha apenas hay algún dato técnico: las recomendaciones salen solas."""
    nombre = st.text_input("Producto que quieres sustituir", placeholder="Ej. Mobilith SHC 460", key="nombre")
    if st.session_state.get("familia") not in ("grasa", "aceite"):
        st.session_state["familia"] = "grasa"
    familia = st.segmented_control("Tipo de producto", ["grasa", "aceite"], key="familia",
                                   format_func=str.capitalize, width="stretch") or "grasa"
    es_grasa = familia == "grasa"

    espesante = nlgi = NO_SE
    if es_grasa:
        grupo("Consistencia y composición")
        a, b = st.columns(2)
        nlgi = a.selectbox("Grado NLGI", [NO_SE, *NLGI], key="nlgi",
                           help="Qué tan dura es la grasa: 000 es casi líquida y 6 es la más dura.")
        espesante = b.selectbox("Espesante", [NO_SE, *opciones(cat, "espesante")], key="espesante")
    else:
        grupo("Composición")
    a, b = st.columns(2)
    base = a.selectbox("Aceite base", [NO_SE, *opciones(cat, "aceite_base")], key="aceite_base")
    with b:
        visc = numero("Viscosidad a 40 °C (cSt)", "visc", 10.0, min_value=0.0, help="En grasas, la del aceite base.")

    grupo("Temperatura de uso")
    a, b = st.columns(2)
    with a:
        tmin = numero("Mínima (°C)", "tmin", 5.0)
    with b:
        tmax = numero("Máxima (°C)", "tmax", 5.0)
    nsf = st.checkbox("Es grado alimenticio (NSF H1)", key="nsf",
                      help="Solo se recomiendan productos Interlub con registro NSF.")

    with st.expander("Pruebas de desempeño (opcional)", icon=":material/science:"):
        gota, gota_t = campo_con_tipo("Punto de gota (°C)", "gota", paso=10.0)
        sold, sold_t = campo_con_tipo("Soldadura 4 bolas (kgf)", "sold", paso=10.0)
        desg, desg_t = campo_con_tipo("Desgaste 4 bolas (mm)", "desg", paso=0.05)
        timken, timken_t = campo_con_tipo("Carga Timken OK (lb)", "timken", paso=5.0)
        flama, flama_t = campo_con_tipo("Punto de flama (°C)", "flama", paso=10.0)
        ivis, ivis_t = campo_con_tipo("Índice de viscosidad", "ivis", paso=5.0)

    d = {"nombre_producto": nombre.strip() or "tu ficha", "familia": familia}
    if espesante != NO_SE:
        d["espesante"] = espesante
    if base != NO_SE:
        d["aceite_base"] = base
    if nlgi != NO_SE:
        d["grado_nlgi_por_penetracion"] = float(NLGI[nlgi])
        d["grado_nlgi_consistencia"] = float(max(NLGI[nlgi], 0))  # 00 y 000 se declaran como 0
    d["viscosidad_del_aceite_base_a_40c_cst" if es_grasa else "viscosidad_a_40c_cst"] = num(visc)
    d["temperatura_de_servicio_c_min"], d["temperatura_de_servicio_c_max"] = num(tmin), num(tmax)
    extras = {
        "punto_de_gota_c": (gota, gota_t), "punto_de_soldadura_cuatro_bolas_kgf": (sold, sold_t),
        "carga_timken_ok_lb": (timken, timken_t), "desgaste_cuatro_bolas_mm": (desg, desg_t),
        "punto_de_flama_c": (flama, flama_t), "indice_de_viscosidad": (ivis, ivis_t),
    }
    for col, (valor, tipo) in extras.items():
        d[col] = num(valor)
        if valor is not None and tipo in "<>":
            d[col + "_tipo"] = tipo
    d["tiene_registro_nsf"] = bool(nsf)

    ficha = pd.Series(d)
    datos = [k for k in ficha.index if k not in ("nombre_producto", "familia", "tiene_registro_nsf")
             and not k.endswith("_tipo") and pd.notna(ficha[k])]
    hay = bool(datos or nsf)
    if hay:
        st.markdown(confianza(ficha, es_grasa), unsafe_allow_html=True)
    return ficha if hay else None


def subir_json():
    archivo = st.file_uploader("JSON de la ficha técnica", type="json", key="json",
                               help="El que devuelve la IA al leer el PDF con el prompt de scripts/prompts/extraccion_pdfs.md")
    if archivo is None:
        st.markdown(ayuda("¿Qué archivo subo?", "Sube el JSON que sacó la IA del PDF. Si trae varios productos, "
                          "eliges cuál comparar."), unsafe_allow_html=True)
        return None
    try:
        registros = json.load(archivo)
        fichas = F.normalizar([registros] if isinstance(registros, dict) else registros)
    except Exception as err:  # noqa: BLE001 - cualquier problema de formato se explica sin tumbar la página
        nota(f"Ese archivo no tiene el formato esperado ({e(err)}). Revisa que sea la lista JSON que devolvió "
             "la IA, sin texto antes ni después.", "rojo")
        return None
    fichas = fichas.sort_values("vigente", ascending=False, kind="stable").reset_index(drop=True)
    vigente = dict(zip(fichas["nombre_producto"], fichas["vigente"]))
    nombre = st.selectbox("Producto de la ficha", fichas["nombre_producto"], key="json_producto",
                          format_func=lambda n: n + ("" if vigente[n] else " (reemplazado)"))
    return fichas.loc[fichas["nombre_producto"] == nombre].iloc[0]


def producto_interlub(cat):
    if cat is None:
        st.markdown('<p class="panel-sub">Para la autoprueba hace falta el catálogo de Interlub.</p>',
                    unsafe_allow_html=True)
        return None
    cod = st.selectbox("Producto Interlub", cat["codigoproducto"].astype(str), key="prueba")
    st.markdown(ayuda("¿Para qué sirve?", "Sirve para revisar el recomendador: el mismo producto debe salir en "
                      "primer lugar."), unsafe_allow_html=True)
    ficha = cat.loc[cat["codigoproducto"].astype(str) == cod].iloc[0].copy()
    ficha["nombre_producto"] = cod
    return ficha


# ------------------------------------------------------------------ resultados

def tarjeta_nuevo(ficha, prop, hay_recs):
    intro = ("Ningún producto Interlub cumple con lo que pide la ficha. Esta es la especificación de un producto "
             "nuevo que sí lo haría, para revisarla con el equipo de desarrollo." if not hay_recs else
             "Ningún producto Interlub es un sustituto directo. Si conviene tener uno, esta es la especificación de "
             "un producto nuevo, para revisarla con el equipo de desarrollo.")
    req = "".join(f'<tr><th scope="row">{e(r["propiedad"])}</th><td>{e(r["valor"])}</td></tr>' for r in prop["requisitos"])
    html_ = ('<div class="nuevo"><span class="nuevo-tag">Producto nuevo</span>'
             f'<h3>Especificación para sustituir a {e(ficha["nombre_producto"])}</h3>{ayuda("¿Por qué un producto nuevo?", intro)}'
             f'<h4>Lo que debe cumplir</h4><table class="req"><tbody>{req}</tbody></table>')
    if prop["base"] is not None:
        parecido = (f'<span class="panel-sub">hoy se parece {prop["base_puntaje"] * 100:.0f}%</span>'
                    if prop["base_puntaje"] is not None else "")
        html_ += (f'<h4>De qué producto partir</h4><div class="base"><span class="codigo-base">{e(prop["base"])}</span>'
                  f'{parecido}</div>' + ayuda("¿Por qué este?", "Es el producto Interlub más cercano en lo demás, "
                                                   "así que su fórmula es el mejor punto de partida."))
        if prop["cambios"]:
            html_ += "<h4>Qué hay que cambiarle</h4><ul>" + "".join(f"<li>{e(c)}</li>" for c in prop["cambios"]) + "</ul>"
    if prop["pistas"]:
        html_ += ('<details class="mas"><summary>Qué muestra el catálogo</summary><ul>'
                  + "".join(f"<li>{e(c)}</li>" for c in prop["pistas"]) + "</ul></details>")
    return html_ + "</div>"


def texto_especificacion(ficha, prop):
    """La misma propuesta en texto, para descargarla y compartirla."""
    lineas = [f"Especificación de producto nuevo para sustituir a {ficha['nombre_producto']}", "",
              "Lo que debe cumplir:"]
    lineas += [f"- {r['propiedad']}: {r['valor']}" for r in prop["requisitos"]]
    if prop["base"] is not None:
        lineas += ["", f"Producto Interlub de partida: {prop['base']}"]
        if prop["cambios"]:
            lineas += ["", "Qué hay que cambiarle:"] + [f"- {c}" for c in prop["cambios"]]
    if prop["pistas"]:
        lineas += ["", "Qué muestra el catálogo:"] + [f"- {c}" for c in prop["pistas"]]
    lineas += ["", "Generado por el Recomendador Interlub (reto MA2003B). Validar con el equipo técnico."]
    return "\n".join(lineas)


def mostrar_nuevo(ficha, cat, recs):
    prop = R.propuesta_nuevo(ficha, cat, recs)
    st.markdown(tarjeta_nuevo(ficha, prop, not recs.empty), unsafe_allow_html=True)
    st.download_button("Descargar especificación", texto_especificacion(ficha, prop).encode("utf-8"),
                       file_name="especificacion_producto_nuevo.txt", mime="text/plain", key="desc_nuevo",
                       icon=":material/download:")


def tabla_comparacion(tabla):
    nombres = {
        "familia": "Tipo", "espesante": "Espesante", "aceite_base": "Aceite base", "nlgi": "NLGI",
        "temperatura_de_servicio_c_min": "Temperatura mínima (°C)", "temperatura_de_servicio_c_max": "Temperatura máxima (°C)",
        "viscosidad_del_aceite_base_a_40c_cst": "Viscosidad aceite base 40 °C (cSt)",
        "viscosidad_a_40c_cst": "Viscosidad 40 °C (cSt)", "indice_de_viscosidad": "Índice de viscosidad",
        "punto_de_gota_c": "Punto de gota (°C)", "punto_de_flama_c": "Punto de flama (°C)",
        "punto_de_soldadura_cuatro_bolas_kgf": "Soldadura 4 bolas (kgf)", "desgaste_cuatro_bolas_mm": "Desgaste 4 bolas (mm)",
        "carga_timken_ok_lb": "Timken OK (lb)", "tiene_registro_nsf": "Registro NSF",
    }

    def fmt(x):
        if isinstance(x, (bool, np.bool_)):
            return "Sí" if x else "No"
        if pd.isna(x):
            return "—"
        if isinstance(x, (int, float, np.floating, np.integer)):
            return {-2.0: "000", -1.0: "00"}.get(float(x), f"{x:g}")
        return str(x)

    cols = list(tabla.columns)
    cab = '<th scope="col"></th>' + "".join(
        f'<th scope="col" class="{"ficha" if i == 0 else ""}">{e("Tu ficha" if i == 0 else c)}</th>'
        for i, c in enumerate(cols))
    cuerpo = ""
    for idx, fila in tabla.iterrows():
        celdas = "".join(f'<td class="{"ficha" if i == 0 else ""}">{e(fmt(v))}</td>' for i, v in enumerate(fila))
        cuerpo += f'<tr><th scope="row">{e(nombres.get(idx, idx))}</th>{celdas}</tr>'
    return f'<div class="comp-wrap"><table class="comp"><thead><tr>{cab}</tr></thead><tbody>{cuerpo}</tbody></table></div>'


def mostrar(ficha, cat):
    c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
    c1.markdown(
        f'<p class="res-titulo">Sustitutos para {e(ficha["nombre_producto"])}</p>'
        f'<div class="res-ficha">{etiquetas_html(R._con_nlgi(ficha.to_frame().T).iloc[0])}</div>',
        unsafe_allow_html=True,
    )
    with c2:
        k = st.segmented_control("Cuántas opciones ver", [3, 5, 10], default=5, key="k",
                                 format_func=lambda n: f"Top {n}", label_visibility="collapsed") or 5
    recs, avisos = R.recomendar(ficha, cat, k=k)
    n_cand = next((a for a in avisos if a.startswith("Quedan")), "")
    otros = [a for a in avisos if not a.startswith("Quedan")]
    for a in otros:
        nota(e(a), "info")

    if recs.empty:
        nota("Ningún producto Interlub cumple con el tipo de producto, la temperatura de uso y, si aplica, el "
             "grado alimenticio. Abajo está la especificación de un producto nuevo que sí cumpliría.", "ambar")
        mostrar_nuevo(ficha, cat, recs)
        return
    nuevo = R.necesita_nuevo(recs)
    if nuevo:
        nota("Ningún producto es un sustituto directo. Abajo de las opciones está la especificación de un "
             "producto nuevo que sí cumpliría.", "ambar")

    _tablero(data=datos_tablero(ficha, recs, R._con_nlgi(cat)), key="tablero", height="content")
    if n_cand:
        total = int(n_cand.split()[1])
        txt = (f"Estos son los {total} productos Interlub que pasaron los filtros." if total <= len(recs) else
               f"{total} productos Interlub pasaron los filtros; aquí están los {len(recs)} más parecidos.")
        st.markdown(ayuda("Sobre estos resultados", f"{txt} La raya vertical de cada barra marca el 75 %, desde "
                          "donde un producto es sustituto directo. Abre una fila para ver la comparación propiedad por "
                          "propiedad."), unsafe_allow_html=True)

    if nuevo:
        mostrar_nuevo(ficha, cat, recs)

    with st.expander("Comparar todo lado a lado", icon=":material/table_view:"):
        st.markdown(tabla_comparacion(R.comparar(ficha, cat, recs)), unsafe_allow_html=True)
    csv = (recs.drop(columns="detalle").assign(ficha=ficha["nombre_producto"])
           .to_csv(index=False).encode("utf-8-sig"))
    st.download_button("Descargar recomendaciones (CSV)", csv, file_name="recomendaciones_interlub.csv",
                       mime="text/csv", icon=":material/download:")


def estado_vacio():
    with st.container(key="vacio"):
        st.markdown('<div class="vacio"><b>Aquí aparecen los sustitutos</b>'
                    '<p>Llena al menos un dato de la ficha o empieza con un ejemplo:</p></div>', unsafe_allow_html=True)
        for i, (nombre, ej) in enumerate(EJEMPLOS.items()):
            st.button(f"**{nombre}**  \n{ej['desc']}", key=f"ej_{i}", on_click=cargar_ejemplo,
                               args=(nombre,), width="stretch")


# ------------------------------------------------------------------ página

# Logo oficial: basta con dejarlo en app/static/ como logo.svg o logo.png; mientras no esté se usa el nombre.
STATIC = Path(__file__).resolve().parent / "static"
LOGO = next((f for f in ("logo.svg", "logo.png") if (STATIC / f).exists()), None)


def cabecera():
    marca = f'<img src="app/static/{LOGO}" alt="Interlub">' if LOGO else "INTERLUB"
    st.markdown(
        f'<div class="barra"><div class="marca-interlub" role="img" aria-label="Interlub">{marca}</div>'
        '<span class="barra-meta">Recomendador · reto MA2003B</span></div>'
        '<div class="titulo"><h1>Recomendador de sustitutos</h1>'
        '<p>Compara una grasa o aceite con el catálogo de Interlub y encuentra el producto más parecido.</p></div>',
        unsafe_allow_html=True,
    )


def main():
    cabecera()
    cat = catalogo_local()
    izq, der = st.columns([5, 7], gap="large")

    with izq:
        with st.container(border=True, key="panel_ficha"):
            with st.container(key="cabeza_panel"):
                c1, c2 = st.columns([3, 2], vertical_alignment="center")
                c1.markdown('<p class="panel-titulo">Datos de la ficha</p>', unsafe_allow_html=True)
                c2.button("Limpiar", key="limpiar", on_click=limpiar, icon=":material/restart_alt:", type="tertiary",
                          width="stretch")
            if st.session_state.get("modo") not in MODOS:
                st.session_state["modo"] = MODOS[0]
            modo = st.segmented_control("Cómo quieres dar la ficha", MODOS, key="modo",
                                        label_visibility="collapsed", width="stretch") or MODOS[0]
            if modo == MODOS[0]:
                ficha = formulario(cat)
            elif modo == MODOS[1]:
                ficha = subir_json()
            else:
                ficha = producto_interlub(cat)

    with der:
        if cat is None:
            with st.container(border=True, key="panel_catalogo"):
                st.markdown('<p class="panel-titulo">Falta el catálogo de Interlub</p>'
                            '<p class="panel-sub">Sin él puedes llenar la ficha, pero no hay con qué compararla. '
                            'Súbelo aquí o ponlo en data/processed/ para que se cargue solo.</p>',
                            unsafe_allow_html=True)
                cat = catalogo_subido()
                if cat is not None:
                    st.rerun()

        if ficha is None:
            estado_vacio()
        elif cat is not None:
            mostrar(ficha, cat)

    with st.expander("¿Cómo decide el recomendador?", icon=":material/info:"):
        st.markdown(
            "1. **Descarta** lo que no sirve: otro tipo de producto, los que no aguantan la temperatura de uso "
            "(se toleran 5 °C por arriba y 10 °C por abajo) y, si la ficha es grado alimenticio, los que no tienen NSF.\n"
            "2. **Compara** cada propiedad con una tolerancia técnica. En pruebas de desempeño (punto de gota, "
            "soldadura, desgaste) si Interlub es igual o mejor cuenta completo.\n"
            "3. **Pesan más** el grado NLGI, la viscosidad y la temperatura: si fallan, el parecido baja aunque lo "
            "demás coincida. Quedarse corto en la temperatura máxima castiga más que en la mínima.\n"
            "4. **Avisa** si cambia el espesante o el aceite base, porque mezclar productos distintos puede requerir "
            "limpieza o una prueba de compatibilidad.\n"
            "5. **Propone un producto nuevo** si ninguno llega a sustituto directo (75 %): qué debe cumplir, de qué "
            "producto Interlub partir, qué cambiarle y qué muestra el catálogo. Solo usa la ficha y el catálogo, no "
            "inventa fórmulas.\n\n"
            "Los datos que la ficha no trae no restan, pero si se comparó poco la página lo dice. Las tolerancias "
            "son una propuesta del equipo y deben validarse con Interlub."
        )
    st.markdown('<div class="pie"><span>Proyecto del reto MA2003B para Interlub.</span>'
                '<span>Recomendaciones orientativas: confírmalas con el equipo técnico antes de cambiar de producto.'
                '</span></div>', unsafe_allow_html=True)


main()
