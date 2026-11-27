"""Recomendador Interlub: página web para encontrar el producto Interlub que sustituye a otra grasa o aceite.

Correr en tu compu (desde la raíz del repo):
    uv run streamlit run app/app.py

El catálogo se lee de data/processed/DATOS_TEC_clean.csv (o de la variable INTERLUB_CSV). Si no existe, la
página deja llenar la ficha igual y pide subir el catálogo para poder comparar.

Diseño "Instrumento": la ficha se captura en la barra lateral oscura y los resultados los dibuja el tablero
(app/componentes/), que conserva lo que ya mostró y anima solo lo que cambia. Colores y letras en
.streamlit/config.toml; el resto de estilos en el CSS de abajo.
"""

import csv
import html
import io
import json
import os
import sys
import time
from datetime import datetime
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
PRUEBAS = ["gota", "sold", "desg", "timken", "flama", "ivis"]
CAMPOS = ["nombre", "nlgi", "espesante", "aceite_base", "visc", "tmin", "tmax", "nsf",
          *[f"{c}_{s}" for c in PRUEBAS for s in "vt"]]
K_MAX = 10  # el tablero recibe los 10 mejores y muestra 3, 5 o 10 sin volver a calcular

# Paleta Pantone (hex = aproximaciones de pantalla; ver .streamlit/config.toml)
TINTA, ACERO, GRIS = "#101820", "#333F48", "#919494"        # Black 6 C · 432 C · gris de texto secundario
LIENZO, SUPERFICIE, LINEA = "#F0EEE9", "#FFFFFF", "#D9D9D6"  # Cloud Dancer 11-4201 · blanco · Cool Gray 1 C
CONSOLA, POZO, LINEA_OSC = "#1C262E", "#101820", "#2C333A"   # barra lateral: fondo, campos y líneas
SENAL, VERDE, ROJO = "#D69A2D", "#007749", "#AB2328"         # 7563 C · 3415 C · 7621 C
CURVA = "cubic-bezier(.2,.8,.2,1)"                           # la única curva de movimiento de toda la página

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

STATIC = Path(__file__).resolve().parent / "static"
LOGO_OSCURO = "app/static/logo.png"        # letras grises, para fondo claro
LOGO_CLARO = "app/static/logo-claro.png"   # letras claras, para la barra lateral

st.set_page_config(page_title="Recomendador Interlub", page_icon=str(STATIC / "logo.png"), layout="wide",
                   initial_sidebar_state="expanded")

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
[data-testid="stToolbarActions"], [data-testid="stMainMenu"], [data-testid="stAppDeployButton"], [data-testid="stDecoration"],
[data-testid="stStatusWidget"], #MainMenu, footer {{ display: none !important; }}
/* la cabecera de Streamlit queda invisible; solo se usa su botón para volver a abrir la consola */
header[data-testid="stHeader"] {{ background: transparent; pointer-events: none; }}
header[data-testid="stHeader"] button {{ pointer-events: auto; }}
[data-testid="stExpandSidebarButton"] {{ background: {CONSOLA} !important; color: {LIENZO} !important; border-radius: 8px; }}
[data-testid="stExpandSidebarButton"] span {{ color: {LIENZO} !important; }}
section[data-testid="stSidebar"][data-collapsed="true"] {{ transform: translateX(-100%) !important; }}
.stApp:has(section[data-testid="stSidebar"][data-collapsed="true"]) .stMain .block-container {{ padding-top: 64px; }}
/* Streamlit opaca la página mientras recalcula; aquí nada parpadea: el engrane del tablero avisa que está trabajando */
.stApp [data-stale="true"] {{ opacity: 1 !important; transition: none !important; }}
:focus-visible {{ outline: 2px solid {SENAL} !important; outline-offset: 2px; }}
.m {{ font-family: 'Geist Mono', ui-monospace, monospace; font-variant-numeric: tabular-nums slashed-zero; }}
.u {{ font-family: 'Geist Mono', ui-monospace, monospace; font-size: 11px; letter-spacing: .08em; text-transform: uppercase; }}

/* papel milimétrico detrás de los resultados */
.stMain {{ background-color: {LIENZO};
  background-image: linear-gradient(rgba(16,24,32,.05) 1px, transparent 1px),
    linear-gradient(90deg, rgba(16,24,32,.05) 1px, transparent 1px),
    linear-gradient(rgba(16,24,32,.022) 1px, transparent 1px),
    linear-gradient(90deg, rgba(16,24,32,.022) 1px, transparent 1px);
  background-size: 40px 40px, 40px 40px, 8px 8px, 8px 8px; }}
.stMain .block-container {{ max-width: 1080px; padding: 24px 40px 64px; }}
@media (max-width: 640px) {{ .stMain .block-container {{ padding: 16px 16px 48px; }} }}

/* =====================================================================  consola (barra lateral) */
section[data-testid="stSidebar"] {{ width: 384px !important; min-width: 340px !important; border-right: 0; }}
@media (max-width: 640px) {{ section[data-testid="stSidebar"] {{ width: 100vw !important; min-width: 0 !important; max-width: 100vw !important; }} }}
section[data-testid="stSidebar"] .block-container, [data-testid="stSidebarContent"] [data-testid="stSidebarUserContent"] {{
  padding: 8px 24px 28px; }}
