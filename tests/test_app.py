"""Pruebas de la página web (app/app.py) simulando a una persona, con el catálogo ficticio de tests/datos/."""

import json
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
CATALOGO = str(Path(__file__).parent / "datos" / "interlub_ejemplo.csv")


@pytest.fixture(autouse=True)
def catalogo_de_prueba(monkeypatch):
    monkeypatch.setenv("INTERLUB_CSV", CATALOGO)


def abrir():
    return AppTest.from_file(str(RAIZ / "app" / "app.py"), default_timeout=30).run()


def tablero(at):
    """Datos que recibe el tablero animado de resultados (el componente; su HTML lo dibuja el navegador)."""
    for el in at.get("bidi_component"):
        if el.proto.component_name == "tablero_interlub":
            return json.loads(el.proto.json)
    return {"items": []}


def codigos(at):
    return [i["codigo"] for i in tablero(at)["items"]]


def texto(at):
    return " ".join([m.value for m in at.markdown] + [json.dumps(tablero(at), ensure_ascii=False)])


def test_abre_sin_errores():
    at = abrir()
    assert not at.exception
    assert "Ficha de la competencia" in texto(at)
    assert "Aquí aparecen los sustitutos" in texto(at)


def test_recomienda_solo_al_llenar_datos():
    at = abrir()
    assert not codigos(at)  # sin datos no recomienda
    at.selectbox(key="espesante").set_value("complejo de litio")
    at.selectbox(key="nlgi").set_value("2")
    at.number_input(key="visc").set_value(220.0)
    at.number_input(key="tmin").set_value(-20.0)
    at.number_input(key="tmax").set_value(150.0)
    at.text_input(key="nombre").set_value("Mi grasa")
    at.run()  # sin botón: con solo cambiar los datos ya recomienda
    assert not at.exception and not at.error
    assert codigos(at)[0] == "G-LITIO-2"
    assert tablero(at)["referencia"] == "Mi grasa"
    assert tablero(at)["titular"] == "Te recomendamos"
    primero = tablero(at)["items"][0]
    assert primero["props"][0]["id"] == "familia" and primero["texto"].startswith("Recomendador Interlub")
    assert tablero(at)["csv"]["filas"]


def test_se_actualiza_al_cambiar_un_dato():
    at = abrir()
    at.selectbox(key="nlgi").set_value("2")
    at.number_input(key="tmax").set_value(150.0)
    at.run()
    antes = codigos(at)
    at.selectbox(key="nlgi").set_value("1").run()
    assert codigos(at)[0] == "G-LITIO-1" and codigos(at) != antes


def test_aceite_oculta_campos_de_grasa():
    at = abrir()
    assert any(s.key == "nlgi" for s in at.selectbox)
    at.button_group(key="familia").set_value("aceite").run()
    assert not any(s.key in ("nlgi", "espesante") for s in at.selectbox)
    assert not at.exception


def test_sin_datos_no_recomienda():
    at = abrir()
    assert not at.exception and not codigos(at)
    assert "Llena al menos un dato" in texto(at)


def test_grado_alimenticio_solo_nsf():
    at = abrir()
    at.number_input(key="tmax").set_value(150.0)
    at.toggle(key="nsf").set_value(True).run()
    assert codigos(at) == ["G-ALIM-2"]


def test_sin_resultados_explica():
    at = abrir()
    at.number_input(key="tmax").set_value(900.0).run()
    assert not at.exception
    assert "Ningún producto Interlub cumple" in texto(at)


def test_producto_interlub_sale_primero():
    at = abrir()
    at.button_group(key="modo").set_value("Autoprueba").run()
    at.selectbox(key="prueba").set_value("G-SULF-2").run()
    assert not at.exception
    assert codigos(at)[0] == "G-SULF-2"


