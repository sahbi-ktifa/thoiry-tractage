'use strict';

const STORAGE_KEY = 'thoiry-tractage-v1';
const COLORS = ['#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4', '#42d4f4', '#f032e6', '#9a6324', '#469990', '#808000', '#000075', '#a9a9a9'];
const FREE_COLOR = '#7b8794';
const PLAN_IGN = 'https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2'
    + '&STYLE=normal&TILEMATRIXSET=PM&FORMAT=image/png&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}';
const ATTRIBUTION = 'Fond © IGN – Données : BAN, IGN BD TOPO';

let streets = [];
const streetById = new Map();
const layerById = new Map();
let state = loadState();
let map;

function loadState() {
    try {
        const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
        if (saved && Array.isArray(saved.persons)) return saved;
    } catch (e) {
        // A broken save starts an empty plan.
    }
    return {persons: [], activeId: null};
}

// A street cut into sections since the plan was saved stays with its person, as all its sections, and the
// sections of a street joined again since then become the whole street.
function keepKnownStreets(person) {
    const known = person.streets.flatMap((id) => {
        if (streetById.has(id)) return [id];
        const whole = id.replace(/_t\d+$/, '');
        if (streetById.has(whole)) return [whole];
        return streets.filter((s) => s.rue_id === id).map((s) => s.id);
    });
    person.streets = [...new Set(known)];
}

function save() {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
}

function ownerOf(streetId) {
    return state.persons.find((p) => p.streets.includes(streetId));
}

function activePerson() {
    return state.persons.find((p) => p.id === state.activeId);
}

function boxesOf(person) {
    return person.streets.reduce((sum, id) => sum + (streetById.get(id)?.boites || 0), 0);
}

function nextColor() {
    const used = new Set(state.persons.map((p) => p.color));
    return COLORS.find((c) => !used.has(c)) || COLORS[state.persons.length % COLORS.length];
}

function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}

function toggleStreet(streetId) {
    const person = activePerson();
    if (!person) {
        document.getElementById('hint').textContent = 'Ajoutez ou choisissez d’abord une personne.';
        return;
    }
    const owner = ownerOf(streetId);
    if (owner) owner.streets = owner.streets.filter((id) => id !== streetId);
    if (owner !== person) person.streets.push(streetId);
    save();
    render();
}

function distance(a, b) {
    const dx = (a[0] - b[0]) * Math.cos(48.87 * Math.PI / 180);
    return Math.hypot(dx, a[1] - b[1]);
}

function orderByProximity(person) {
    if (person.streets.length < 3) return;
    const rest = person.streets.slice(1);
    const ordered = [person.streets[0]];
    while (rest.length) {
        const last = streetById.get(ordered[ordered.length - 1]).centre;
        rest.sort((a, b) => distance(streetById.get(a).centre, last) - distance(streetById.get(b).centre, last));
        ordered.push(rest.shift());
    }
    person.streets = ordered;
}

function styleOf(streetId, highlighted) {
    const owner = ownerOf(streetId);
    return {
        color: owner ? owner.color : FREE_COLOR,
        weight: highlighted ? 9 : (owner ? 6 : 4),
        opacity: owner ? 0.95 : 0.6,
        fillColor: owner ? owner.color : FREE_COLOR,
        fillOpacity: 0.9,
    };
}

function isBuilding(street) {
    return street.type === 'immeuble';
}

function tooltipOf(street) {
    const owner = ownerOf(street.id);
    const detail = isBuilding(street)
        ? `Immeuble · ${street.boites} boîtes`
        : `${street.boites} boîte${street.boites > 1 ? 's' : ''} · ${street.adresses.length} adresse${street.adresses.length > 1 ? 's' : ''}`;
    return `<strong>${escapeHtml(street.nom)}</strong><br>${detail}`
        + (owner ? `<br>${escapeHtml(owner.name)}` : '<br><em>non attribué</em>');
}

