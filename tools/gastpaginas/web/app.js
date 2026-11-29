"use strict";

const $ = (selector) => document.querySelector(selector);
const state = { overview: null, person: null, party: null, clusterOffset: 0, folder: null, partyPhotos: [], tab: "wie" };
const IGNORED = "-";

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "style") node.style.cssText = value;
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value);
  }
  for (const child of children.flat()) if (child != null) node.append(child);
  return node;
}

function showError(message) {
  $("#error").textContent = message || "";
  $("#error").hidden = !message;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Local-Token": state.overview?.token || "" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Aanvraag mislukt.");
  return data;
}

const safe = (fn) => async (...args) => {
  try { showError(""); await fn(...args); } catch (error) { showError(error.message); }
};
const q = (params) => new URLSearchParams(params).toString();
const thumb = (path, size) => `/thumb?${q(size ? { path, size } : { path })}`;
const crop = (id) => `/crop?${q({ id })}`;
const firstName = (full) => (full === IGNORED ? "niemand" : full.split(" ")[0]);
const pct = (score) => `${Math.round(score * 100)}%`;

// ------------------------------------------------------------ overzicht

async function loadOverview() {
  state.overview = await api("/api/overview");
  const o = state.overview;
  const scan = o.scan;
  const running = scan.state === "running";
  $("#status").textContent = running
    ? `Scannen… ${scan.done}/${scan.total} foto's · ${o.faces} gezichten`
    : `${o.scanned}/${o.total} foto's gescand · ${o.faces} gezichten · ${o.open} nog niet ingedeeld`
      + (scan.state === "error" ? ` · scanfout: ${scan.error}` : "");
  const button = $("#scan");
  button.hidden = !running && !o.pending;
  button.textContent = running ? "Scan stoppen" : `Scan ${o.pending} nieuwe foto's`;
  $("#scan-progress").hidden = !running;
  $("#scan-progress").max = scan.total || 1;
  $("#scan-progress").value = scan.done;
  $("#base-url").value = o.base_url;
  renderPeople();
  renderParties();
  renderLinks();
  if (running) setTimeout(safe(loadOverview), 3000);
}

const allPeople = () => state.overview.parties.flatMap((party) => party.people);

function personSelect(onpick, exclude) {
  return el("select", {
    "aria-label": "Kies wie dit is",
    onchange: (event) => event.target.value && onpick(event.target.value),
  }, el("option", { value: "" }, "Wie is dit?"),
  state.overview.parties.map((party) => el("optgroup", { label: party.names },
    party.people.filter((p) => p.full !== exclude).map((p) => el("option", { value: p.full }, p.full)))),
  el("option", { value: IGNORED }, "Niemand van de lijst"));
}

function renderPeople() {
  $("#people").replaceChildren(...state.overview.parties.map((party) => el("div", { class: "party" },
    el("strong", {}, party.names),
    party.people.map((person) => el("button", {
      class: "pick" + (person.faces ? " done" : ""),
      "aria-current": state.person === person.full ? "true" : "false",
      onclick: safe(() => selectPerson(person.full)),
    }, el("span", {}, person.full), el("small", {}, person.photos ? `${person.photos} foto's` : ""))))));
}

function renderParties() {
  $("#parties").replaceChildren(...state.overview.parties.filter((p) => p.page).map((party) => el("button", {
    class: "pick" + (party.count ? " done" : ""),
    "aria-current": state.party === party.key ? "true" : "false",
    onclick: safe(() => selectParty(party.key)),
  }, el("span", {}, party.names), el("small", {}, `${party.count} foto's`))));
}

// ------------------------------------------------------------ gezichten

function faceTile(face, { checked, onclick, remove, label } = {}) {
  const tile = el("div", { class: "face" + (checked === false ? " off" : "") },
    el("img", { src: crop(face.id), alt: "", loading: "lazy", onclick }),
    el("button", { class: "zoom", title: "Hele foto bekijken", onclick: safe(() => viewPhoto(face.photo, face.id)) }, "⤢"),
    label ? el("span", { class: "label" }, label) : null,
    remove ? el("button", { class: "remove", title: "Niet deze persoon", onclick: remove }, "×") : null);
  return tile;
}