def test_sin_catalogo_el_panel_sigue_visible(monkeypatch):
    monkeypatch.setenv("INTERLUB_CSV", str(Path(__file__).parent / "datos" / "no_existe.csv"))
    at = abrir()
    assert not at.exception
    assert any(s.key == "espesante" for s in at.selectbox)  # el panel está, con opciones por defecto
    at.number_input(key="tmax").set_value(150.0).run()
    assert not at.exception
    assert "Falta el catálogo de Interlub" in texto(at)
    assert not codigos(at)


FICHA_JSON = Path(__file__).parent / "datos" / "ficha_ejemplo.json"


def componente(at, nombre):
    return next((json.loads(el.proto.json) for el in at.get("bidi_component")
                 if el.proto.component_name == nombre), None)


def subir(at, nombre, contenido):
    at.button_group(key="modo").set_value("Subir JSON").run()
    at.file_uploader[0].set_value((nombre, contenido.encode("utf-8"), "application/json")).run()


def test_subir_json_de_ficha():
    at = abrir()
    at.button_group(key="modo").set_value("Subir JSON").run()
    assert not at.exception
    assert "Guarda su respuesta como .json" in texto(at)


def test_subir_json_trae_boton_para_copiar_el_prompt():
    at = abrir()
    at.button_group(key="modo").set_value("Subir JSON").run()
    datos = componente(at, "copiar_prompt")
    assert datos and datos["texto"].startswith("Actúa como analista de datos técnicos")
    assert "```" not in datos["texto"]


@pytest.mark.parametrize("forma", ["lista", "bloque", "sueltos", "envuelto"])
def test_subir_json_con_varios_productos(forma):
    registros = json.loads(FICHA_JSON.read_text(encoding="utf-8"))
    contenido = {
        "lista": json.dumps(registros),
        "bloque": "Aquí está el JSON:\n```json\n" + json.dumps(registros, indent=2) + "\n```",
        "sueltos": ",\n".join(json.dumps(r) for r in registros),
        "envuelto": json.dumps({"productos": registros}),
    }[forma]
    at = abrir()
    subir(at, "ficha.json", contenido)
    assert not at.exception
    assert len(at.selectbox(key="json_producto").options) == 3
    at.selectbox(key="json_producto").set_value("1:1").run()
    assert tablero(at)["referencia"] == "FICTIFOOD 2"


def test_avisa_si_no_pudo_leer_todos_los_productos():
    registros = json.loads(FICHA_JSON.read_text(encoding="utf-8"))
    roto = json.dumps(registros[0]) + ",\n" + json.dumps(registros[1])[:-1] + ",}"  # coma de más en el segundo
    at = abrir()
    subir(at, "ficha.json", roto)
    assert not at.exception
    assert "solo se pudieron leer 1 de los 2 productos" in texto(at)


def test_respuesta_cortada_rescata_lo_completo():
    completo = json.dumps(json.loads(FICHA_JSON.read_text(encoding="utf-8")), indent=2)
    corte = completo.index('"valor": "> 260"') + len('"valor": "> 2')  # se corta a la mitad del punto de gota
    at = abrir()
    subir(at, "gemini-code.json", completo[:corte])
    assert not at.exception
    assert "Respuesta cortada" in texto(at)
    assert at.selectbox(key="json_producto").options == ["FICTIGRASA EP 2 (incompleto)"]
    gota = next((p for p in tablero(at)["items"][0]["props"] if p["id"].startswith("punto_de_gota")), None)
    assert gota is None or gota["ficha"] == "—"  # nunca se queda con un valor a medias ("> 2")