function buildingIcon(street, highlighted) {
    const owner = ownerOf(street.id);
    return L.divIcon({
        className: '',
        html: `<div class="building-marker${highlighted ? ' building-marker--highlighted' : ''}${owner ? '' : ' building-marker--free'}"`
            + ` style="background:${owner ? owner.color : FREE_COLOR}">${street.boites}</div>`,
        iconSize: [28, 28],
        iconAnchor: [14, 14],
    });
}

function refreshLayer(street, highlighted) {
    const layer = layerById.get(street.id);
    if (isBuilding(street)) {
        layer.setIcon(buildingIcon(street, highlighted));
    } else {
        layer.setStyle(styleOf(street.id, highlighted));
    }
}

function streetLayer(feature, interactive) {
    return L.geoJSON(feature, {
        interactive,
        pointToLayer: (f, latlng) => L.circleMarker(latlng, {radius: 6}),
    });
}

function buildMap() {
    map = L.map('map', {preferCanvas: false});
    L.tileLayer(PLAN_IGN, {maxZoom: 19, attribution: ATTRIBUTION}).addTo(map);
    const all = L.featureGroup();
    for (const street of streets) {
        const layer = isBuilding(street)
            ? L.marker([street.centre[1], street.centre[0]], {icon: buildingIcon(street, false), zIndexOffset: 1000})
            : streetLayer(street.feature, true);
        layer.bindTooltip(() => tooltipOf(street), {sticky: !isBuilding(street)});
        layer.on('click', () => toggleStreet(street.id));
        layer.on('mouseover', () => refreshLayer(street, true));
        layer.on('mouseout', () => refreshLayer(street, false));
        layer.addTo(all);
        layerById.set(street.id, layer);
    }
    all.addTo(map);
    map.fitBounds(all.getBounds(), {padding: [20, 20]});
}

function renderSummary() {
    const total = streets.reduce((sum, s) => sum + s.boites, 0);
    const assigned = state.persons.reduce((sum, p) => sum + boxesOf(p), 0);
    const buildings = streets.filter(isBuilding).length;
    document.getElementById('summary').textContent =
        `${streets.length - buildings} rues · ${buildings} immeubles · ${total} boîtes · ${total - assigned} encore à attribuer`;
}

function partsOf(person) {
    const buildings = person.streets.filter((id) => isBuilding(streetById.get(id))).length;
    const roads = person.streets.length - buildings;
    const text = [];
    if (roads) text.push(`${roads} rue${roads > 1 ? 's' : ''}`);
    if (buildings) text.push(`${buildings} immeuble${buildings > 1 ? 's' : ''}`);
    return text.join(' · ') || 'rien';
}

function renderPersons() {
    const list = document.getElementById('persons');
    list.innerHTML = '';
    for (const person of state.persons) {
        const item = document.createElement('li');
        item.className = 'person' + (person.id === state.activeId ? ' person--active' : '');
        item.style.setProperty('--color', person.color);
        item.innerHTML = `<span class="person__dot"></span>
            <span class="person__name">${escapeHtml(person.name)}</span>
            <span class="person__count">${partsOf(person)} · ${boxesOf(person)} boîtes</span>
            <button type="button" data-action="order" title="Classer les rues par proximité">⇅</button>
            <button type="button" data-action="print" title="Imprimer sa feuille">🖨</button>
            <button type="button" data-action="delete" title="Supprimer">✕</button>`;
        item.addEventListener('click', (event) => {
            const action = event.target.dataset.action;
            if (action === 'delete') {
                if (!confirm(`Supprimer ${person.name} ? Ses rues et immeubles redeviendront libres.`)) return;
                state.persons = state.persons.filter((p) => p !== person);
                if (state.activeId === person.id) state.activeId = state.persons[0]?.id || null;
            } else if (action === 'order') {
                orderByProximity(person);
            } else if (action === 'print') {
                printSheets([person]);
                return;
            } else {
                state.activeId = person.id;
            }
            save();
            render();
        });
        list.appendChild(item);
    }
    const person = activePerson();
    document.getElementById('hint').textContent = person
        ? `Cliquez sur une rue ou un immeuble (carte ou liste) pour l’attribuer à ${person.name}, ou le lui retirer.`
        : (state.persons.length ? 'Choisissez une personne.' : 'Ajoutez les personnes qui distribuent.');
}

