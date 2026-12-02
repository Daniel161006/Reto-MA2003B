// Tablero de resultados del Recomendador Interlub, diseño "Instrumento" (componente v2 de Streamlit).
//
// Streamlit vuelve a llamar esta función con cada cambio de la ficha, pero sobre el MISMO DOM. Por eso aquí no se
// redibuja todo: cada pieza que se mueve (la cifra, el vernier, los puntos de cada propiedad, los marcadores de la
// escala y las filas de la lista) conserva su nodo y se desliza del valor anterior al nuevo.
//   - la cifra cuenta y el vernier se desliza con ella, cuadro por cuadro, hasta que la décima queda alineada
//   - los puntos de la tabla y los marcadores de la escala se mueven a su nueva posición
//   - las filas de la lista se reacomodan cuando cambia el ranking (técnica FLIP)
//   - el engrane gira mientras Streamlit recalcula y frena alineado a un diente cuando llega el resultado
// Elegir otra opción, el top 3/5/10, el filtro, copiar y descargar pasan aquí, sin volver a calcular.
// Tiempos: 180 ms (hover) · 320 ms (aparecer) · 480 ms (moverse). Una sola curva, sin rebote.

const CURVA = "cubic-bezier(.2,.8,.2,1)";
const T = 480;
const RAYOS = 8; // el engrane tiene 8 rayos: frena cada 45°
const DIRECTO = 75;
const quieto = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const esMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