[data-testid="stSidebarHeader"] {{ height: 8px; min-height: 0; padding: 0 12px; }}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{ gap: 16px; }}
.con-cab {{ display: flex; justify-content: space-between; align-items: center; height: 28px; margin-top: -4px; }}
.con-cab img {{ height: 20px; width: auto; display: block; }}
.con-cab span {{ font-family: 'Geist Mono', monospace; font-size: 11px; color: {GRIS}; }}
.con-tit h2 {{ font-size: 26px; font-weight: 500; letter-spacing: -.035em; line-height: 1.1; margin: 12px 0 8px;
              padding: 0; color: {LIENZO}; }}
.con-tit p {{ font-size: 13px; color: #A3A5A4; margin: 0; }}
.grupo {{ display: flex; justify-content: space-between; align-items: baseline; padding-top: 8px;
         border-top: 1px solid {LINEA_OSC}; }}
.grupo span:first-child {{ font-family: 'Geist Mono', monospace; font-size: 11px; letter-spacing: .08em;
                          text-transform: uppercase; color: {LINEA}; }}
.grupo span + span {{ font-size: 12px; color: {GRIS}; }}

/* etiquetas numeradas: 01 Tipo, 02 Grado NLGI… (el número lo pone el CSS, así siguen el orden visible) */
.st-key-ficha {{ counter-reset: campo; }}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p, [data-testid="stSidebar"] [data-testid="stWidgetLabel"] label {{
  font-size: 13px !important; font-weight: 500 !important; color: {LIENZO} !important; }}
.st-key-ficha [data-testid="stWidgetLabel"] p::before, .st-key-nsf label p::before {{
  counter-increment: campo; content: counter(campo, decimal-leading-zero);
  font-family: 'Geist Mono', monospace; font-weight: 400; font-size: 11px; color: {GRIS}; margin-right: 8px; }}
.st-key-ficha .st-key-nombre [data-testid="stWidgetLabel"] p::before {{ counter-increment: none; content: "··"; }}
.st-key-visc [data-testid="stWidgetLabel"], .st-key-tmin [data-testid="stWidgetLabel"],
.st-key-tmax [data-testid="stWidgetLabel"] {{ width: 100%; }}
.st-key-visc [data-testid="stWidgetLabel"]::after, .st-key-tmin [data-testid="stWidgetLabel"]::after,
.st-key-tmax [data-testid="stWidgetLabel"]::after {{ margin-left: auto; font-family: 'Geist Mono', monospace;
  font-size: 11px; color: {GRIS}; }}
.st-key-visc [data-testid="stWidgetLabel"]::after {{ content: "cSt"; }}
.st-key-tmin [data-testid="stWidgetLabel"]::after, .st-key-tmax [data-testid="stWidgetLabel"]::after {{ content: "°C"; }}

/* pozos: campos hundidos en la consola */
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"], [data-testid="stSidebar"] [data-testid="stNumberInputContainer"],
[data-testid="stSidebar"] [data-baseweb="select"] > div {{
  background: {POZO} !important; border: 1px solid {LINEA_OSC} !important; border-radius: 8px !important; min-height: 40px;
  box-shadow: inset 0 1px 2px rgba(16,24,32,.8); transition: border-color 180ms {CURVA}, box-shadow 180ms {CURVA}; }}
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"] *, [data-testid="stSidebar"] [data-testid="stNumberInputContainer"] *,
[data-testid="stSidebar"] [data-baseweb="select"] > div > div {{ background: transparent !important; border: none !important; }}
[data-testid="stSidebar"] input {{ font-family: 'Geist Mono', monospace !important; font-size: 15px !important;
  color: {LIENZO} !important; font-variant-numeric: tabular-nums; }}
[data-testid="stSidebar"] [data-baseweb="select"] {{ font-size: 14px; color: {LIENZO}; }}
[data-testid="stSidebar"] input::placeholder {{ color: {GRIS} !important; }}
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"]:hover, [data-testid="stSidebar"] [data-testid="stNumberInputContainer"]:hover,
[data-testid="stSidebar"] [data-baseweb="select"] > div:hover {{ border-color: #3D454C !important; }}
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"]:focus-within,
[data-testid="stSidebar"] [data-testid="stNumberInputContainer"]:focus-within,
[data-testid="stSidebar"] [data-baseweb="select"] > div:focus-within {{
  border-color: {LIENZO} !important; box-shadow: 0 0 0 3px rgba(240,238,233,.18) !important; }}
[data-testid="stSidebar"] [data-testid="stNumberInputContainer"] button {{ color: {GRIS} !important; width: 26px;
  transition: color 180ms {CURVA}; }}
[data-testid="stSidebar"] [data-testid="stNumberInputContainer"] button:hover {{ color: {LIENZO} !important; }}
[data-testid="stSidebar"] [data-testid="stTooltipIcon"] svg {{ color: {GRIS}; }}

/* interruptores: Llenar datos / Subir JSON / Autoprueba, Grasa / Aceite */
[data-testid="stSidebar"] div[data-testid="stButtonGroup"] [role="radiogroup"] {{ background: {POZO};
  border: 1px solid {LINEA_OSC}; border-radius: 10px; padding: 3px; gap: 2px; width: 100%; }}
[data-testid="stSidebar"] div[data-testid="stButtonGroup"] button {{ flex: 1 1 0; border: none !important;
  background: transparent !important; border-radius: 7px !important; min-height: 32px; height: 32px;
  box-shadow: none !important; margin: 0 !important; padding: 0 6px !important; min-width: 0;
  transition: background-color 180ms {CURVA}, color 180ms {CURVA}, box-shadow 180ms {CURVA}; }}
[data-testid="stSidebar"] div[data-testid="stButtonGroup"] button p {{ color: {LINEA} !important; font-size: 13px;
  white-space: nowrap; overflow: visible; }}
[data-testid="stSidebar"] div[data-testid="stButtonGroup"] button:hover p {{ color: {LIENZO} !important; }}
[data-testid="stSidebar"] div[data-testid="stButtonGroup"] button[aria-checked="true"] {{ background: {LIENZO} !important;
  box-shadow: 0 1px 2px rgba(16,24,32,.5) !important; }}
[data-testid="stSidebar"] div[data-testid="stButtonGroup"] button[aria-checked="true"] p {{ color: {TINTA} !important;
  font-weight: 500; }}

/* NSF: interruptor con su explicación */
.st-key-nsf, .st-key-nsf > div, .st-key-nsf label {{ width: 100% !important; }}
.st-key-nsf label {{ flex-direction: row-reverse; justify-content: space-between; min-height: 32px; }}
.st-key-nsf + [data-testid="stElementContainer"] {{ margin-top: -18px; }}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {{ font-size: 12px; color: {GRIS}; }}

/* pruebas de desempeño */
[data-testid="stSidebar"] [data-testid="stExpander"] details {{ background: transparent; border: 1px solid {LINEA_OSC};
  border-radius: 8px; }}
[data-testid="stSidebar"] [data-testid="stExpander"] summary {{ min-height: 44px; font-size: 13px; font-weight: 500;
  color: {LIENZO}; }}
[data-testid="stSidebar"] [data-testid="stExpander"] summary:hover {{ color: {LIENZO}; }}
[data-testid="stSidebar"] [data-testid="stExpander"] summary svg {{ color: {GRIS}; }}

/* confianza del cálculo */
.confianza {{ border-top: 1px solid {LINEA_OSC}; padding-top: 16px; display: flex; flex-direction: column; gap: 10px; }}
.conf-top {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; font-size: 13px;
            font-weight: 500; color: {LIENZO}; }}
.conf-top span {{ white-space: nowrap; }}
.conf-top b {{ font-weight: 500; color: {LINEA}; }}
.conf-top .m {{ font-size: 12px; font-weight: 400; color: {LINEA}; }}
.conf-barra {{ height: 4px; border-radius: 2px; background: {POZO}; overflow: hidden; }}
.conf-barra i {{ display: block; height: 4px; border-radius: 2px; background: {LIENZO}; transition: width 480ms {CURVA}; }}
.confianza p {{ font-size: 12px; color: {GRIS}; margin: 0; }}
[data-testid="stSidebar"] .stButton button {{ height: 36px; min-height: 36px; padding: 0 14px; border: 1px solid {LINEA_OSC};
  border-radius: 8px; background: transparent; color: {LIENZO}; transition: border-color 180ms {CURVA}; }}
[data-testid="stSidebar"] .stButton button:hover {{ border-color: {GRIS}; color: {LIENZO}; }}
[data-testid="stSidebar"] .stButton button p {{ font-size: 13px; font-weight: 500; }}
[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {{ background: {POZO}; border: 1px dashed {LINEA_OSC}; }}

/* =====================================================================  área principal */
.ruta {{ display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
        padding-bottom: 20px; font-size: 13px; color: {ACERO}; }}
.ruta nav {{ display: flex; align-items: center; gap: 8px; }}
.ruta nav b {{ color: {TINTA}; font-weight: 500; }}
.sec {{ display: flex; flex-direction: column; gap: 4px; margin: 28px 0 14px; }}
.sec div {{ display: flex; align-items: baseline; gap: 12px; }}
.sec .m {{ font-size: 12px; color: {ACERO}; }}
.sec h2 {{ font-size: 22px; font-weight: 500; letter-spacing: -.03em; line-height: 1.2; margin: 0; padding: 0; color: {TINTA}; }}
.sec p {{ font-size: 13px; color: {ACERO}; padding-left: 30px; margin: 0; }}
.tarjeta {{ background: {SUPERFICIE}; border: 1px solid {LINEA}; border-radius: 14px; padding: 26px 28px; }}

/* estado vacío: el instrumento en reposo */
.st-key-vacio {{ background: {SUPERFICIE}; border: 1px solid {LINEA}; border-radius: 14px; padding: 26px 28px 18px; gap: 0 !important; }}
.reposo {{ display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); gap: 28px; padding-bottom: 22px; }}
.reposo .lectura {{ font-family: 'Geist Mono', monospace; font-weight: 300; font-size: 120px; letter-spacing: -.075em;
                   line-height: .8; color: {LINEA}; margin: 14px 0 0; }}
.reposo h3 {{ font-size: 22px; font-weight: 500; letter-spacing: -.03em; margin: 22px 0 8px; padding: 0; }}
.reposo p {{ font-size: 14px; color: {ACERO}; margin: 0; }}
@media (max-width: 760px) {{ .reposo {{ grid-template-columns: 1fr; gap: 0; }} .reposo .lectura {{ font-size: 84px; }} }}
.st-key-vacio .stButton button {{ width: 100%; background: transparent; border: 0; border-top: 1px solid {LINEA};
  border-radius: 0; min-height: 56px; padding: 10px 4px; justify-content: flex-start; box-shadow: none;
  transition: background-color 180ms {CURVA}, padding 180ms {CURVA}; }}
.st-key-vacio .stButton button > div, .st-key-vacio .stButton button > div > span {{ display: flex; justify-content: flex-start; width: 100%; }}
.st-key-vacio .stButton button [data-testid="stMarkdownContainer"] {{ text-align: left; width: 100%; }}
.st-key-vacio .stButton button p {{ font-size: 13px; color: {ACERO}; text-align: left; white-space: normal; }}
.st-key-vacio .stButton button p strong {{ font-family: 'Geist Mono', monospace; font-size: 14px; font-weight: 500; color: {TINTA}; }}
.st-key-vacio .stButton button:hover {{ background: rgba(16,24,32,.04); padding-left: 12px; }}
.st-key-vacio [data-testid="stElementContainer"] {{ margin: 0; }}

/* avisos */
.aviso {{ display: grid; grid-template-columns: 20px minmax(0, 1fr); gap: 12px; padding: 12px 0;
         border-top: 1px solid {LINEA}; border-bottom: 1px solid {LINEA}; font-size: 13px; color: {ACERO}; margin: 0 0 8px; }}
.aviso b {{ display: block; font-size: 14px; font-weight: 500; color: {TINTA}; }}
.aviso svg {{ margin-top: 3px; }}

/* catálogo faltante */
.st-key-panel_catalogo {{ background: {SUPERFICIE}; border: 1px solid {LINEA} !important; border-radius: 14px; padding: 26px 28px !important; }}
.panel-titulo {{ font-size: 22px; font-weight: 500; letter-spacing: -.03em; margin: 0 0 6px; }}
.panel-sub {{ color: {ACERO}; font-size: 13px; margin: 0 0 .4rem; line-height: 1.5; }}

/* producto nuevo: ficha de desarrollo */
.nuevo {{ background: {SUPERFICIE}; border: 1px solid {LINEA}; border-radius: 14px; overflow: hidden; }}
.nuevo-cab {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 22px 28px 18px;
             border-bottom: 1px solid {LINEA}; }}
.nuevo-cab h3 {{ font-family: 'Geist Mono', monospace; font-size: 26px; font-weight: 400; letter-spacing: -.05em;
                line-height: 1.05; margin: 6px 0 0; padding: 0; }}
.nuevo-tag {{ display: inline-flex; align-items: center; gap: 7px; height: 26px; padding: 0 10px; border-radius: 13px;
             background: {TINTA}; color: {LIENZO}; font-size: 12px; font-weight: 500; white-space: nowrap; }}
.nuevo-tag::before {{ content: ""; width: 6px; height: 6px; border-radius: 50%; background: {SENAL}; box-shadow: 0 0 0 1.5px {LIENZO}; }}
.nuevo-cuerpo {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }}
.nuevo-cuerpo > div {{ padding: 18px 28px 22px; }}
.nuevo-cuerpo > div + div {{ border-left: 1px solid {LINEA}; }}
@media (max-width: 760px) {{ .nuevo-cuerpo {{ grid-template-columns: 1fr; }} .nuevo-cuerpo > div + div {{ border-left: 0; border-top: 1px solid {LINEA}; }} }}
.nuevo h4 {{ margin: 0 0 8px; padding: 0; }}
.nuevo h4.u {{ font-size: 11px !important; font-weight: 400 !important; color: {ACERO}; letter-spacing: .08em; line-height: 1.4; }}
.nuevo ul {{ margin: 0; padding-left: 1.1rem; font-size: 14px; }} .nuevo li {{ margin: .3rem 0; }}
.nuevo li::marker {{ color: {SENAL}; }}
.stApp table.req th, .stApp table.req td {{ border-top: 0; border-left: 0; border-right: 0; }}
table.req {{ width: 100%; border-collapse: collapse; font-size: 13px; border: 0; }}
table.req th {{ text-align: left; font-weight: 400; color: {ACERO}; width: 48%; padding: 8px 0; border-bottom: 1px solid {LINEA}; vertical-align: top; }}
table.req td {{ padding: 8px 0; border-bottom: 1px solid {LINEA}; font-family: 'Geist Mono', monospace; font-size: 13px; }}
.base {{ display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }}
.base .codigo-base {{ font-family: 'Geist Mono', monospace; font-size: 20px; letter-spacing: -.04em; }}
details.mas summary {{ cursor: pointer; color: {TINTA}; font-size: 13px; font-weight: 500; margin-top: 10px;
                      width: fit-content; transition: color 180ms {CURVA}; }}
details.mas summary:hover {{ color: {ACERO}; }}
details.ayuda summary {{ list-style: none; color: {ACERO}; font-weight: 400; font-size: 12px; margin-top: 6px; }}
details.ayuda summary::-webkit-details-marker {{ display: none; }}
details.ayuda summary::before {{ content: "?"; display: inline-grid; place-items: center; width: 16px; height: 16px;
  border-radius: 50%; border: 1px solid {LINEA}; font-family: 'Geist Mono', monospace; font-size: 10px; margin-right: 6px; }}
[data-testid="stSidebar"] details.ayuda summary {{ color: {GRIS}; }}
[data-testid="stSidebar"] details.ayuda summary::before {{ border-color: {LINEA_OSC}; }}
details.ayuda p {{ margin: 6px 0 0; max-width: 62ch; }}

/* botones del área principal */
.stMain .stDownloadButton button {{ height: 36px; min-height: 36px; padding: 0 14px; background: {TINTA}; color: {LIENZO};
  border: 1px solid {TINTA}; border-radius: 8px; transition: background-color 180ms {CURVA}, transform 120ms {CURVA}; }}
.stMain .stDownloadButton button:hover {{ background: {ACERO}; color: {LIENZO}; border-color: {ACERO}; }}
.stMain .stDownloadButton button:active {{ transform: translateY(1px); }}
.stMain .stDownloadButton button p {{ color: {LIENZO}; font-size: 13px; font-weight: 500; }}

/* cómo decide y pie */
.stMain [data-testid="stExpander"] details {{ background: {SUPERFICIE}; border: 1px solid {LINEA}; border-radius: 14px; }}
.stMain [data-testid="stExpander"] summary {{ font-weight: 500; }}
.stMain [data-testid="stExpander"] li, .stMain [data-testid="stExpander"] p {{ font-size: 14px; }}
.pie {{ display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; color: {ACERO};
       font-size: 12px; border-top: 1px solid {LINEA}; margin-top: 2rem; padding-top: 1rem; }}

@media (prefers-reduced-motion: reduce) {{ .stApp * {{ transition: none !important; }} }}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ------------------------------------------------------------------ utilidades

def e(x):
    return html.escape(str(x))


ICONOS = {
    "ok": '<svg width="13" height="13" viewBox="0 0 14 14" fill="none" stroke="#007749" stroke-width="1.8" aria-hidden="true"><path d="M2.5 7.5 5.5 10.5 11.5 3.5"/></svg>',
    "no": '<svg width="13" height="13" viewBox="0 0 14 14" fill="none" stroke="#AB2328" stroke-width="1.8" aria-hidden="true"><path d="M3 3l8 8M11 3l-8 8"/></svg>',
    "ambar": '<svg width="13" height="13" viewBox="0 0 14 13" fill="none" stroke="#D69A2D" stroke-width="1.6" aria-hidden="true"><path d="M7 1.5 12.8 11.8H1.2z"/></svg>',
    "info": '<svg width="13" height="13" viewBox="0 0 14 14" fill="none" stroke="#333F48" stroke-width="1.5" aria-hidden="true"><circle cx="7" cy="7" r="5.5"/><path d="M7 6.2v3.6M7 4.2v.1"/></svg>',
}


def nota(texto, tipo="info", titulo=""):
    icono = {"rojo": ICONOS["no"], "ambar": ICONOS["ambar"]}.get(tipo, ICONOS["info"])
    cab = f"<b>{e(titulo)}</b>" if titulo else ""
    st.markdown(f'<div class="aviso">{icono}<span>{cab}{texto}</span></div>', unsafe_allow_html=True)


def seccion(num, titulo, sub=""):
    st.markdown(f'<div class="sec"><div><span class="m">{num}</span><h2>{e(titulo)}</h2></div>'
                + (f"<p>{sub}</p>" if sub else "") + "</div>", unsafe_allow_html=True)


def ruta(nombre, estado):
    st.markdown(f'<div class="ruta"><nav><span>{e(nombre)}</span><span aria-hidden="true">›</span>'
                f'<b>Resultados</b></nav><span class="m">{e(estado)}</span></div>', unsafe_allow_html=True)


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


def insignia(p):
    return "Directo" if p >= 0.75 else ("Requiere ajuste" if p >= 0.5 else "Revisar")


def nivel(p):
    return "ok" if p >= 0.75 else ("mid" if p >= 0.5 else "bad")


def descripcion(prod):
    """'Complejo de litio · Mineral · NSF H1': lo que identifica a un producto en una línea."""
    partes = [str(prod[c]).capitalize() for c in ("espesante", "aceite_base") if pd.notna(prod.get(c))]
    if not partes:
        visc = prod.get("viscosidad_a_40c_cst")
        if pd.notna(visc):
            partes.append(f"ISO VG {visc:g}")
    if prod.get("tiene_registro_nsf") in (True, np.True_):
        partes.append("NSF H1")
    return " · ".join(partes)


def _y(cosas):
    return cosas[0] if len(cosas) == 1 else ", ".join(cosas[:-1]) + " y " + cosas[-1]


def resumen(nombre_ficha, props):
    """La frase del encabezado: qué tanto cumple y qué revisar antes de proponerlo. Lista de (texto, negrita)."""
    medidas = [p for p in props if p["estado"] != "sin"]
    ok = sum(p["estado"] == "ok" for p in medidas)
    partes = [("Sustituye a ", False), (nombre_ficha, True),
              (f". Cumple {ok} de las {len(medidas)} propiedades medidas.", False)]
    revisar = [(f"{p['propiedad']}", f" ({p['diferencia']})") for p in medidas if p["estado"] in ("no", "cerca")]
    revisar += [(f"cambio de {p['propiedad'].lower()}", "") for p in medidas if p["estado"] == "cambio"]
    if not revisar:
        return partes + [(" No hay nada fuera de tolerancia.", False)]
    partes.append((" Antes de proponerla, revisa ", False))
    for i, (nombre, extra) in enumerate(revisar):
        if i:
            partes.append((" y " if i == len(revisar) - 1 else ", ", False))
        if nombre.startswith("cambio"):
            partes += [("el ", False), (nombre, True)]
        else:
            partes += [(nombre, True), (extra, False)]
    return partes + [(".", False)]


def antes_de_proponer(props, fila):
    """Lo que el cliente va a preguntar: cambios de compuesto, lo que no cumple, lo que falta."""
    out = []
    for p in props:
        if p["estado"] == "cambio":
            nombre = p["propiedad"].lower()
            out.append({"tipo": "cambio", "titulo": f"Cambio de {nombre}",
                        "texto": f"Cambia el {nombre} ({p['ficha']} → {p['interlub']}). Si el equipo ya tiene otra "
                                 "grasa o aceite, hay que limpiar o purgar, o probar la compatibilidad."})
    for p in props:
        if p["estado"] in ("no", "cerca"):
            if p["a"] is not None and p["b"] is not None:
                lado = "por debajo" if p["b"] < p["a"] else "por encima"
            else:
                lado = "no cumple"
            fuera = "Está fuera de tolerancia." if p["estado"] == "no" else "Queda cerca, pero fuera de la banda."
            out.append({"tipo": p["estado"], "titulo": f"{p['propiedad']} {lado}",
                        "texto": f"{p['interlub']} contra {p['ficha']} de la ficha ({p['diferencia']}). {fuera}"})
    for p in props:
        if p["estado"] == "sin":
            out.append({"tipo": "sin", "titulo": "Dato faltante",
                        "texto": f"{p['propiedad']}: el catálogo de Interlub no lo trae, así que no entra al cálculo."})
    if fila["cobertura"] < 0.6:
        out.append({"tipo": "sin", "titulo": "Comparación parcial",
                    "texto": f"Solo se pudo comparar el {fila['cobertura'] * 100:.0f}% de los datos de tu ficha. "
                             "Confírmalo con la ficha completa del producto."})
    return out


def texto_resumen(nombre_ficha, codigo, pct, props, antes):
    lineas = [f"Recomendador Interlub · sustituto para {nombre_ficha}",
              f"{codigo}: {pct:.1f} % de parecido ({veredicto(pct / 100).lower()}).", ""]
    lineas += [f"- {p['propiedad']}: ficha {p['ficha']}, Interlub {p['interlub']} ({p['diferencia']})"
               for p in props if p["id"] != "familia"]
    if antes:
        lineas += ["", "Antes de proponerla:"] + [f"- {a['titulo']}: {a['texto']}" for a in antes]
    lineas += ["", "Recomendación orientativa: confírmala con el equipo técnico."]
    return "\n".join(lineas)


def filas_csv(recs, nombre_ficha):
    """Encabezado y filas del CSV de descarga (el tablero arma el archivo con las que se estén viendo)."""
    df = recs.drop(columns="detalle").assign(ficha=nombre_ficha)
    salida = io.StringIO()
    csv.writer(salida, lineterminator="\n").writerows([df.columns.tolist(), *df.astype(str).values.tolist()])
    lineas = salida.getvalue().strip("\n").split("\n")
    return lineas[0], lineas[1:]


def datos_tablero(ficha, recs, cat, notas, segundos, n_filtrados):
    """Todo lo que dibuja el tablero, ya calculado y en texto (sin HTML)."""
    nombre = str(ficha["nombre_producto"])
    f = R._con_nlgi(ficha.to_frame().T).iloc[0]
    info = R._con_nlgi(cat)
    items = []
    for i, fila in recs.iterrows():
        p = float(fila["puntaje"])
        props = R.propiedades(f, info.loc[i])
        antes = antes_de_proponer(props, fila)
        items.append({
            "codigo": str(fila["codigoproducto"]), "pct": round(p * 100, 1), "nivel": nivel(p),
            "veredicto": veredicto(p), "insignia": insignia(p), "descripcion": descripcion(info.loc[i]),
            "props": props, "resumen": resumen(nombre, props), "antes": antes,
            "texto": texto_resumen(nombre, str(fila["codigoproducto"]), p * 100, props, antes),
        })
    cab, lineas = filas_csv(recs, nombre)
    return {
        "titular": titular(float(recs["puntaje"].iloc[0])), "firma": nombre, "referencia": nombre,
        "items": items, "notas": notas, "filtrados": n_filtrados, "segundos": round(segundos, 2),
        "fecha": datetime.now().strftime("%d %b %Y · %H:%M").lower(), "tolerancias": "Propuesta del equipo",
        "csv": {"cabecera": cab, "filas": lineas},
    }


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


def sin_dato(valor):
    """En la consola, lo que la ficha no dice se ve como un campo vacío (—), igual que los números."""
    return "—" if valor == NO_SE else str(valor).capitalize()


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


# ------------------------------------------------------------------ consola: captura de la ficha

def ayuda(titulo, texto):
    """Explicación que queda plegada hasta que alguien la pide."""
    return f'<details class="mas ayuda"><summary>{titulo}</summary><p class="panel-sub">{texto}</p></details>'


def grupo(texto, derecha=""):
    st.markdown(f'<div class="grupo"><span>{texto}</span><span>{e(derecha)}</span></div>', unsafe_allow_html=True)


def numero(etiqueta, clave, paso, **kw):
    return st.number_input(etiqueta, value=None, step=paso, key=clave, placeholder="—", format="%g", **kw)


def campo_con_tipo(etiqueta, clave, paso=1.0):
    """Número opcional + si la ficha lo da como valor exacto, mínimo (>) o máximo (<)."""
    c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
    with c1:
        valor = numero(etiqueta, f"{clave}_v", paso)
    tipo = c2.selectbox(f"Cómo lo dice la ficha ({etiqueta})", ["Exacto", "Al menos (>)", "Menos de (<)"],
                        key=f"{clave}_t", label_visibility="collapsed")
    return valor, {"Exacto": "=", "Al menos (>)": ">", "Menos de (<)": "<"}[tipo]


def confianza(ficha, es_grasa):
    """Qué tan confiable será la comparación según los datos clave que trae la ficha."""
    claves = [("temperatura", pd.notna(ficha.get("temperatura_de_servicio_c_max"))
               or pd.notna(ficha.get("temperatura_de_servicio_c_min"))),
              ("viscosidad", pd.notna(ficha.get("viscosidad_del_aceite_base_a_40c_cst"))
               or pd.notna(ficha.get("viscosidad_a_40c_cst")))]
    if es_grasa:
        claves.insert(0, ("grado NLGI", pd.notna(ficha.get("grado_nlgi_por_penetracion"))))
    n, total = sum(ok for _, ok in claves), len(claves)
    nivel_ = "alta" if n == total else ("media" if n >= total - 1 and n > 0 else "baja")
    faltan = [nombre for nombre, ok in claves if not ok]
    consejo = ("Tienes los datos clave." if not faltan else
               f"Falta {_y(faltan)}. " + ("Agrégalo para afinar el resultado." if nivel_ == "media" else
                                          "Con pocos datos el resultado es solo orientativo."))
    return (f'<div class="confianza"><div class="conf-top"><span>Confianza del cálculo <b>{nivel_}</b></span>'
            f'<span class="m">{n} de {total} datos clave</span></div>'
            f'<div class="conf-barra" role="progressbar" aria-label="Datos clave" aria-valuenow="{n}" '
            f'aria-valuemin="0" aria-valuemax="{total}"><i style="width:{n / total * 100:.1f}%"></i></div>'
            f'<p>{e(consejo)}</p></div>')


def formulario(cat):
    """La ficha campo por campo. Devuelve la ficha apenas hay algún dato técnico: las recomendaciones salen solas."""
    grupo("Identidad")
    nombre = st.text_input("Producto de referencia", placeholder="Nombre en la ficha", key="nombre")
    if st.session_state.get("familia") not in ("grasa", "aceite"):
        st.session_state["familia"] = "grasa"
    familia = st.segmented_control("Tipo", ["grasa", "aceite"], key="familia",
                                   format_func=str.capitalize, width="stretch") or "grasa"
    es_grasa = familia == "grasa"

    grupo("Composición")
    espesante = nlgi = NO_SE
    if es_grasa:
        a, b = st.columns(2)
        nlgi = a.selectbox("Grado NLGI", [NO_SE, *NLGI], key="nlgi", format_func=sin_dato,
                           help="Qué tan dura es la grasa: 000 es casi líquida y 6 es la más dura.")
        espesante = b.selectbox("Espesante", [NO_SE, *opciones(cat, "espesante")], key="espesante",
                                format_func=sin_dato)
    base = st.selectbox("Aceite base", [NO_SE, *opciones(cat, "aceite_base")], key="aceite_base",
                        format_func=sin_dato)

    grupo("Operación")
    visc = numero("Viscosidad a 40 °C", "visc", 10.0, min_value=0.0,
                  help="En grasas, la del aceite base. Tolerancia: ±18 % (menos de medio grado ISO VG).")
    a, b = st.columns(2)
    with a:
        tmin = numero("Temp. mínima", "tmin", 5.0)
    with b:
        tmax = numero("Temp. máxima", "tmax", 5.0)
    nsf = st.toggle("Requiere NSF H1", key="nsf", help="Solo se recomiendan productos Interlub con registro NSF.")
    st.caption("Contacto incidental con alimentos")

    capturadas = sum(st.session_state.get(f"{c}_v") is not None for c in PRUEBAS)
    grupo("Pruebas de desempeño", f"{capturadas} de {len(PRUEBAS)} capturadas")
    with st.expander("Gota, 4 bolas, Timken, flama, IV"):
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
    return (ficha if hay else None), (confianza(ficha, es_grasa) if hay else "")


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


def consola(cat):
    """Barra lateral: el logo, el modo de captura y la ficha. Devuelve la ficha (o None)."""
    with st.sidebar:
        st.markdown(f'<div class="con-cab"><img src="{LOGO_CLARO}" alt="Interlub"><span>Recomendador</span></div>'
                    '<div class="con-tit"><h2>Ficha de la competencia</h2>'
                    '<p>Captura lo que traiga la ficha. Los resultados se actualizan solos.</p></div>',
                    unsafe_allow_html=True)
        if st.session_state.get("modo") not in MODOS:
            st.session_state["modo"] = MODOS[0]
        modo = st.segmented_control("Cómo quieres dar la ficha", MODOS, key="modo",
                                    label_visibility="collapsed", width="stretch") or MODOS[0]
        medidor = ""
        with st.container(key="ficha"):
            if modo == MODOS[0]:
                ficha, medidor = formulario(cat)
            elif modo == MODOS[1]:
                ficha = subir_json()
            else:
                ficha = producto_interlub(cat)
        if medidor:
            st.markdown(medidor, unsafe_allow_html=True)
        st.button("Limpiar ficha", key="limpiar", on_click=limpiar)
    return ficha


# ------------------------------------------------------------------ resultados

def tarjeta_nuevo(ficha, prop, hay_recs):
    intro = ("Ningún producto Interlub cumple con lo que pide la ficha. Esta es la especificación de un producto "
             "nuevo que sí lo haría, para revisarla con el equipo de desarrollo." if not hay_recs else
             "Ningún producto Interlub es un sustituto directo. Si conviene tener uno, esta es la especificación de "
             "un producto nuevo, para revisarla con el equipo de desarrollo.")
    req = "".join(f'<tr><th scope="row">{e(r["propiedad"])}</th><td>{e(r["valor"])}</td></tr>' for r in prop["requisitos"])
    partida = ""
    if prop["base"] is not None:
        parecido = (f'<span class="panel-sub m">hoy se parece {prop["base_puntaje"] * 100:.1f} %</span>'
                    if prop["base_puntaje"] is not None else "")
        partida = (f'<h4 class="u">De qué producto partir</h4><div class="base"><span class="codigo-base">'
                   f'{e(prop["base"])}</span>{parecido}</div>'
                   + ayuda("¿Por qué este?", "Es el producto Interlub más cercano en lo demás, así que su fórmula es "
                           "el mejor punto de partida."))
        if prop["cambios"]:
            partida += ('<h4 class="u" style="margin-top:18px">Qué hay que cambiarle</h4><ul>'
                        + "".join(f"<li>{e(c)}</li>" for c in prop["cambios"]) + "</ul>")
    if prop["pistas"]:
        partida += ('<details class="mas"><summary>Qué muestra el catálogo</summary><ul>'
                    + "".join(f"<li>{e(c)}</li>" for c in prop["pistas"]) + "</ul></details>")
    return (f'<div class="nuevo"><div class="nuevo-cab"><div><span class="u" style="color:{ACERO}">Especificación '
            f'para sustituir a {e(ficha["nombre_producto"])}</span><h3>Producto nuevo</h3>'
            f'{ayuda("¿Por qué un producto nuevo?", intro)}</div><span class="nuevo-tag">Por desarrollar</span></div>'
            f'<div class="nuevo-cuerpo"><div><h4 class="u">Lo que debe cumplir</h4><table class="req"><tbody>{req}'
            f'</tbody></table></div><div>{partida}</div></div></div>')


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


def mostrar_nuevo(ficha, cat, recs, num_sec):
    prop = R.propuesta_nuevo(ficha, cat, recs)
    seccion(num_sec, "Producto nuevo", "Ninguno llega a sustituto directo. Esto es lo que tendría que cumplir uno.")
    st.markdown(tarjeta_nuevo(ficha, prop, not recs.empty), unsafe_allow_html=True)
    st.download_button("Descargar especificación", texto_especificacion(ficha, prop).encode("utf-8"),
                       file_name="especificacion_producto_nuevo.txt", mime="text/plain", key="desc_nuevo",
                       icon=":material/download:")


def mostrar(ficha, cat):
    t0 = time.perf_counter()
    recs, avisos = R.recomendar(ficha, cat, k=K_MAX)
    n_cand = next((a for a in avisos if a.startswith("Quedan")), "")
    notas = [a for a in avisos if not a.startswith("Quedan")]
    filtrados = int(n_cand.split()[1]) if n_cand else len(recs)

    if recs.empty:
        ruta(ficha["nombre_producto"], "Sin candidatos")
        for a in notas:
            nota(e(a))
        nota("Ningún producto Interlub cumple con el tipo de producto, la temperatura de uso y, si aplica, el "
             "grado alimenticio. Abajo está la especificación de un producto nuevo que sí cumpliría.", "ambar",
             "Sin candidatos")
        mostrar_nuevo(ficha, cat, recs, "01")
        return

    datos = datos_tablero(ficha, recs, cat, notas, time.perf_counter() - t0, filtrados)
    _tablero(data=datos, key="tablero", height="content")
    if R.necesita_nuevo(recs):
        mostrar_nuevo(ficha, cat, recs, "06")


def estado_vacio():
    ruta("Ficha nueva", "En espera")
    with st.container(key="vacio"):
        st.markdown('<div class="reposo"><div><span class="u" style="color:#333F48">Parecido con la ficha</span>'
                    '<p class="lectura" aria-hidden="true">--.-</p></div>'
                    '<div><h3>Aquí aparecen los sustitutos</h3><p>Llena al menos un dato de la ficha en la consola '
                    'de la izquierda o empieza con un ejemplo. El cálculo se hace solo, sin botón.</p></div></div>',
                    unsafe_allow_html=True)
        for i, (nombre, ej) in enumerate(EJEMPLOS.items()):
            st.button(f"**{i + 1:02d}  {nombre}**  \n{ej['desc']}", key=f"ej_{i}", on_click=cargar_ejemplo,
                      args=(nombre,), width="stretch")


# ------------------------------------------------------------------ página

def main():
    cat = catalogo_local()
    ficha = consola(cat)

    if cat is None:
        ruta("Sin catálogo", "En espera")
        with st.container(border=True, key="panel_catalogo"):
            st.markdown('<p class="panel-titulo">Falta el catálogo de Interlub</p>'
                        '<p class="panel-sub">Sin él puedes llenar la ficha, pero no hay con qué compararla. '
                        'Súbelo aquí o ponlo en data/processed/ para que se cargue solo.</p>',
                        unsafe_allow_html=True)
            cat = catalogo_subido()
            if cat is not None:
                st.rerun()
    elif ficha is None:
        estado_vacio()
    else:
        mostrar(ficha, cat)

    st.markdown('<div style="height:28px"></div>', unsafe_allow_html=True)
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
            "En la tabla de propiedades, la banda ámbar es el rango de valores Interlub con el que esa propiedad "
            "cumple. Los datos que la ficha no trae no restan, pero si se comparó poco la página lo dice. Las "
            "tolerancias son una propuesta del equipo y deben validarse con Interlub."
        )
    st.markdown('<div class="pie"><span>Proyecto del reto MA2003B para Interlub.</span>'
                '<span>Recomendaciones orientativas: confírmalas con el equipo técnico antes de cambiar de producto.'
                '</span></div>', unsafe_allow_html=True)


main()
