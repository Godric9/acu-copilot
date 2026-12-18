// The server decides what to show. This file copies it on the page, replays it, and adds the keyboard.
"use strict";

const $ = (selector) => document.querySelector(selector);
const DONE = ["ok", "partial", "error", "skipped"];

function duration(seconds) {
  const whole = Math.round(seconds), minutes = Math.floor(whole / 60), rest = whole % 60;
  return minutes ? `${minutes} min ${String(rest).padStart(2, "0")} s` : `${rest} s`;
}

// Color the graph as it was at this moment.
function draw(moment) {
  for (const node of document.querySelectorAll("[data-node]")) node.dataset.state = moment.nodes[node.dataset.node];
  for (const edge of document.querySelectorAll("[data-edge]")) {
    edge.classList.toggle("walked", moment.walked.includes(edge.dataset.edge));
    edge.dataset.to = moment.nodes[edge.dataset.edge.split("-")[1]]; // a walked edge takes the color of where it leads
  }
}

// --- the Agent at work ---

function follow(panel) {
  const source = new EventSource(panel.dataset.live);
  const doing = $(".doing"), said = $(".said");
  let moment = null, began = 0, shown = "";
  function tick() {
    if (!moment) return;
    if (moment.waiting) doing.textContent = "En attente : un autre Ticket est en cours de traitement";
    else doing.textContent = `${moment.doing || "L'agent travaille"}, depuis ${duration((Date.now() - began) / 1000)}`;
    const clock = $(".steps .running .clock");
    if (clock) clock.textContent = duration((Date.now() - began) / 1000);
  }
  source.onmessage = (message) => {
    moment = JSON.parse(message.data);
    began = Date.now() - moment.since * 1000;
    draw(moment);
    said.textContent = moment.said;
    $("#steps").innerHTML = moment.steps; // built and escaped by the server
    $("#details").innerHTML = moment.details;
    renewPlan(moment.plan);
    reopen();
    const active = $('[data-state="active"]');
    if (active && moment.doing !== shown) keepInView(active);
    shown = moment.doing;
    tick();
  };
  source.addEventListener("done", () => { source.close(); sessionStorage.setItem("type-draft", location.pathname); location.reload(); });
  setInterval(tick, 1000);
}

// On a narrow screen the graph scrolls sideways: follow the node that runs.
function keepInView(node) {
  const frame = node.closest(".scroll"), box = node.getBoundingClientRect(), view = frame.getBoundingClientRect();
  if (box.left < view.left || box.right > view.right) frame.scrollLeft += box.left - view.left - view.width / 2 + box.width / 2;
}

// --- the plan of the Agent: the server sends it whole, the page only animates what changed ---

const PLAN_WORDS = { done: "faite", failed: "en erreur", current: "en cours", waiting: "à faire" };
const planKey = (e) => (e.dataset.step ? `s${e.dataset.step}` : `p${e.dataset.problem}`);

function fillBar(plan) {
  const bar = plan.querySelector(".bar"), steps = plan.querySelectorAll("[data-step]");
  const done = [...steps].filter((s) => s.dataset.status === "done" || s.dataset.status === "failed").length;
  bar.setAttribute("aria-valuenow", done);
  bar.firstElementChild.style.width = `${(100 * done) / steps.length}%`;
  plan.querySelector(".count").textContent = `${done} étape${done > 1 ? "s" : ""} faite${done > 1 ? "s" : ""} sur ${steps.length}`;
}

function setStatus(row, status) {
  if (row.dataset.status === status) return;
  row.dataset.status = status;
  row.querySelector(".said-only").textContent = PLAN_WORDS[status];
  const pill = row.querySelector(":scope > details > summary > .pill");
  if (pill) pill.textContent = PLAN_WORDS[status];
  row.classList.remove("changed");
  void row.offsetWidth; // the animation plays again
  row.classList.add("changed");
}

// The live view: a closed task stays closed, a step that changed state pops once, the bar grows.
function renewPlan(html) {
  const holder = $("#plan"), width = holder.querySelector(".bar i")?.style.width;
  const before = new Map([...holder.querySelectorAll("[data-status]")].map((e) => [planKey(e), e.dataset.status]));
  const closed = new Set([...holder.querySelectorAll(".task details:not([open])")].map((d) => planKey(d.parentElement)));
  holder.innerHTML = html; // built and escaped by the server
  const plan = holder.querySelector(".plan");
  if (!plan) return;
  for (const e of holder.querySelectorAll("[data-status]")) if (before.has(planKey(e)) && before.get(planKey(e)) !== e.dataset.status) e.classList.add("changed");
  for (const task of holder.querySelectorAll(".task")) if (closed.has(planKey(task))) task.querySelector("details").open = false;
  const bar = plan.querySelector(".bar i");
  bar.style.width = width || "0%";
  void bar.offsetWidth; // from the old width to the new one
  fillBar(plan);
}