def test_cambiar_de_modo_conserva_lo_capturado():
    at = abrir()
    at.number_input(key="tmax").set_value(150.0)
    at.selectbox(key="nlgi").set_value("2").run()
    subir(at, "ficha.json", FICHA_JSON.read_text(encoding="utf-8"))
    at.selectbox(key="json_producto").set_value("1:1").run()
    at.button_group(key="modo").set_value("Autoprueba").run()
    at.selectbox(key="prueba").set_value("G-SULF-2").run()

    at.button_group(key="modo").set_value("Llenar datos").run()
    assert at.number_input(key="tmax").value == 150.0
    assert at.selectbox(key="nlgi").value == "2"
    at.button_group(key="modo").set_value("Subir JSON").run()
    assert at.selectbox(key="json_producto").value == "1:1"  # el archivo sigue cargado, con el producto elegido
    assert tablero(at)["referencia"] == "FICTIFOOD 2"
    at.button_group(key="modo").set_value("Autoprueba").run()
    assert at.selectbox(key="prueba").value == "G-SULF-2"


def test_otro_archivo_se_suma_a_los_anteriores():
    at = abrir()
    subir(at, "ficha.json", FICHA_JSON.read_text(encoding="utf-8"))
    otro = json.loads(FICHA_JSON.read_text(encoding="utf-8"))[:1]
    otro[0]["nombre_producto"] = "OTRA GRASA 2"
    at.file_uploader[0].set_value(("otro.json", json.dumps(otro).encode("utf-8"), "application/json")).run()
    assert not at.exception
    opciones = at.selectbox(key="json_producto").options
    assert len(opciones) == 4 and opciones[-1] == "OTRA GRASA 2"
    assert tablero(at)["referencia"] == "OTRA GRASA 2"  # queda elegido el producto del archivo nuevo

    # el mismo archivo otra vez no duplica productos
    at.file_uploader[0].set_value(("otro.json", json.dumps(otro).encode("utf-8"), "application/json")).run()
    assert len(at.selectbox(key="json_producto").options) == 4

    # quitar un archivo deja los del otro
    quitar = [b for b in at.button if b.key and b.key.startswith("quitar_")]
    assert len(quitar) == 2
    quitar[0].click().run()
    assert at.selectbox(key="json_producto").options == ["OTRA GRASA 2"]


def test_quitar_todos_los_archivos():
    at = abrir()
    subir(at, "ficha.json", FICHA_JSON.read_text(encoding="utf-8"))
    assert at.button(key="limpiar").label == "Quitar todos los archivos"
    at.button(key="limpiar").click().run()
    assert not at.exception
    assert not any(s.key == "json_producto" for s in at.selectbox)
    assert len(at.file_uploader) == 1


def test_avisa_cambio_de_espesante():
    at = abrir()
    at.selectbox(key="espesante").set_value("poliurea")
    at.number_input(key="tmax").set_value(150.0)
    at.run()
    assert not at.exception
    assert "Cambia el espesante" in texto(at)


def test_propone_producto_nuevo_si_nadie_cumple():
    at = abrir()
    at.selectbox(key="nlgi").set_value("2")
    at.number_input(key="tmax").set_value(230.0)
    at.run()
    assert not at.exception
    assert "Especificación para sustituir" in texto(at)
    assert "De qué producto partir" in texto(at)
    assert any("especificación" in b.label.lower() for b in at.get("download_button"))
    assert 'class="caja reg"' not in texto(at)  # 6 grasas no alcanzan para la regresión


@pytest.fixture
def catalogo_grande(tmp_path, monkeypatch):
    """El catálogo de prueba repetido 10 veces con aceite base al azar y ruido en el punto de gota: 60 grasas,
    suficientes para la regresión."""
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(3)
    copias = []
    for i in range(10):
        c = pd.read_csv(CATALOGO)
        c["codigoproducto"] += f"-{i}"
        grasa = c["familia"] == "grasa"
        c.loc[grasa, "aceite_base"] = rng.choice(["mineral", "pao", "ester"], grasa.sum())
        c.loc[grasa, "punto_de_gota_c"] = (c.loc[grasa, "punto_de_gota_c"] + rng.normal(0, 5, grasa.sum())).round()
        copias.append(c)
    ruta = tmp_path / "catalogo.csv"
    pd.concat(copias).to_csv(ruta, index=False)
    monkeypatch.setenv("INTERLUB_CSV", str(ruta))


