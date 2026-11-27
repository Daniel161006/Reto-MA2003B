// Tablero de resultados del Recomendador Interlub (componente v2 de Streamlit).
//
// Streamlit vuelve a llamar esta función con cada cambio de la ficha, pero sobre el MISMO DOM. Por eso aquí no se
// redibuja todo: se compara con lo que ya estaba y se anima solo la diferencia.
//   - las filas se deslizan a su nuevo lugar cuando cambia el ranking (técnica FLIP)
//   - los porcentajes cuentan del valor anterior al nuevo y las barras se ajustan
//   - el engrane gira mientras Streamlit recalcula y frena alineado a un diente cuando llega el resultado
// Tiempos: 180 ms (hover) · 320 ms (abrir/cerrar) · 480 ms (reordenar, números). Una sola curva, sin rebote.

const CURVA = "cubic-bezier(.2,.8,.2,1)";
const T_MOVER = 480;
const DIENTES = 8;
const quieto = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const esc = (x) => String(x ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const dos = (n) => String(n).padStart(2, "0");
const MARCAS = { "✓": ["ok", "Igual o mejor"], "~": ["mid", "Algo distinto"], "✗": ["bad", "Muy distinto"] };

function engrane() {
  const R = 11, r = 8.6, paso = (2 * Math.PI) / DIENTES, puntos = [];
  for (let i = 0; i < DIENTES; i++) {
    const a = i * paso - Math.PI / 2;
    puntos.push([r, a - paso * 0.3], [R, a - paso * 0.17], [R, a + paso * 0.17], [r, a + paso * 0.3]);
  }
  const d = puntos.map(([rad, ang], i) => `${i ? "L" : "M"}${(12 + rad * Math.cos(ang)).toFixed(2)} ${(12 + rad * Math.sin(ang)).toFixed(2)}`).join(" ");
  return `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill-rule="evenodd" d="${d} Z M15.2 12a3.2 3.2 0 1 0-6.4 0a3.2 3.2 0 1 0 6.4 0Z"/></svg>`;
}

// ---------------------------------------------------------------- números y reglas

function contar(el, desde, hasta) {
  cancelAnimationFrame(el.__raf);
  if (quieto() || desde === hasta) { el.textContent = Math.round(hasta); return; }
  const t0 = performance.now();
  const paso = (t) => {
    const k = Math.min(1, (t - t0) / T_MOVER);
    const e = 1 - Math.pow(1 - k, 3);
    el.textContent = Math.round(desde + (hasta - desde) * e);
    if (k < 1) el.__raf = requestAnimationFrame(paso);
  };
  el.__raf = requestAnimationFrame(paso);
}

const numero = (s) => {
  const m = String(s).trim().match(/^[<>~]?\s*(-?\d+(?:\.\d+)?)$/);
  return m ? parseFloat(m[1]) : null;
};

// Regla de plano técnico: raya negra = tu ficha, punto = Interlub (color según qué tan parecido es).
function regla(d) {
  const a = numero(d.ficha), b = numero(d.interlub);
  if (a === null || b === null) return '<span class="regla vacia"></span>';
  const lo = Math.min(a, b), hi = Math.max(a, b);
  const margen = Math.max(hi - lo, Math.abs(a) * 0.2, 1) * 0.6;
  const x = (v) => (((v - (lo - margen)) / (hi - lo + 2 * margen)) * 100).toFixed(1);
  const [clase] = MARCAS[d.marca] || ["mid"];
  return `<span class="regla" aria-hidden="true"><i class="ficha" style="left:${x(a)}%"></i><b class="${clase}" style="left:${x(b)}%"></b></span>`;
}

function detalleHTML(item) {
  const filas = (item.detalle || []).map((d) => {
    const [clase, txt] = MARCAS[d.marca] || ["mid", d.marca];
    const prop = String(d.propiedad);
    return `<div class="prop">
      <span class="nombre">${esc(prop[0].toUpperCase() + prop.slice(1))}</span>
      <span class="v">${esc(d.ficha)}</span>${regla(d)}<span class="v">${esc(d.interlub)}</span>
      <span class="marca ${clase}">${txt}</span>${d.nota ? `<span class="nota">${esc(d.nota)}</span>` : ""}</div>`;
  }).join("");
  const avisos = (item.avisos || []).map((a) => `<p class="aviso">${esc(a)}</p>`).join("");
  const cuerpo = filas
    ? `<div class="props"><div class="prop cab"><span>Propiedad</span><span>Tu ficha</span><span></span><span>Interlub</span><span>Resultado</span></div>${filas}</div>`
    : '<p class="sin">No hubo propiedades en común para comparar.</p>';
  return cuerpo + avisos;
}

// ---------------------------------------------------------------- filas

function crearFila(s, item) {
  const li = document.createElement("li");
  li.className = "fila";
  li.dataset.codigo = item.codigo;
  li.innerHTML = `
    <button class="linea" type="button" aria-expanded="false">
      <span class="pos"></span>
      <span class="ident"><span class="titular"></span><span class="codigo">${esc(item.codigo)}</span><span class="etqs"></span></span>
      <span class="medida">
        <span class="lectura"><span class="pct"><span class="n">0</span><span class="u">%</span></span><span class="veredicto"></span></span>
        <span class="pista"><i></i></span>
      </span>
      <span class="flecha" aria-hidden="true"><svg viewBox="0 0 16 16"><path d="M4 6l4 4 4-4"/></svg></span>
    </button>
    <div class="detalle"><div class="interior"></div></div>`;
  li.__pct = 0;
  li.querySelector(".linea").addEventListener("click", () => {
    const abierto = !li.classList.contains("abierto");
    s.manual.set(item.codigo, abierto);
    abrir(li, abierto);
  });
  return li;
}

function abrir(li, si) {
  li.classList.toggle("abierto", si);
  li.querySelector(".linea").setAttribute("aria-expanded", String(si));
}

function pintarFila(s, li, item, pos, titular) {
  const lider = pos === 1;
  li.classList.toggle("lider", lider);
  li.classList.remove("ok", "mid", "bad");
  li.classList.add(item.nivel);
  li.querySelector(".pos").textContent = dos(pos);
  li.querySelector(".titular").textContent = lider ? titular : "";
  li.querySelector(".etqs").innerHTML =
    item.etiquetas.map((t) => `<span>${esc(t)}</span>`).join("") + (item.nsf ? '<span class="nsf">NSF H1</span>' : "");
  li.querySelector(".veredicto").textContent = item.veredicto;
  li.querySelector(".pista i").style.width = `${Math.max(item.pct, 1)}%`;
  li.querySelector(".linea").setAttribute("aria-label", `${pos}. ${item.codigo}, ${Math.round(item.pct)} por ciento de parecido, ${item.veredicto}`);
  contar(li.querySelector(".n"), li.__pct, item.pct);
  li.__pct = item.pct;
  li.querySelector(".interior").innerHTML = detalleHTML(item);
  abrir(li, s.manual.has(item.codigo) ? s.manual.get(item.codigo) : lider);
}

function actualizar(s, datos) {
  const items = datos.items || [];
  const antes = new Map();
  s.filas.forEach((li, cod) => antes.set(cod, li.getBoundingClientRect().top));

  const vigentes = new Set(items.map((i) => i.codigo));
  s.filas.forEach((li, cod) => { if (!vigentes.has(cod)) { li.remove(); s.filas.delete(cod); } });

  items.forEach((item, i) => {
    let li = s.filas.get(item.codigo);
    const nueva = !li;
    if (nueva) { li = crearFila(s, item); s.filas.set(item.codigo, li); }
    pintarFila(s, li, item, i + 1, datos.titular);
    s.lista.appendChild(li); // appendChild mueve la fila a su nuevo lugar sin recrearla
    li.classList.toggle("entra", nueva && s.yaPinto && !quieto());
  });
  s.yaPinto = true;

  // FLIP: cada fila arranca donde estaba y se desliza a donde quedó
  if (quieto()) return;
  s.filas.forEach((li, cod) => {
    if (!antes.has(cod)) return;
    const dy = antes.get(cod) - li.getBoundingClientRect().top;
    if (Math.abs(dy) < 1) return;
    li.style.transition = "none";
    li.style.transform = `translateY(${dy}px)`;
    li.getBoundingClientRect();
    li.style.transition = `transform ${T_MOVER}ms ${CURVA}`;
    li.style.transform = "";
  });
}

// ---------------------------------------------------------------- engrane

function anguloActual(el) {
  const m = getComputedStyle(el).transform;
  if (!m || m === "none") return 0;
  const [a, b] = m.slice(7, -1).split(",").map(parseFloat);
  return (Math.atan2(b, a) * 180) / Math.PI;
}

// Frena hasta el siguiente diente (múltiplo de 45°), siempre hacia adelante.
function asentar(s) {
  const g = s.engrane;
  const paso = 360 / DIENTES;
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
    }
  });
  obs.observe(caja, { attributes: true, attributeFilter: ["data-stale"] });
  return obs;
}

// ---------------------------------------------------------------- entrada

export default function (componente) {
  const raiz = componente.parentElement;
  const datos = componente.data || { items: [] };
  let s = raiz.__tablero;
  if (!s) {
    const caja = document.createElement("section");
    caja.className = "tablero";
    caja.innerHTML = `<div class="cab"><span class="engrane">${engrane()}</span><span class="cab-txt">Ranking por parecido técnico · sustituto directo desde 75 %</span>
      <span class="cab-escala" aria-hidden="true"><span>0</span><span class="m75">75</span><span>100</span></span></div><ol class="lista"></ol>`;
    raiz.appendChild(caja);
    s = raiz.__tablero = { lista: caja.querySelector(".lista"), engrane: caja.querySelector(".engrane"), filas: new Map(),
                           manual: new Map(), giro: 0, girando: false, yaPinto: false };
    s.obs = vigilarRecalculo(s, raiz);
  }
  if (s.firma !== datos.firma) s.manual.clear(); // otra ficha: se olvidan las filas que abrió o cerró la persona
  s.firma = datos.firma;
  actualizar(s, datos);
  asentar(s);
  return () => { s.obs?.disconnect(); delete raiz.__tablero; };
}