// The replay: each step knows after how many events it was planned and done.
function replayPlan(count, last) {
  const plan = $(".plan");
  if (!plan) return;
  plan.classList.toggle("later", count < Number(plan.dataset.planned));
  let next = !last;
  for (const task of plan.querySelectorAll(".task")) {
    const seen = [];
    for (const step of task.querySelectorAll("[data-step]")) {
      const done = Number(step.dataset.done);
      let status = last || (done && count >= done) ? step.dataset.final : "waiting";
      if (status === "waiting" && next) { status = "current"; next = false; }
      setStatus(step, status);
      seen.push(status);
    }
    setStatus(task, seen.includes("failed") ? "failed" : seen.every((s) => s === "done") ? "done" : seen.includes("current") ? "current" : "waiting");
  }
  fillBar(plan);
}

// --- the steps of the graph: a node opens what it did, Escape closes it, the address keeps it ---

function choose() {
  const nodes = [...document.querySelectorAll(".graph [data-node][role=button]")];
  let open = null;
  function show(name) {
    const opening = name && name !== open; // the live view puts the same panel back: no animation then
    open = name;
    for (const section of document.querySelectorAll(".detail")) section.hidden = section.id !== `etape-${name}`;
    for (const node of nodes) node.setAttribute("aria-expanded", String(node.dataset.node === name));
    if (opening) document.getElementById(`etape-${name}`).classList.add("opened");
    history.replaceState(null, "", name ? `#etape-${name}` : location.pathname + location.search);
  }
  for (const node of nodes) {
    node.addEventListener("click", () => show(open === node.dataset.node ? null : node.dataset.node));
    node.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); node.dispatchEvent(new MouseEvent("click")); }
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !open) return;
    const was = nodes.find((node) => node.dataset.node === open);
    show(null);
    was.focus();
  });
  const asked = location.hash.match(/^#etape-(\w+)$/);
  if (asked && document.getElementById(`etape-${asked[1]}`)) show(asked[1]);
  return () => { if (open) show(open); };
}

// --- a past processing, played again ---

function replay(panel) {
  const moments = JSON.parse(panel.dataset.moments);
  let speed = Number(panel.dataset.speed);
  const button = panel.querySelector(".play"), slider = panel.querySelector("input"), clock = panel.querySelector("output"), said = panel.querySelector(".said");
  const end = Number(slider.max), rows = document.querySelectorAll("#steps li"), found = document.querySelectorAll("[data-after]:not([data-after=''])");
  let playing = null;

  function show(time) {
    const moment = moments.findLast((m) => m.at <= time) || moments[0], last = moment === moments.at(-1);
    slider.value = time;
    clock.textContent = duration(time);
    slider.setAttribute("aria-valuetext", `${duration(time)}, ${moment.said}`);
    draw(moment);
    said.textContent = !last && moment.doing ? `${moment.doing}…` : moment.said;
    rows.forEach((row, i) => { row.classList.toggle("off", i >= moment.count); row.classList.toggle("now", !last && i === moment.count - 1); });
    replayPlan(moment.count, last);
    for (const part of found) {
      const later = !last && !DONE.includes(moment.nodes[part.dataset.after] || "ok");
      if (playing !== null && part.classList.contains("later") && !later) for (const letter of part.querySelectorAll(".letter")) typeOut(letter);
      part.classList.toggle("later", later);
    }
  }
  function stop() {
    cancelAnimationFrame(playing);
    playing = null;
    button.textContent = Number(slider.value) >= end ? "Revoir le traitement" : "Reprendre";
  }
  function play() {
    const from = Number(slider.value) >= end ? 0 : Number(slider.value), began = performance.now();
    button.textContent = "Pause";
    playing = requestAnimationFrame(function step(now) {
      const time = Math.min(end, from + Math.max(0, now - began) / 1000 * speed);
      show(time);
      if (time < end) playing = requestAnimationFrame(step);
      else stop();
    });
  }
  button.addEventListener("click", () => (playing === null ? play() : stop()));
  // One mark per step on the bar: a click goes back to that moment.
  const ticks = panel.querySelector(".ticks"), placed = new Set();
  for (const moment of moments.slice(1)) {
    const share = end ? moment.at / end : 0, place = Math.round(share * 200);
    if (placed.has(place)) continue;
    placed.add(place);
    const tick = document.createElement("span");
    tick.dataset.said = moment.said; // shown above the mark on hover
    tick.style.left = `calc(8px + (100% - 16px) * ${share})`;
    tick.addEventListener("click", () => { if (playing !== null) stop(); show(moment.at); stop(); });
    ticks.append(tick);
  }
  // The speed can change during the replay. The page always says which one runs.
  for (const choice of panel.querySelectorAll("[data-speed]")) {
    choice.addEventListener("click", () => {
      speed = Number(choice.dataset.speed);
      panel.querySelectorAll("[data-speed]").forEach((other) => other.setAttribute("aria-pressed", String(other === choice)));
      panel.querySelector(".speed").textContent = `×${speed}`;
      if (playing !== null) { stop(); play(); }
    });
  }
  slider.addEventListener("input", () => { if (playing !== null) stop(); show(Number(slider.value)); if (playing === null) stop(); });
}