async function viewPhoto(path, highlight) {
  const data = await api(`/api/photo-faces?${q({ path })}`);
  const boxes = data.faces.map((face) => el("span", {
    class: "box" + (face.id === highlight ? " hit" : ""),
    style: `left:${face.box[0] * 100}%;top:${face.box[1] * 100}%;width:${(face.box[2] - face.box[0]) * 100}%;height:${(face.box[3] - face.box[1]) * 100}%`,
  }, face.person ? el("em", {}, firstName(face.person)) : null));
  $("#viewer-title").textContent = path;
  $("#viewer-body").replaceChildren(el("div", { class: "photo-boxes" },
    el("img", { src: thumb(path, "large"), alt: "" }), boxes));
  $("#viewer").showModal();
}

// ------------------------------------------------------------ 1. wie is dit?

async function loadClusters(append = false) {
  const data = await api(`/api/clusters?${q({ offset: state.clusterOffset })}`);
  const cards = data.clusters.map(clusterCard);
  if (append) $("#clusters").append(...cards);
  else $("#clusters").replaceChildren(...(cards.length ? cards
    : [el("p", { class: "hint" }, state.overview.faces ? "Alle gezichten zijn ingedeeld." : "Nog geen gezichten; start eerst een scan.")]));
  $("#more-clusters").hidden = !data.more;
}

function clusterCard(group) {
  const skipped = new Set();
  const faces = group.faces.map((face) => {
    const tile = faceTile(face, {
      onclick: () => {
        skipped.has(face.id) ? skipped.delete(face.id) : skipped.add(face.id);
        tile.classList.toggle("off", skipped.has(face.id));
      },
    });
    return tile;
  });
  const assign = safe(async (person) => {
    const ids = group.ids.filter((id) => !skipped.has(id));
    await api("/api/faces", { person, yes: ids });
    card.remove();
    await loadOverview();
  });
  const guess = group.guess;
  const card = el("article", { class: "card" },
    el("div", { class: "row spread" },
      el("span", { class: "hint" }, `${group.size} gezicht${group.size === 1 ? "" : "en"} op ${group.photos} foto${group.photos === 1 ? "" : "'s"}`
        + (group.size > group.faces.length ? ` (${group.faces.length} getoond, keuze geldt voor alle ${group.size})` : "")),
      el("div", { class: "row" },
        guess ? el("button", { class: "primary", onclick: () => assign(guess.person) }, `Ja, ${guess.person} (${pct(guess.score)})`) : null,
        personSelect(assign),
        el("button", { onclick: () => assign(IGNORED), title: "Bijvoorbeeld avondgasten of fotograaf" }, "Niemand van de lijst"))),
    el("div", { class: "faces" }, faces));
  return card;
}

// ------------------------------------------------------------ 2. per persoon

async function selectPerson(full) {
  state.person = full;
  renderPeople();
  $("#person-empty").hidden = true;
  $("#person-panel").hidden = false;
  $("#person-title").textContent = full;
  document.querySelectorAll(".first").forEach((node) => { node.textContent = firstName(full); });
  await loadCandidates();
}

async function loadCandidates() {
  const data = await api(`/api/candidates?${q({ person: state.person })}`);
  $("#confirmed-count").textContent = data.confirmed.length;
  $("#confirmed").replaceChildren(...(data.confirmed.length
    ? data.confirmed.map((face) => faceTile(face, {
      remove: safe(async () => {
        await api("/api/faces", { person: null, yes: [face.id] });
        await Promise.all([loadCandidates(), loadOverview()]);
      }),
    }))
    : [el("p", { class: "hint" }, "Nog geen gezichten bevestigd. Wijs eerst bij ‘Wie is dit?’ een groepje aan deze persoon toe.")]));
  renderCompanions(data.companions);
  $("#suggest-level").textContent = pct(data.suggest || 0.4);
  $("#candidates-box").hidden = !data.candidates.length;
  state.candidates = data.candidates.map((face) => ({ face, on: face.score >= data.suggest }));
  $("#candidates").replaceChildren(...state.candidates.map((item) => {
    const tile = faceTile(item.face, {
      checked: item.on, label: pct(item.face.score),
      onclick: () => { item.on = !item.on; tile.classList.toggle("off", !item.on); },
    });
    item.tile = tile;
    return tile;
  }));
}