function renderStreets() {
    const filter = document.getElementById('street-filter').value;
    const sort = document.getElementById('street-sort').value;
    const search = document.getElementById('street-search').value.trim().toLowerCase();
    const person = activePerson();
    let shown = streets.filter((s) => s.nom.toLowerCase().includes(search));
    if (filter === 'free') shown = shown.filter((s) => !ownerOf(s.id));
    if (filter === 'active') {
        shown = person ? person.streets.map((id) => streetById.get(id)).filter((s) => s.nom.toLowerCase().includes(search)) : [];
    } else if (sort === 'boxes') {
        shown = [...shown].sort((a, b) => b.boites - a.boites);
    }
    const list = document.getElementById('streets');
    list.innerHTML = '';
    for (const street of shown) {
        const owner = ownerOf(street.id);
        const item = document.createElement('li');
        item.className = 'street';
        if (owner) item.style.setProperty('--color', owner.color);
        const moves = filter === 'active'
            ? '<button type="button" data-move="-1" title="Monter">↑</button><button type="button" data-move="1" title="Descendre">↓</button>'
            : '';
        item.innerHTML = `<span class="street__dot"></span>
            <span class="street__name">${isBuilding(street) ? '🏢 ' : ''}${escapeHtml(street.nom)}${owner ? `<br><span class="street__owner">${escapeHtml(owner.name)}</span>` : ''}</span>
            ${moves}<span class="street__boxes">${street.boites}</span>`;
        item.addEventListener('click', (event) => {
            const move = Number(event.target.dataset.move);
            if (move && person) {
                const index = person.streets.indexOf(street.id);
                const target = index + move;
                if (target < 0 || target >= person.streets.length) return;
                [person.streets[index], person.streets[target]] = [person.streets[target], person.streets[index]];
                save();
                render();
                return;
            }
            toggleStreet(street.id);
        });
        item.addEventListener('mouseenter', () => refreshLayer(street, true));
        item.addEventListener('mouseleave', () => refreshLayer(street, false));
        list.appendChild(item);
    }
}

function renderMap() {
    for (const street of streets) refreshLayer(street, false);
}

function render() {
    renderSummary();
    renderPersons();
    renderStreets();
    renderMap();
}

function addressesText(street) {
    if (isBuilding(street)) return `Immeuble : ${street.boites} boîtes à cette adresse`;
    const numbered = street.adresses.filter((a) => a.n);
    const parts = numbered.map((a) => (a.b > 1 ? `${a.n} (${a.b})` : a.n));
    const unnumbered = street.adresses.length - numbered.length;
    if (unnumbered) parts.push(`${unnumbered} sans numéro`);
    const apart = street.immeubles?.length
        ? ` · sans le${street.immeubles.length > 1 ? 's' : ''} n° ${street.immeubles.join(', ')} (immeuble${street.immeubles.length > 1 ? 's' : ''} compté${street.immeubles.length > 1 ? 's' : ''} à part)`
        : '';
    const onSite = street.compte_terrain ? ` · ${street.boites} boîtes comptées sur place` : '';
    return parts.join(', ') + apart + onSite;
}