// The Draft writes itself when it appears: text in a page, or the value of the field the Assistant edits.
function typeOut(target, seconds = 2.4) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const field = "value" in target, text = field ? target.value : target.textContent, began = performance.now();
  requestAnimationFrame(function step(now) {
    const shown = Math.min(text.length, Math.ceil(text.length * (now - began) / (seconds * 1000)));
    if (field) target.value = text.slice(0, shown); else target.textContent = text.slice(0, shown);
    if (shown < text.length) requestAnimationFrame(step);
    else target.dispatchEvent(new Event("input"));
  });
}

// --- Ctrl+K: go anywhere by typing, or press a button of the page ---

const plain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
let palette = null;

async function openPalette() {
  palette = await (palette || (palette = buildPalette()));
  if (palette.dialog.open) return;
  palette.dialog.showModal();
  palette.field.value = "";
  palette.fill();
  palette.field.focus();
}

async function buildPalette() {
  const agent = new URLSearchParams(location.search).get("agent") || "";
  const found = await fetch(`/commandes${agent ? `?agent=${encodeURIComponent(agent)}` : ""}`).then((r) => (r.ok ? r.json() : [])).catch(() => []);
  // The buttons of this page come first: they act on what is open.
  const here = [...document.querySelectorAll("main button.main, main .play, .mails button, main a.button")].map((b) => ({ label: `${b.querySelector(".label")?.textContent || b.textContent.trim()} ${b.closest("li")?.querySelector("b")?.textContent || ""}`.trim(), hint: "sur cette page", run: () => b.click() }));
  const commands = [...here, ...found];
  const dialog = document.createElement("dialog"), field = document.createElement("input"), list = document.createElement("ul");
  dialog.className = "palette";
  dialog.setAttribute("aria-label", "Aller à");
  Object.assign(field, { type: "search", placeholder: "Un Ticket, une page, une action", autocomplete: "off" });
  field.setAttribute("aria-label", "Chercher");
  field.setAttribute("role", "combobox");
  field.setAttribute("aria-controls", "palette-list");
  list.id = "palette-list";
  list.setAttribute("role", "listbox");
  dialog.append(field, list);
  document.body.append(dialog);
  let shown = [], chosen = 0;
  function mark() {
    list.querySelectorAll("li").forEach((li, i) => li.setAttribute("aria-selected", String(i === chosen)));
    const item = list.children[chosen];
    if (item) { field.setAttribute("aria-activedescendant", item.id); item.scrollIntoView({ block: "nearest" }); }
  }
  function fill() {
    const words = plain(field.value).split(/\s+/).filter(Boolean);
    shown = commands.filter((c) => words.every((w) => plain(`${c.label} ${c.hint}`).includes(w))).slice(0, 12);
    chosen = 0;
    list.replaceChildren(...shown.map((c, i) => {
      const li = document.createElement("li");
      li.id = `palette-${i}`;
      li.setAttribute("role", "option");
      li.append(Object.assign(document.createElement("span"), { textContent: c.label }), Object.assign(document.createElement("small"), { textContent: c.hint }));
      li.addEventListener("click", () => go(c));
      return li;
    }));
    if (!shown.length) list.append(Object.assign(document.createElement("li"), { className: "none", textContent: "Rien ne correspond" }));
    mark();
  }
  function go(command) {
    dialog.close();
    if (command.run) command.run(); else location.href = command.href;
  }
  field.addEventListener("input", fill);
  field.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); chosen = (chosen + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % Math.max(shown.length, 1); mark(); }
    else if (e.key === "Enter" && shown[chosen]) { e.preventDefault(); go(shown[chosen]); }
  });
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); }); // a click outside closes it
  return { dialog, field, fill };
}

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
});
$(".find")?.addEventListener("click", openPalette);
if ($(".find")) palette = buildPalette(); // ready before the first Ctrl+K, so no key typed is lost