function renderCompanions(data) {
  const box = $("#companions-box");
  box.hidden = !data;
  if (!data) return;
  const first = firstName(state.person);
  $("#mates").textContent = data.mates.join(" & ") || "de groep";
  $("#companions-hint").textContent = data.groups.length
    ? `Onbekende gezichten op de ${data.mate_photos} foto's van ${data.mates.join(" en ")}, gegroepeerd en gesorteerd op hoe vaak ze samen op de foto staan. Ook gezichten die op ‘Niemand van de lijst’ staan, doen mee. Klik eerst op gezichten die er niet bij horen.`
    : `Geen onbekende gezichten gevonden op de foto's van ${data.mates.join(" en ") || "de groep"}. Misschien was ${first} er niet bij, of staat ${first} er niet herkenbaar op.`;
  $("#companions").replaceChildren(...data.groups.map((group) => {
    const skipped = new Set();
    const tiles = group.faces.map((face) => {
      const tile = faceTile(face, {
        label: face.person === IGNORED ? "niemand" : null,
        onclick: () => {
          skipped.has(face.id) ? skipped.delete(face.id) : skipped.add(face.id);
          tile.classList.toggle("off", skipped.has(face.id));
        },
      });
      return tile;
    });
    const save = (isPerson) => safe(async () => {
      const ids = group.ids.filter((id) => !skipped.has(id));
      await api("/api/faces", isPerson ? { person: state.person, yes: ids } : { person: state.person, yes: [], no: group.ids });
      await Promise.all([loadCandidates(), loadOverview()]);
    });
    return el("article", { class: "card" },
      el("div", { class: "row spread" },
        el("span", { class: "hint" }, `${group.photos} foto${group.photos === 1 ? "" : "'s"} samen · ${group.size} gezicht${group.size === 1 ? "" : "en"}`),
        el("div", { class: "row" },
          el("button", { class: "primary", onclick: save(true) }, `Dit is ${first}`),
          el("button", { onclick: save(false) }, `Niet ${first}`))),
      el("div", { class: "faces" }, tiles));
  }));
}

function setAll(on) {
  for (const item of state.candidates || []) {
    item.on = on;
    item.tile.classList.toggle("off", !on);
  }
}

$("#all-on").addEventListener("click", () => setAll(true));
$("#all-off").addEventListener("click", () => setAll(false));
$("#confirm").addEventListener("click", safe(async () => {
  const yes = state.candidates.filter((c) => c.on).map((c) => c.face.id);
  const no = state.candidates.filter((c) => !c.on).map((c) => c.face.id);
  await api("/api/faces", { person: state.person, yes, no });
  await Promise.all([loadCandidates(), loadOverview()]);
  window.scrollTo({ top: 0 });
}));

// ------------------------------------------------------------ 3. foto's per groep

async function selectParty(key) {
  state.party = key;
  renderParties();
  $("#party-empty").hidden = true;
  $("#party-panel").hidden = false;
  $("#party-title").textContent = state.overview.parties.find((p) => p.key === key).names;
  await loadPartyPhotos();
  if (!$("#browse").hidden) await loadBrowse();
}

async function loadPartyPhotos() {
  const data = await api(`/api/party?${q({ key: state.party })}`);
  state.partyPhotos = data.photos;
  const nodes = [];
  let section = null;
  for (const photo of data.photos) {
    if (photo.section !== section) {
      section = photo.section;
      nodes.push(el("p", { class: "section-title" }, section));
    }
    nodes.push(photoTile(photo.path, photo.included, photo.who.length ? photo.who.join(", ") : "handmatig"));
  }
  $("#party-photos").replaceChildren(...(nodes.length ? nodes
    : [el("p", { class: "hint" }, "Nog geen foto's. Herken eerst de personen (stap 1 en 2), of voeg hieronder handmatig foto's toe.")]));
}

function photoTile(path, included, tag) {
  return el("div", { class: "photo " + (included ? "on" : "off") },
    el("button", {
      class: "photo__toggle", title: included ? "Van de pagina halen" : "Op de pagina zetten",
      onclick: safe(async () => {
        await api("/api/photo", { party: state.party, path, include: !included });
        await loadPartyPhotos();
        if (!$("#browse").hidden) await loadBrowse();
        await loadOverview();
      }),
    }, el("img", { src: thumb(path), alt: "", loading: "lazy" }),
    el("span", { class: "check" }, included ? "✓" : "+"),
    tag ? el("span", { class: "tag" }, tag) : null),
    el("button", { class: "zoom", title: "Groot bekijken", onclick: safe(() => viewPhoto(path)) }, "⤢"));
}