def test_producto_nuevo_dice_que_cambio_predice_la_regresion(catalogo_grande):
    at = abrir()
    at.selectbox(key="espesante").set_value("complejo de litio")
    at.selectbox(key="nlgi").set_value("2")
    at.number_input(key="visc").set_value(220.0)
    at.number_input(key="tmax").set_value(230.0)  # nadie llega: producto nuevo a partir de G-LITIO-2 (~280 °C)
    at.number_input(key="gota_v").set_value(300.0)
    at.run()
    assert not at.exception
    assert "Especificación para sustituir" in texto(at)
    assert 'class="caja reg"' in texto(at)
    assert "Regresión · punto de gota" in texto(at) and "IC 95 %" in texto(at)


@pytest.mark.parametrize(("gota", "aparece"), [(295.0, True), (265.0, False)])
def test_regresion_para_el_sustituto_si_no_llega_al_punto_de_gota(catalogo_grande, gota, aparece):
    at = abrir()
    at.selectbox(key="espesante").set_value("complejo de litio")
    at.selectbox(key="nlgi").set_value("2")
    at.number_input(key="visc").set_value(220.0)
    at.number_input(key="tmax").set_value(150.0)
    at.number_input(key="gota_v").set_value(gota)
    at.run()
    assert not at.exception
    assert "Especificación para sustituir" not in texto(at)  # hay sustituto directo
    assert ("Qué le falta a" in texto(at)) is aparece
    assert ('class="caja reg"' in texto(at)) is aparece


def test_no_propone_nuevo_si_hay_sustituto_directo():
    at = abrir()
    at.selectbox(key="espesante").set_value("complejo de litio")
    at.selectbox(key="nlgi").set_value("2")
    at.number_input(key="visc").set_value(220.0)
    at.number_input(key="tmax").set_value(150.0)
    at.run()
    assert "Especificación para sustituir" not in texto(at)


def test_ejemplo_de_un_clic():
    at = abrir()
    at.button(key="ej_0").click().run()  # grasa EP para rodamientos
    assert not at.exception
    assert at.number_input(key="tmax").value == 150.0
    assert tablero(at)["referencia"] == "Grasa EP para rodamientos"
    assert codigos(at)[0] == "G-LITIO-2"


def test_ejemplo_de_aceite_cambia_el_tipo():
    at = abrir()
    at.button(key="ej_2").click().run()  # aceite para engranes
    assert not at.exception
    assert at.button_group(key="familia").value == "aceite"
    assert codigos(at)[0] == "A-ENGR-220"


def test_limpiar_borra_la_ficha():
    at = abrir()
    at.button(key="ej_0").click().run()
    assert codigos(at)
    at.button(key="limpiar").click().run()
    assert not at.exception and not codigos(at)
    assert at.number_input(key="tmax").value is None


def test_confianza_segun_datos_clave():
    at = abrir()
    at.number_input(key="tmax").set_value(150.0).run()
    assert "Confianza del cálculo <b>baja</b>" in texto(at)
    at.selectbox(key="nlgi").set_value("2")
    at.number_input(key="visc").set_value(220.0)
    at.run()
    assert "Confianza del cálculo <b>alta</b>" in texto(at)
    assert "3 de 3 datos clave" in texto(at)


def test_tablero_trae_bandas_y_diez_opciones():
    at = abrir()
    at.button(key="ej_0").click().run()
    datos = tablero(at)
    assert 1 <= len(datos["items"]) <= 10
    estados = {p["estado"] for i in datos["items"] for p in i["props"]}
    assert estados <= {"ok", "cerca", "no", "cambio", "sin"}
    visc = next(p for p in datos["items"][0]["props"] if p["id"].startswith("viscosidad"))
    assert visc["banda"][0] < visc["a"] < visc["banda"][1]