// --- the first page: a circle of the next page grows from the click ---

function enter(splash) {
  splash.addEventListener("click", (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    e.preventDefault();
    const cover = document.createElement("div"), x = e.clientX || innerWidth / 2, y = e.clientY || innerHeight / 2;
    cover.className = "reveal";
    cover.style.setProperty("--x", `${x}px`);
    cover.style.setProperty("--y", `${y}px`);
    cover.addEventListener("animationend", () => { location.href = splash.href; });
    document.body.append(cover);
  });
}

// --- the list, the Draft, the keyboard ---

function filterTickets(field) {
  const rows = [...document.querySelectorAll(".tickets li")];
  field.addEventListener("input", () => {
    const words = field.value.toLowerCase().split(/\s+/);
    for (const row of rows) row.hidden = !words.every((word) => row.textContent.toLowerCase().includes(word));
    $("#nothing").hidden = rows.some((row) => !row.hidden);
  });
}

// --- the success table: a column lights up with what each variant did, the easy Tickets unfold on demand ---

function marks(table) {
  const tip = document.createElement("div");
  tip.className = "tip";
  tip.hidden = true;
  document.body.append(tip);
  let lit = null;
  function light(column) {
    if (column === lit) return;
    lit = column;
    table.classList.toggle("lighting", column !== null);
    table.querySelectorAll(".lit").forEach((e) => e.classList.remove("lit"));
    tip.hidden = column === null;
    if (column === null) return;
    table.querySelectorAll(`[data-col="${column}"]`).forEach((e) => e.classList.add("lit"));
    const head = table.querySelector(`th[data-col="${column}"]`), box = head.getBoundingClientRect();
    const line = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
    tip.replaceChildren(line("b", head.textContent), ...head.dataset.says.split(" · ").map((said) => line("span", said)));
    tip.style.left = `${box.left + box.width / 2}px`;
    tip.style.top = `${box.top - 6}px`;
  }
  const columnOf = (e) => e.target.closest("[data-col]")?.dataset.col ?? null;
  table.addEventListener("pointerover", (e) => light(columnOf(e)));
  table.addEventListener("pointerleave", () => light(null));
  table.addEventListener("focusin", (e) => light(columnOf(e)));
  table.addEventListener("focusout", () => light(null));
  for (const frame of [window, table.closest(".scroll")]) frame.addEventListener("scroll", () => light(null), { passive: true }); // the tip does not follow
  for (const rate of table.querySelectorAll("[data-part]")) rate.style.setProperty("--part", rate.dataset.part);
  const button = $(".unfold"), hidden = table.querySelectorAll("th.easy").length;
  button?.addEventListener("click", () => {
    const open = table.classList.toggle("unfolded");
    button.setAttribute("aria-pressed", String(open));
    button.textContent = open ? "Replier les Tickets réussis partout" : `Montrer les ${hidden} Tickets réussis par toutes les variantes`;
  });
}

// The inbox: a line whose Ticket is being processed says what the Agent does, and the page comes back when it is done.
function followMail(line) {
  const source = new EventSource(line.dataset.live);
  source.onmessage = (message) => {
    const moment = JSON.parse(message.data);
    line.textContent = moment.waiting ? "En file d'attente" : `${moment.doing || "L'agent travaille"}…`;
  };
  source.addEventListener("done", () => { source.close(); location.reload(); });
}

// The report: the contents say which section is being read.
function contents(toc) {
  const links = new Map([...toc.querySelectorAll("a")].map((a) => [a.hash.slice(1), a]));
  const seen = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      links.forEach((a) => a.removeAttribute("aria-current"));
      links.get(entry.target.id)?.setAttribute("aria-current", "true");
    }
  }, { rootMargin: "0px 0px -70% 0px" });
  links.forEach((_, id) => { const section = document.getElementById(id); if (section) seen.observe(section); });
}

function watchDraft(text) {
  const button = text.form.querySelector("button.main");
  const label = button.querySelector(".label");
  const name = () => { label.textContent = text.value.trim() === text.dataset.proposal.trim() ? "Valider la réponse" : "Valider ma version"; };
  text.addEventListener("input", name);
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); button.click(); } });
  name();
  if (sessionStorage.getItem("type-draft") === location.pathname) { sessionStorage.removeItem("type-draft"); typeOut(text); }
}

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input:not([type=radio]), textarea, select")) return;
  const neighbor = $(`[data-key="${CSS.escape(e.key.toLowerCase())}"]`), reject = $(".reject");
  if (neighbor) neighbor.click();
  else if (e.key.toLowerCase() === "r" && reject) { e.preventDefault(); reject.open = true; $("#comment").focus(); }
});