async function loadBrowse() {
  const data = await api(`/api/browse?${state.folder ? q({ folder: state.folder }) : ""}`);
  if (!state.folder && data.folders.length) {
    state.folder = data.folders[0].title;
    return loadBrowse();
  }
  $("#folders").replaceChildren(...data.folders.map((f) => el("button", {
    "aria-pressed": f.title === state.folder ? "true" : "false",
    onclick: safe(() => { state.folder = f.title; return loadBrowse(); }),
  }, `${f.title} (${f.count})`)));
  const included = new Set(state.partyPhotos.filter((p) => p.included).map((p) => p.path));
  $("#browse-photos").replaceChildren(...data.photos.map((p) =>
    photoTile(p.path, included.has(p.path), p.scanned ? "" : "niet gescand")));
}

$("#toggle-browse").addEventListener("click", safe(async () => {
  const browse = $("#browse");
  browse.hidden = !browse.hidden;
  $("#toggle-browse").textContent = browse.hidden ? "Foto's handmatig toevoegen" : "Bladeren verbergen";
  if (!browse.hidden) await loadBrowse();
}));

// ------------------------------------------------------------ 4. publiceren

function renderLinks() {
  const base = state.overview.base_url;
  $("#links tbody").replaceChildren(...state.overview.parties.filter((p) => p.page).map((party) => {
    const url = `${base}/g/${party.token}/`;
    return el("tr", {},
      el("td", {}, party.names),
      el("td", {}, String(party.count)),
      el("td", {}, el("code", {}, url)),
      el("td", { class: "row" },
        el("a", { class: "small button-link", href: `/g/${party.token}/`, target: "_blank", rel: "noopener",
          title: "Zoals de pagina er na de laatste bouw uitziet" }, "Bekijk"),
        el("button", { class: "small", onclick: (event) => {
          navigator.clipboard.writeText(url);
          event.target.textContent = "Gekopieerd";
        } }, "Kopieer")));
  }));
}

$("#save-url").addEventListener("click", safe(async () => {
  await api("/api/base-url", { url: $("#base-url").value.trim() });
  await loadOverview();
}));

$("#build").addEventListener("click", safe(async () => {
  await api("/api/build", {});
  await pollBuild();
}));

async function pollBuild() {
  const build = await api("/api/build");
  $("#build-progress").hidden = build.status !== "running";
  $("#build-progress").max = build.total || 1;
  $("#build-progress").value = build.done;
  $("#build").disabled = build.status === "running";
  $("#build-status").textContent = {
    idle: "",
    running: `Foto's verkleinen… ${build.done}/${build.total || "?"}`,
    done: build.result ? `Klaar: ${build.result.pages.length} pagina's met samen ${build.result.photos} verschillende foto's.` : "",
    error: `Bouwen mislukt: ${build.error}`,
  }[build.status];
  if (build.status === "running") setTimeout(safe(pollBuild), 700);
  else if (build.status === "done") await loadOverview();
}

// ------------------------------------------------------------ algemeen

$("#scan").addEventListener("click", safe(async () => {
  await api("/api/scan", state.overview.scan.state === "running" ? { stop: true } : {});
  await loadOverview();
}));

$("#more-clusters").addEventListener("click", safe(async () => {
  state.clusterOffset += 30;
  await loadClusters(true);
}));

document.querySelectorAll("[role=tab]").forEach((tab) => tab.addEventListener("click", safe(async () => {
  state.tab = tab.dataset.tab;
  document.querySelectorAll("[role=tab]").forEach((t) => t.setAttribute("aria-selected", String(t === tab)));
  for (const name of ["wie", "persoon", "fotos", "publiceren"]) $(`#tab-${name}`).hidden = state.tab !== name;
  await loadOverview();
  if (state.tab === "wie") { state.clusterOffset = 0; await loadClusters(); }
  if (state.tab === "persoon" && state.person) await loadCandidates();
  if (state.tab === "fotos" && state.party) await loadPartyPhotos();
})));

safe(async () => {
  await loadOverview();
  await loadClusters();
  await pollBuild();
})();