const esc = (x) => String(x ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const dos = (n) => String(n).padStart(2, "0");
const pct1 = (n) => `${Number(n).toFixed(1)} %`;
const limitar = (x, a, b) => Math.min(b, Math.max(a, x));
const suave = (k) => 1 - Math.pow(1 - k, 3);

const IC = {
  ok: '<svg width="12" height="12" viewBox="0 0 14 14" fill="none" stroke="var(--ok)" stroke-width="1.8" aria-hidden="true"><path d="M2.5 7.5 5.5 10.5 11.5 3.5"/></svg>',
  no: '<svg width="12" height="12" viewBox="0 0 14 14" fill="none" stroke="var(--no)" stroke-width="1.8" aria-hidden="true"><path d="M3 3l8 8M11 3l-8 8"/></svg>',
  ambar: '<svg width="12" height="12" viewBox="0 0 14 13" fill="none" stroke="var(--acc)" stroke-width="1.6" aria-hidden="true"><path d="M7 1.5 12.8 11.8H1.2z"/></svg>',
  sin: '<span class="punteado" aria-hidden="true"></span>',
  info: '<svg width="12" height="12" viewBox="0 0 14 14" fill="none" stroke="var(--steel)" stroke-width="1.5" aria-hidden="true"><circle cx="7" cy="7" r="5.5"/><path d="M7 6.2v3.6M7 4.2v.1"/></svg>',
  copiar: '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 3.5v-.5a1 1 0 0 0-1-1H3a1 1 0 0 0-1 1v6.5a1 1 0 0 0 1 1h.5"/></svg>',
  bajar: '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M8 2.5v8M4.5 7 8 10.5 11.5 7M3 13.5h10"/></svg>',
  flecha: '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M4.5 2.5 8 6l-3.5 3.5"/></svg>',
  engrane: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="6.5"/><circle cx="12" cy="12" r="2.2"/><path stroke-linecap="square" d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/></svg>',
};
const ESTADOS = { ok: ["Cumple", "ok"], cerca: ["Cerca", "ambar"], no: ["No cumple", "no"], cambio: ["Cambio", "ambar"], sin: ["Sin dato", "sin"] };
const REVISAR = new Set(["no", "cerca", "cambio"]);
const ICONO_NOTA = { cambio: IC.ambar, cerca: IC.ambar, no: IC.no, sin: IC.sin };

const cabeza = (num, id, titulo, sub, extra = "") => `
  <div class="sec-cab"><div class="sec-tit"><div><span class="m">${num}</span><h2 id="${id}">${titulo}</h2></div>
  <p class="sub">${sub}</p></div>${extra}</div>`;

// ---------------------------------------------------------------- esqueleto (una sola vez)

function esqueleto() {
  const caja = document.createElement("div");
  caja.className = "tab";
  caja.innerHTML = `
  <div class="arriba">
  <div class="barra">
    <nav class="ruta" aria-label="Ruta"><span class="ref"></span>${IC.flecha}<b>Resultados</b></nav>
    <div class="acciones">
      <span class="estado m" role="status"><span class="engrane">${IC.engrane}</span><span class="t"></span></span>
      <button type="button" class="btn copiar">${IC.copiar}<span>Copiar resumen</span></button>
      <button type="button" class="btn pri csv">${IC.bajar}Descargar CSV <span class="kb">${esMac ? "⌘S" : "Ctrl S"}</span></button>
    </div>
  </div>
  <div class="notas"></div>
  <section class="heroe" aria-labelledby="h-best">
    <div class="lectura">
      <span class="u">Parecido con la ficha</span>
      <p class="cifra m"><span class="ent">0</span><span class="dec">.0</span><span class="pc">%</span></p>
      <div class="vernier" aria-hidden="true"><div class="principal"><i class="eje"></i><div class="vgrupo"></div></div></div>
      <p class="pie-v"></p>
      <p class="mezcla m"></p>
    </div>
    <div class="mejor">
      <div class="mejor-cab"><span class="u pos"></span><span class="pastilla"><i></i><span></span></span></div>
      <h1 id="h-best" class="codigo m"></h1>
      <p class="frase"></p>
      <div class="cuentas">
        <div><span>${IC.ok}Cumplen</span><b class="m c-ok">0</b></div>
        <div><span>${IC.no}No cumple</span><b class="m c-no">0</b></div>
        <div><span>${IC.ambar}A revisar</span><b class="m c-rev">0</b></div>
      </div>
    </div>
  </section>
  </div>
  <section class="sec" aria-labelledby="h-corr">
    ${cabeza("02", "h-corr", "Propiedad por propiedad", "Cada fila se centra en el valor de la ficha. Si el punto cae en la banda, Interlub cumple.",
      '<div class="seg filtro" role="group" aria-label="Filtrar propiedades"><button type="button" data-f="todas"></button><button type="button" data-f="revisar"></button></div>')}
    <div class="tabla" role="table" aria-label="Comparación por propiedad">
      <div class="fila-p cab" role="row">
        <span role="columnheader">Ref.</span><span role="columnheader">Propiedad</span>
        <div class="pista" role="columnheader"><span class="sr">Posición frente a la ficha</span><span class="menor">← Menor</span>
          <span class="mayor">Mayor →</span><span class="marca-a"><span class="m">A · ficha</span><i></i></span><i class="centro"></i></div>
        <span role="columnheader" class="der">Ficha</span><span role="columnheader" class="der">Interlub</span>
        <span role="columnheader" class="der">Diferencia</span><span role="columnheader">Estado</span>
      </div>
      <div class="filas" role="rowgroup"></div>
      <p class="vacio-f">Nada que revisar: todo lo medido cumple.</p>
      <div class="leyenda"><span><i class="l-ficha"></i>Valor de la ficha</span><span><i class="l-banda"></i>Rango aceptable</span>
        <span><i class="l-ok"></i>Interlub dentro del rango</span><span><i class="l-no"></i>Interlub fuera del rango</span></div>
    </div>
  </section>
  <section class="sec" aria-labelledby="h-alt">
    ${cabeza("03", "h-alt", "Otras opciones", "",
      '<div class="seg top" role="group" aria-label="Cuántas mostrar"><button type="button" data-k="3">Top 3</button><button type="button" data-k="5">Top 5</button><button type="button" data-k="10">Top 10</button></div>')}
    <div class="carta">
      <div class="grafica" aria-hidden="true"><i class="g-banda"></i><i class="g-eje"></i><div class="g-ticks"></div>
        <i class="g-75"></i><span class="g-75t m">75 · directo</span><div class="g-marcas"></div></div>
      <ol class="lista"></ol>
    </div>
  </section>
  <section class="sec" aria-labelledby="h-tab">
    ${cabeza("04", "h-tab", "Comparativa", "Los tres primeros, con los valores tal cual. ✕ marca lo que queda fuera de tolerancia.",
      `<button type="button" class="btn csv">${IC.bajar}Descargar CSV</button>`)}
    <div class="comp"></div>
  </section>
  <section class="sec notas-sec" aria-labelledby="h-notes">
    <div>${cabeza("05", "h-notes", "Antes de proponerla", "Lo que el cliente va a preguntar.")}<ul class="antes"></ul></div>
    <div class="hoja-wrap"><div class="hoja" aria-label="Datos del cálculo"></div></div>
  </section>`;
  return caja;
}

// ---------------------------------------------------------------- héroe: cifra + vernier

// La escala principal va de `lo` a 100 y ocupa el 78 % del ancho; el resto deja lugar al vernier cuando la lectura
// es alta. El vernier tiene 10 divisiones de 0.9: la que coincide con una raya de la escala marca la décima.
function escala(s, lo) {
  if (s.lo === lo) return;
  s.lo = lo;
  const rango = 100 - lo, p = s.raiz.querySelector(".principal"), g = s.raiz.querySelector(".vgrupo");
  p.querySelectorAll(".tk, .tkn").forEach((n) => n.remove());
  s.ticks = [];
  for (let v = lo; v <= 100; v++) {
    const x = ((v - lo) / rango) * 100;
    const t = document.createElement("i");
    t.className = "tk" + (v % 10 === 0 ? " mayor" : v % 5 === 0 ? " medio" : "") + (v === DIRECTO ? " umbral" : "");
    t.style.left = `${x}%`;
    p.insertBefore(t, g);
    s.ticks.push(t);
    if (v % 10 === 0 || (v === DIRECTO && lo >= 60)) {
      const n = document.createElement("span");
      n.className = "tkn m";
      n.style.left = `${x}%`;
      n.textContent = v;
      p.insertBefore(n, g);
    }
  }
  g.style.width = `${(9 / rango) * 100}%`;
  g.innerHTML = Array.from({ length: 11 }, (_, k) =>
    `<i class="vt${k % 5 === 0 ? " mayor" : ""}" style="left:${k * 10}%"></i>${k % 5 === 0 ? `<span class="vtn m" style="left:${k * 10}%">${k}</span>` : ""}`).join("");
  s.vticks = [...g.querySelectorAll(".vt")];
}

function leer(s, v) {
  const decimas = Math.round(v * 10), ent = Math.floor(decimas / 10), d = decimas % 10;
  s.raiz.querySelector(".ent").textContent = ent;
  s.raiz.querySelector(".dec").textContent = `.${d}`;
  s.raiz.querySelector(".vgrupo").style.left = `${((v - s.lo) / (100 - s.lo)) * 100}%`;
  const ali = ent + d - s.lo;
  if (s.ali !== ali || s.vali !== d) {
    s.ticks[s.ali]?.classList.remove("ali");
    s.vticks[s.vali]?.classList.remove("ali");
    s.ticks[ali]?.classList.add("ali");
    s.vticks[d]?.classList.add("ali");
    s.ali = ali; s.vali = d;
  }
}

function medir(s, hasta) {
  const lo = hasta >= 60 ? 60 : Math.max(0, Math.floor(hasta / 10) * 10 - 10);
  const cambiaEscala = s.lo !== lo;
  escala(s, lo);
  cancelAnimationFrame(s.raf);
  const desde = cambiaEscala || s.valor == null ? hasta : s.valor;
  s.valor = hasta;
  const cifra = s.raiz.querySelector(".cifra");
  cifra.setAttribute("aria-label", `${hasta.toFixed(1)} por ciento`);
  if (quieto() || Math.abs(desde - hasta) < 0.05) { leer(s, hasta); return; }
  const t0 = performance.now();
  const paso = (t) => {
    const k = Math.min(1, (t - t0) / T);
    leer(s, desde + (hasta - desde) * suave(k));
    if (k < 1) s.raf = requestAnimationFrame(paso);
  };
  s.raf = requestAnimationFrame(paso);
}

function heroe(s, it, idx, k, d) {
  const r = s.raiz;
  r.querySelector(".pos").textContent = idx === 0 ? `Mejor sustituto · 1 de ${k}` : `Opción ${idx + 1} de ${k}`;
  const pastilla = r.querySelector(".pastilla");
  pastilla.className = `pastilla ${it.nivel}`;
  pastilla.querySelector("span").textContent = it.veredicto;
  r.querySelector(".codigo").textContent = it.codigo;
  r.querySelector(".frase").innerHTML = it.resumen.map(([t, b]) => (b ? `<b>${esc(t)}</b>` : esc(t))).join("");
  const cuenta = (f) => it.props.filter(f).length;
  r.querySelector(".c-ok").textContent = cuenta((p) => p.estado === "ok");
  r.querySelector(".c-no").textContent = cuenta((p) => p.estado === "no");
  r.querySelector(".c-rev").textContent = cuenta((p) => p.estado === "cerca" || p.estado === "cambio");
  medir(s, it.pct);
  const dec = Math.round(it.pct * 10) % 10;
  r.querySelector(".pie-v").innerHTML = `Lectura vernier: la marca ámbar inferior coincide con la escala en la décima `
    + `<span class="m">.${dec}</span>. La marca en <span class="m">75</span> es el umbral de sustituto directo.`;
  const mz = r.querySelector(".mezcla");
  mz.hidden = it.tecnico == null;
  if (it.tecnico != null) {
    mz.innerHTML = `<span>Puntaje = técnico</span> ${it.tecnico.toFixed(1)} % × ${(1 - it.alfa).toFixed(2)} `
      + `<span>+ similitud coseno</span> ${it.coseno.toFixed(2)} × ${it.alfa.toFixed(2)}`;
    mz.title = "El parecido técnico compara propiedad por propiedad con tolerancias. La similitud coseno compara "
      + "todas las propiedades juntas como un vector estandarizado (1 = apuntan igual). Se mezclan con estos pesos.";
  }
  r.querySelector(".heroe").dataset.titular = d.titular; // lo lee la gente con lector de pantalla vía el título
}

// ---------------------------------------------------------------- 02 · propiedad por propiedad

// Cada fila se centra en el valor de la ficha (50 %). La escala se ajusta para que quepan el punto y la banda.
function geometria(p) {
  if (p.a == null) return null;
  const a = p.a, [lo, hi] = p.banda || [null, null];
  const ext = Math.max(lo == null ? 0 : Math.abs(a - lo), hi == null ? 0 : Math.abs(hi - a));
  const media = Math.max(p.b == null ? 0 : Math.abs(p.b - a) * 1.3, ext * 2.5, Math.abs(a) * 0.1, 1);
  const x = (v) => limitar(50 + ((v - a) / media) * 50, 3, 97);
  return { l: lo == null ? 0 : x(lo), r: hi == null ? 100 : x(hi), punto: p.b == null ? null : x(p.b) };
}

function filaProp() {
  const f = document.createElement("div");
  f.className = "fila-p";
  f.setAttribute("role", "row");
  f.innerHTML = `<span class="ref m" role="cell"></span><span class="nom" role="rowheader"></span>
    <div class="pista" role="cell"><i class="eje"></i><i class="banda"></i><i class="centro"></i><i class="tramo"></i>
      <i class="punto"></i><span class="cat"></span></div>
    <span class="v m fic" role="cell"></span><span class="v m int" role="cell"></span><span class="v m dif" role="cell"></span>
    <span class="est" role="cell"></span>`;
  return f;
}

function propiedades(s, it) {
  const r = s.raiz, props = it.props;
  const rev = props.filter((p) => REVISAR.has(p.estado)).length;
  const [bTodas, bRev] = r.querySelectorAll(".filtro button");
  bTodas.textContent = `Todas · ${props.length}`;
  bRev.textContent = `Requieren revisión · ${rev}`;
  r.querySelectorAll(".filtro button").forEach((b) => {
    const on = b.dataset.f === s.filtro;
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
  });

  const caja = r.querySelector(".filas"), vigentes = new Set(props.map((p) => p.id));
  s.filasP.forEach((f, id) => { if (!vigentes.has(id)) { f.remove(); s.filasP.delete(id); } });
  props.forEach((p, i) => {
    let f = s.filasP.get(p.id);
    if (!f) { f = filaProp(); s.filasP.set(p.id, f); }
    const [txt, icono] = ESTADOS[p.estado] || ESTADOS.sin;
    f.className = `fila-p e-${p.estado}${REVISAR.has(p.estado) ? " revisar" : ""}`;
    f.hidden = s.filtro === "revisar" && !REVISAR.has(p.estado);
    f.querySelector(".ref").textContent = dos(i + 1);
    f.querySelector(".nom").textContent = p.propiedad;
    f.querySelector(".fic").textContent = p.ficha;
    f.querySelector(".int").textContent = p.interlub;
    f.querySelector(".dif").textContent = p.diferencia;
    f.querySelector(".est").innerHTML = `<span class="est-${icono}">${IC[icono]}${txt}</span>`;
    const pista = f.querySelector(".pista"), g = geometria(p);
    pista.classList.toggle("categorica", !g);
    pista.setAttribute("aria-label", txt);
    if (g) {
      const banda = pista.querySelector(".banda"), punto = pista.querySelector(".punto"), tramo = pista.querySelector(".tramo");
      banda.style.left = `${g.l}%`;
      banda.style.width = `${Math.max(g.r - g.l, 0)}%`;
      punto.hidden = g.punto == null;
      tramo.hidden = g.punto == null || p.estado === "ok";
      if (g.punto != null) {
        punto.style.left = `${g.punto}%`;
        tramo.style.left = `${Math.min(50, g.punto)}%`;
        tramo.style.width = `${Math.abs(g.punto - 50)}%`;
      }
    } else {
      pista.querySelector(".cat").innerHTML = p.estado === "ok" ? '<i class="cuadro"></i>'
        : p.estado === "no" ? IC.no : p.estado === "sin" ? IC.sin : IC.ambar;
    }
    caja.appendChild(f);
  });
  r.querySelector(".vacio-f").hidden = !(s.filtro === "revisar" && rev === 0);
}

// ---------------------------------------------------------------- 03 · otras opciones

// La escala empieza en 50; si alguna opción queda por debajo, se abre hasta la decena que la incluye.
const xOpcion = (s, pct) => limitar(((pct - s.glo) / (100 - s.glo)) * 100, 0, 100);

function escalaOpciones(s, lo) {
  if (s.glo === lo) return;
  s.glo = lo;
  const r = s.raiz, rango = 100 - lo, x75 = `${((DIRECTO - lo) / rango) * 100}%`;
  let h = "";
  for (let v = lo; v <= 100; v++) {
    const x = ((v - lo) / rango) * 100, paso = rango > 60 ? 2 : 1;
    if (v % paso) continue;
    h += `<i class="${v % 10 === 0 ? "mayor" : ""}" style="left:${x}%"></i>`;
    if (v % 10 === 0 && Math.abs(v - DIRECTO) > rango / 20) h += `<span class="m" style="left:${x}%">${v}</span>`;
  }
  r.querySelector(".g-ticks").innerHTML = h;
  r.querySelector(".g-banda").style.left = x75;
  r.querySelector(".g-75").style.left = x75;
  r.querySelector(".g-75t").style.left = x75;
}

function opciones(s, items, k, d) {
  const r = s.raiz, vis = items.slice(0, k);
  r.querySelector("#h-alt").closest(".sec-tit").querySelector(".sub").textContent =
    `${d.filtrados} ${d.filtrados === 1 ? "producto pasó" : "productos pasaron"} los filtros. Todas en una sola escala. `
    + `A la derecha de ${DIRECTO}, cualquiera sustituye directo.`;
  r.querySelectorAll(".top button").forEach((b) => {
    const n = Number(b.dataset.k), on = n === s.k;
    b.hidden = n > 3 && items.length <= (n === 5 ? 3 : 5);
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
  });

  // marcadores en la escala
  escalaOpciones(s, Math.min(50, Math.floor(Math.min(...vis.map((i) => i.pct)) / 10) * 10));
  const capa = r.querySelector(".g-marcas"), vivos = new Set(vis.map((i) => i.codigo));
  s.marcas.forEach((m, c) => { if (!vivos.has(c)) { m.remove(); s.marcas.delete(c); } });
  vis.forEach((it, i) => {
    let m = s.marcas.get(it.codigo);
    if (!m) {
      m = document.createElement("div");
      m.className = "mk";
      m.innerHTML = `<i class="tallo"></i><i class="bola"></i><span class="etq"><span class="m c"></span><span class="m p"></span></span>`;
      m.addEventListener("click", () => elegir(s, it.codigo));
      m.style.left = `${xOpcion(s, it.pct)}%`;
      capa.appendChild(m);
      s.marcas.set(it.codigo, m);
    }
    const x = xOpcion(s, it.pct);
    m.style.left = `${x}%`;
    m.className = `mk${x > 78 ? " izq" : ""}${it.pct >= DIRECTO ? "" : " tenue"}${it.codigo === s.sel ? " sel" : ""}`;
    m.querySelector(".c").textContent = it.codigo;
    m.querySelector(".p").textContent = pct1(it.pct);
  });
  s.vis = vis;
  carriles(s);

  // lista: conserva cada fila y la desliza a su nuevo lugar (FLIP)
  const lista = r.querySelector(".lista"), antes = new Map();
  s.filasL.forEach((li, c) => antes.set(c, li.getBoundingClientRect().top));
  s.filasL.forEach((li, c) => { if (!vivos.has(c)) { li.remove(); s.filasL.delete(c); } });
  vis.forEach((it, i) => {
    let li = s.filasL.get(it.codigo);
    const nueva = !li;
    if (nueva) {
      li = document.createElement("li");
      li.innerHTML = `<button type="button" class="op"><span class="m n"></span><span class="id"><span class="m c"></span>
        <span class="d"></span></span><span class="ins"></span><span class="m p"></span><span class="ch">${IC.flecha}</span></button>`;
      li.querySelector("button").addEventListener("click", () => elegir(s, it.codigo));
      s.filasL.set(it.codigo, li);
    }
    const sel = it.codigo === s.sel;
    li.className = (sel ? "sel" : "") + (nueva && s.yaPinto && !quieto() ? " entra" : "");
    li.querySelector(".n").textContent = dos(i + 1);
    li.querySelector(".c").textContent = it.codigo;
    li.querySelector(".d").textContent = [it.descripcion, sel ? "seleccionado" : ""].filter(Boolean).join(" · ");
    li.querySelector(".ins").innerHTML = `<span class="${it.pct >= DIRECTO ? "pildora" : "suave"}">${esc(it.insignia)}</span>`;
    li.querySelector(".p").textContent = pct1(it.pct);
    li.querySelector("button").setAttribute("aria-pressed", String(sel));
    li.querySelector("button").setAttribute("aria-label", `${i + 1}. ${it.codigo}, ${it.pct.toFixed(1)} por ciento, ${it.insignia}`);
    lista.appendChild(li);
  });
  if (quieto()) return;
  s.filasL.forEach((li, c) => {
    if (!antes.has(c)) return;
    const dy = antes.get(c) - li.getBoundingClientRect().top;
    if (Math.abs(dy) < 1) return;
    li.style.transition = "none";
    li.style.transform = `translateY(${dy}px)`;
    li.getBoundingClientRect();
    li.style.transition = `transform ${T}ms ${CURVA}`;
    li.style.transform = "";
  });
}

// Dos carriles de etiquetas (arriba y abajo). La elegida va primero y luego el resto por ranking; si una etiqueta
// chocaría en ambos carriles, se queda solo el punto (la etiqueta aparece al pasar el cursor).
function carriles(s) {
  const capa = s.raiz.querySelector(".g-marcas"), ancho = capa.getBoundingClientRect().width;
  if (!ancho || !s.vis) return;
  const usados = [[], []];
  const orden = [...s.vis].sort((a, b) => (b.codigo === s.sel) - (a.codigo === s.sel));
  orden.forEach((it) => {
    const m = s.marcas.get(it.codigo);
    if (!m) return;
    const x = (xOpcion(s, it.pct) / 100) * ancho, w = m.querySelector(".etq").offsetWidth + 6;
    const [a, b] = m.classList.contains("izq") ? [x - w, x] : [x, x + w];
    // el tallo de una etiqueta de arriba cruza el carril de abajo: también ocupa ese lugar
    const libre = (c, [p0, p1]) => usados[c].every(([c0, c1]) => p1 <= c0 || p0 >= c1);
    const tallo = [x - 3, x + 3];
    const carril = libre(0, [a, b]) && libre(1, tallo) ? 0 : libre(1, [a, b]) ? 1 : undefined;
    m.classList.toggle("bajo", carril === 1);
    m.classList.toggle("mudo", carril === undefined);
    if (carril === 0) usados[1].push(tallo);
    if (carril !== undefined) usados[carril].push([a, b]);
  });
}

// ---------------------------------------------------------------- 04 · comparativa y 05 · antes de proponerla

function comparativa(s, top) {
  const orden = [], filas = new Map();
  top.forEach((it, j) => it.props.forEach((p) => {
    if (!filas.has(p.id)) { filas.set(p.id, { nombre: p.propiedad, ficha: p.ficha, celdas: [] }); orden.push(p.id); }
    filas.get(p.id).celdas[j] = p;
  }));
  const cab = top.map((it) => `<th scope="col" class="der"><span class="m">${esc(it.codigo)}</span></th>`).join("");
  const cuerpo = orden.map((id, i) => {
    const f = filas.get(id);
    const celdas = top.map((_, j) => {
      const p = f.celdas[j];
      if (!p) return '<td class="m der">—</td>';
      return p.estado === "no"
        ? `<td class="m der fuera">${esc(p.interlub)} ${IC.no}<span class="sr"> (no cumple)</span></td>`
        : `<td class="m der">${esc(p.interlub)}</td>`;
    }).join("");
    return `<tr><td class="m ref">${dos(i + 1)}</td><th scope="row">${esc(f.nombre)}</th><td class="m der fic">${esc(f.ficha)}</td>${celdas}</tr>`;
  }).join("");
  const parecido = top.map((it) => `<td class="m der grande">${pct1(it.pct)}</td>`).join("");
  s.raiz.querySelector(".comp").innerHTML = `<table><caption class="sr">Comparativa de la ficha con los primeros productos</caption>
    <thead><tr><th scope="col">Ref.</th><th scope="col">Propiedad</th><th scope="col" class="der">Ficha</th>${cab}</tr></thead>
    <tbody>${cuerpo}<tr class="total"><td></td><th scope="row">Parecido</th><td class="m der fic">—</td>${parecido}</tr></tbody></table>`;
}

function antesDe(s, it, d) {
  const r = s.raiz;
  r.querySelector(".antes").innerHTML = it.antes.length
    ? it.antes.map((a) => `<li><span class="ic">${ICONO_NOTA[a.tipo] || IC.info}</span><span><b>${esc(a.titulo)}</b>
        <span>${esc(a.texto)}</span></span></li>`).join("")
    : `<li><span class="ic">${IC.ok}</span><span><b>Nada que revisar</b><span>Cumple todo lo que trae la ficha.</span></span></li>`;
  const medidas = it.props.filter((p) => p.id !== "familia");
  const comparados = medidas.filter((p) => p.estado !== "sin").length;
  const celda = (t, v, cls = "") => `<div class="${cls}"><span>${t}</span><span class="m">${esc(v)}</span></div>`;
  r.querySelector(".hoja").innerHTML = `
    <div class="hoja-cab"><img src="app/static/logo.png" alt="Interlub"><span class="u">Hoja de cálculo</span></div>
    <div class="ancha"><span>Referencia de la competencia</span><span>${esc(d.referencia)}</span></div>
    ${celda("Datos comparados", `${comparados} de ${medidas.length}`)}${celda("Tolerancias", d.tolerancias, "izq")}
    ${celda("Fecha", d.fecha)}${celda("Tiempo de cálculo", `${d.segundos.toFixed(2)} s`, "izq")}`;
}

// ---------------------------------------------------------------- copiar y descargar

function nombreArchivo(t) {
  return String(t).normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^\w]+/g, "_").replace(/^_|_$/g, "").toLowerCase() || "ficha";
}