// The code of a file, copied as it was sent; the button says it worked.
document.addEventListener("click", async (e) => {
  const button = e.target.closest("button.copy");
  if (!button) return;
  try { await navigator.clipboard.writeText(button.dataset.copy); button.textContent = "Copié"; }
  catch { button.textContent = "Copie impossible"; }
  setTimeout(() => { button.textContent = "Copier"; }, 1600);
});

// Validating sends after five seconds: until then, the toast takes it back. A second Ctrl + Enter or click sends at once.
let pending = null;
document.addEventListener("submit", (e) => {
  const button = e.submitter;
  if (!button || button.value !== "send") return;
  e.preventDefault();
  if (pending) { pending.send(); return; }
  const form = e.target, toast = document.createElement("div"), undo = document.createElement("button");
  toast.className = "toast undoable";
  toast.setAttribute("role", "status");
  undo.type = "button";
  undo.textContent = "Annuler";
  const said = Object.assign(document.createElement("span"), { textContent: "Réponse validée, envoi dans 5 s" });
  toast.append(said, undo, Object.assign(document.createElement("i"), { className: "fuse" }));
  document.body.append(toast);
  undo.focus();
  const end = () => { clearTimeout(timer); clearInterval(clock); pending = null; toast.remove(); };
  pending = {
    send() {
      end();
      form.append(Object.assign(document.createElement("input"), { type: "hidden", name: button.name, value: button.value })); // submit() leaves the button out
      form.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      form.submit();
    },
    cancel() { end(); button.focus(); },
  };
  const timer = setTimeout(() => pending.send(), 5000);
  let left = 5;
  const clock = setInterval(() => { left -= 1; if (left > 0) said.textContent = `Réponse validée, envoi dans ${left} s`; }, 1000); // the words count down too: the fuse alone says nothing without motion
  undo.addEventListener("click", () => pending?.cancel());
  toast.addEventListener("keydown", (k) => { if (k.key === "Escape") pending?.cancel(); });
}, true);

// A second click must not send the form twice.
document.addEventListener("submit", (e) => { if (!e.defaultPrevented) setTimeout(() => e.target.querySelectorAll("button").forEach((b) => { b.disabled = true; })); });
addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });

// Just after a Decision: the next Ticket is one key away, and a reload does not announce it again.
if ($(".fresh")) {
  // A short toast says what was done; the banner stays on the page. The banner already speaks to screen readers.
  const toast = Object.assign(document.createElement("p"), { className: "toast", textContent: $(".fresh span").textContent.split(".")[0] });
  toast.setAttribute("aria-hidden", "true");
  document.body.append(toast);
  setTimeout(() => toast.classList.add("gone"), 3200);
  toast.addEventListener("transitionend", () => toast.remove());
  $(".fresh .button")?.focus();
  history.replaceState(null, "", location.href.replace(/&fait=1/, ""));
}
if ($(".plan")) fillBar($(".plan"));
const reopen = $(".graph [role=button]") ? choose() : () => {}; // the live view replaces the panels: the open one stays open
const parts = [[".live", follow], [".player", replay], ["#filter", filterTickets], ["#message", watchDraft], [".marks", marks], [".toc", contents], [".splash", enter]];
for (const [selector, setUp] of parts) if ($(selector)) setUp($(selector));
document.querySelectorAll(".mails [data-live]").forEach(followMail);

// A box that scrolls sideways fades at its right edge while there is more to see.
function edges(box) {
  const update = () => box.classList.toggle("more", box.scrollLeft + box.clientWidth < box.scrollWidth - 1);
  box.addEventListener("scroll", update, { passive: true });
  new ResizeObserver(update).observe(box);
}
document.querySelectorAll(".scroll").forEach(edges);

// In the inbox, J and K walk the Tickets like a mail client; Enter opens the one in focus.
const rows = $("[data-rows]");
if (rows) document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input, textarea, select, dialog")) return;
  const key = e.key.toLowerCase();
  if (key !== "j" && key !== "k") return;
  const links = [...rows.querySelectorAll("a.open")], at = links.indexOf(document.activeElement.closest("a.open"));
  const next = links[Math.max(0, Math.min(links.length - 1, at < 0 ? 0 : at + (key === "j" ? 1 : -1)))];
  e.preventDefault();
  next?.focus();
  next?.scrollIntoView({ block: "nearest" });
});