function printSheets(persons) {
    const withStreets = persons.filter((p) => p.streets.length);
    if (!withStreets.length) {
        alert('Rien n’est attribué à imprimer.');
        return;
    }
    const container = document.getElementById('sheets');
    container.innerHTML = '';
    document.getElementById('print').classList.add('print--open');
    const loads = [];
    const printDate = new Date().toLocaleDateString('fr-FR');
    for (const person of withStreets) {
        const sheet = document.createElement('section');
        sheet.className = 'sheet';
        const rows = person.streets.map((id, index) => {
            const street = streetById.get(id);
            return `<tr><td>${index + 1}</td><td><strong>${isBuilding(street) ? '🏢 ' : ''}${escapeHtml(street.nom)}</strong><br>${escapeHtml(addressesText(street))}</td>
                <td class="num">${street.boites}</td><td><div class="done"></div></td></tr>`;
        }).join('');
        sheet.innerHTML = `<h2>Tournée de ${escapeHtml(person.name)}</h2>
            <p class="sheet__total"><strong>${boxesOf(person)} boîtes aux lettres</strong> · ${partsOf(person)} · Thoiry · ${printDate}</p>
            <div class="sheet__map"></div>
            <table><thead><tr><th>#</th><th>Rue ou immeuble, numéros (boîtes si plus d’une)</th><th>Boîtes</th><th>Fait</th></tr></thead>
            <tbody>${rows}</tbody></table>
            <p class="sheet__note">Nombre de boîtes estimé à partir des logements recensés (IGN BD TOPO) et des adresses (BAN).</p>`;
        container.appendChild(sheet);

        const sheetMap = L.map(sheet.querySelector('.sheet__map'), {zoomControl: false, attributionControl: false});
        L.tileLayer(PLAN_IGN, {maxZoom: 19}).addTo(sheetMap);
        const group = L.featureGroup();
        person.streets.forEach((id, index) => {
            const street = streetById.get(id);
            const layer = streetLayer(street.feature, false);
            layer.setStyle({color: person.color, weight: 7, opacity: 0.9, fillColor: person.color, fillOpacity: 0.9});
            layer.addTo(group);
            L.marker([street.centre[1], street.centre[0]], {opacity: 0})
                .bindTooltip(String(index + 1), {permanent: true, direction: 'center', className: 'street-label'})
                .addTo(group);
        });
        group.addTo(sheetMap);
        loads.push({sheetMap, group});
    }
    for (const {sheetMap, group} of loads) {
        sheetMap.invalidateSize();
        sheetMap.fitBounds(group.getBounds(), {padding: [25, 25], maxZoom: 17});
    }
}

function closePreview() {
    document.getElementById('print').classList.remove('print--open');
    document.getElementById('sheets').innerHTML = '';
}

function exportPlan() {
    const blob = new Blob([JSON.stringify(state, null, 2)], {type: 'application/json'});
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = `tournees-thoiry-${new Date().toISOString().slice(0, 10)}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
}

function importPlan(file) {
    file.text().then((text) => {
        const plan = JSON.parse(text);
        if (!Array.isArray(plan.persons)) throw new Error('format');
        plan.persons.forEach(keepKnownStreets);
        state = {persons: plan.persons, activeId: plan.activeId || plan.persons[0]?.id || null};
        save();
        render();
    }).catch(() => alert('Ce fichier n’est pas un export de tournées.'));
}

function bindControls() {
    document.getElementById('add-person').addEventListener('submit', (event) => {
        event.preventDefault();
        const input = document.getElementById('person-name');
        const name = input.value.trim();
        if (!name) return;
        const person = {id: String(Date.now()), name, color: nextColor(), streets: []};
        state.persons.push(person);
        state.activeId = person.id;
        input.value = '';
        save();
        render();
    });
    for (const id of ['street-filter', 'street-sort']) document.getElementById(id).addEventListener('change', renderStreets);
    document.getElementById('street-search').addEventListener('input', renderStreets);
    document.getElementById('print-all').addEventListener('click', () => printSheets(state.persons));
    document.getElementById('export').addEventListener('click', exportPlan);
    document.getElementById('print-now').addEventListener('click', () => window.print());
    document.getElementById('print-close').addEventListener('click', closePreview);
    document.getElementById('import').addEventListener('change', (event) => {
        if (event.target.files[0]) importPlan(event.target.files[0]);
        event.target.value = '';
    });
    document.getElementById('reset').addEventListener('click', () => {
        if (!confirm('Effacer toutes les personnes et leurs tournées ?')) return;
        state = {persons: [], activeId: null};
        save();
        render();
    });
}

fetch('data/rues.geojson')
    .then((response) => response.json())
    .then((data) => {
        streets = data.features.map((feature) => ({...feature.properties, feature}));
        streets.forEach((s) => streetById.set(s.id, s));
        state.persons.forEach(keepKnownStreets);
        save();
        buildMap();
        bindControls();
        render();
    });