function bajarCSV(s) {
  const d = s.datos;
  if (!d?.csv) return;
  const k = Math.min(s.k, d.items.length);
  const blob = new Blob(["﻿" + [d.csv.cabecera, ...d.csv.filas.slice(0, k)].join("\n")], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `sustitutos_${nombreArchivo(d.referencia)}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function copiar(s, boton) {
  const it = s.datos.items.find((i) => i.codigo === s.sel);
  if (!it) return;
  let ok = false;
  try { await navigator.clipboard.writeText(it.texto); ok = true; } catch {
    const ta = Object.assign(document.createElement("textarea"), { value: it.texto });
    ta.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    ta.remove();
  }
  const t = boton.querySelector("span");
  t.textContent = ok ? "Copiado" : "No se pudo copiar";
  boton.classList.toggle("hecho", ok);
  clearTimeout(boton.__t);
  boton.__t = setTimeout(() => { t.textContent = "Copiar resumen"; boton.classList.remove("hecho"); }, 1600);
}

// ---------------------------------------------------------------- engrane

function anguloActual(el) {
  const m = getComputedStyle(el).transform;
  if (!m || m === "none") return 0;
  const [a, b] = m.slice(7, -1).split(",").map(parseFloat);
  return (Math.atan2(b, a) * 180) / Math.PI;
}

// Frena hasta el siguiente rayo (múltiplo de 45°), siempre hacia adelante.
function asentar(s) {
  const g = s.engrane, paso = 360 / RAYOS;
  let base = s.girando ? anguloActual(g) : s.giro;
  if (s.girando) { while (base < s.giro) base += 360; }
  s.girando = false;
  g.classList.remove("girando");
  g.style.transition = "none";
  g.style.transform = `rotate(${base}deg)`;
  g.getBoundingClientRect();
  s.giro = (Math.floor(base / paso) + 1) * paso;
  g.style.transition = quieto() ? "none" : `transform 640ms ${CURVA}`;
  g.style.transform = `rotate(${s.giro}deg)`;
}

function vigilarRecalculo(s, raiz) {
  const host = raiz.host || raiz;
  const caja = host.closest?.("[data-stale]") || host.closest?.('[data-testid="stElementContainer"]');
  if (!caja) return null;
  const obs = new MutationObserver(() => {
    if (caja.getAttribute("data-stale") === "true" && !s.girando && !quieto()) {
      s.girando = true;
      s.engrane.style.transition = "none";
      s.engrane.style.setProperty("--desde", `${s.giro}deg`);
      s.engrane.classList.add("girando");
      s.raiz.querySelector(".estado .t").textContent = "Calculando…";
    }
  });
  obs.observe(caja, { attributes: true, attributeFilter: ["data-stale"] });
  return obs;
}

// ---------------------------------------------------------------- pintar

// Elegir otra opción nunca mueve la página: quien está leyendo la lista se queda donde está.
function elegir(s, codigo) {
  if (s.sel === codigo) return;
  s.sel = codigo;
  s.eligio = true;
  pintar(s);
}

function pintar(s) {
  const d = s.datos, items = d.items || [];
  if (!items.length) return;
  const k = Math.min(s.k, items.length);
  if (!items.slice(0, k).some((i) => i.codigo === s.sel)) { s.sel = items[0].codigo; s.eligio = false; }
  const idx = items.findIndex((i) => i.codigo === s.sel), it = items[idx], r = s.raiz;

  r.querySelector(".ruta .ref").textContent = d.referencia;
  if (!s.girando) r.querySelector(".estado .t").textContent = `Actualizado · ${d.segundos.toFixed(2)} s`;
  r.querySelector(".notas").innerHTML = (d.notas || []).map((n) => `<p>${IC.info}<span>${esc(n)}</span></p>`).join("");

  heroe(s, it, idx, k, d);
  propiedades(s, it);
  opciones(s, items, k, d);
  comparativa(s, items.slice(0, 3));
  antesDe(s, it, d);
  s.yaPinto = true;
}

// ---------------------------------------------------------------- entrada

export default function (componente) {
  const raiz = componente.parentElement;
  const datos = componente.data || { items: [] };
  let s = raiz.__tablero;
  if (!s) {
    const caja = esqueleto();
    raiz.appendChild(caja);
    s = raiz.__tablero = {
      raiz: caja, engrane: caja.querySelector(".engrane"), filasP: new Map(), filasL: new Map(), marcas: new Map(),
      k: 5, filtro: "todas", sel: null, glo: null, eligio: false, giro: 0, girando: false, yaPinto: false, lo: null, valor: null,
    };
    caja.querySelectorAll(".csv").forEach((b) => b.addEventListener("click", () => bajarCSV(s)));
    const bc = caja.querySelector(".copiar");
    bc.addEventListener("click", () => copiar(s, bc));
    caja.querySelectorAll(".filtro button").forEach((b) => b.addEventListener("click", () => { s.filtro = b.dataset.f; pintar(s); }));
    caja.querySelectorAll(".top button").forEach((b) => b.addEventListener("click", () => { s.k = Number(b.dataset.k); pintar(s); }));
    s.tecla = (e) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "s") { e.preventDefault(); bajarCSV(s); }
    };
    document.addEventListener("keydown", s.tecla);
    s.obs = vigilarRecalculo(s, raiz);
    s.ro = new ResizeObserver(() => carriles(s));
    s.ro.observe(caja.querySelector(".g-marcas"));
  }
  // otra ficha: vuelve a mostrar el mejor; la misma ficha con un dato cambiado conserva la opción elegida
  if (s.firma !== datos.firma || !s.eligio) s.sel = datos.items?.[0]?.codigo ?? null;
  if (s.firma !== datos.firma) s.eligio = false;
  s.firma = datos.firma;
  s.datos = datos;
  asentar(s);
  pintar(s);
  return () => {
    s.obs?.disconnect();
    s.ro?.disconnect();
    cancelAnimationFrame(s.raf);
    document.removeEventListener("keydown", s.tecla);
    delete raiz.__tablero;
  };
}
