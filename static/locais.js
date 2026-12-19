(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const panel = el('locais'), field = el('localizacoes'), search = el('buscar-local');
  const suggestions = el('sugestoes'), status = el('geo-status'), chips = el('selecionados');
  let selected = JSON.parse(field.value);
  let timer, request, boundary;
  const map = L.map('mapa', {scrollWheelZoom:false, doubleClickZoom:false, minZoom:2});
  const layers = L.layerGroup().addTo(map);
  const brazil = () => map.fitBounds([[-34,-74],[6,-34]], {padding:[5,5]});
  brazil();
  el('ver-br').onclick = brazil;
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom:19, referrerPolicy:'strict-origin-when-cross-origin',
    attribution:'<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap</a> contributors'
  }).addTo(map);
  new ResizeObserver(() => map.invalidateSize()).observe(el('mapa'));

  function message(text = '', error = false) {
    status.classList.toggle('erro', error);
    status.textContent = text;
  }
  function name(item) {
    if (item.type === 'country') return 'Brasil inteiro';
    if (item.type === 'region') return item.name + ' · Estado inteiro';
    if (item.type === 'city') return [item.name, item.region].filter(Boolean).join(' / ') + ' · Cidade';
    return 'Pino · ' + item.latitude.toFixed(5) + ', ' + item.longitude.toFixed(5);
  }
  function sync() {
    field.value = JSON.stringify(selected);
    el('location-preview').textContent = selected.map(item => name(item) +
      (item.radius ? ' · ' + item.radius + ' km' : '')).join(' • ') || '—';
  }
  function button(text, action) {
    const node = document.createElement('button');
    node.type = 'button';
    node.textContent = text;
    node.onclick = action;
    return node;
  }
  function resetSearch() {
    clearTimeout(timer);
    request?.abort();
    search.value = '';
    suggestions.replaceChildren();
    message();
  }
  function add(item) {
    resetSearch();
    if (item.type === 'country') {
      selected = [item];
      brazil();
    } else {
      if (selected.some(other => same(other, item))) return message('Localização já selecionada.');
      selected = selected.filter(other => other.type !== 'country');
      if (item.type === 'city') item.radius = 17;
      selected.push(item);
    }
    render();
    if (item.type === 'city' && Number.isFinite(item.latitude)) {
      const center = L.latLng(item.latitude, item.longitude);
      map.fitBounds(center.toBounds(item.radius * 2000), {padding:[15,15]});
    }
  }
  function same(a,b) {
    return a.type === b.type && (a.type === 'custom'
      ? a.latitude === b.latitude && a.longitude === b.longitude : a.key === b.key);
  }
  el('todo-br').onclick = () => add({type:'country', key:'BR'});

  function render() {
    layers.clearLayers();
    chips.replaceChildren();
    const all = selected[0]?.type === 'country';
    el('todo-br').setAttribute('aria-pressed', String(all));
    el('br-aviso').hidden = !all;
    for (const item of selected) {
      const chip = document.createElement('div');
      chip.className = 'geo-chip';
      const row = document.createElement('div');
      row.className = 'geo-top';
      const title = document.createElement('strong');
      title.textContent = name(item);
      const remove = button('×', () => {
        selected = selected.filter(other => other !== item);
        message();
        render();
      });
      remove.setAttribute('aria-label', 'Remover ' + name(item));
      row.append(title, remove);
      chip.append(row);
      chips.append(chip);
      if (!item.radius) continue;
      const custom = item.type === 'custom';
      let circle;
      if (Number.isFinite(item.latitude) && Number.isFinite(item.longitude)) {
        const center = [item.latitude, item.longitude];
        circle = L.circle(center, {radius:item.radius*1000, color:'#245cea', weight:2, interactive:false}).addTo(layers);
        const marker = L.marker(center, {draggable:custom, title:name(item)}).addTo(layers);
        marker.on('drag', () => circle.setLatLng(marker.getLatLng()));
        marker.on('dragend', () => pin(marker.getLatLng(), item));
      }
      const label = document.createElement('label');
      const range = document.createElement('input');
      range.type = 'range';
      range.min = custom ? 1 : 17;
      range.max = 80;
      range.value = item.radius;
      range.setAttribute('aria-label', 'Raio em km de ' + name(item));
      const output = document.createElement('output');
      output.textContent = item.radius + ' km';
      range.oninput = () => {
        item.radius = range.valueAsNumber;
        output.textContent = item.radius + ' km';
        circle?.setRadius(item.radius*1000);
        sync();
      };
      label.append('Raio', range, output);
      chip.append(label);
    }
    sync();
  }

  function inside(x,y) {
    return boundary.some(polygon => {
      let hit = false;
      for (const ring of polygon) {
        let [a,b] = ring[ring.length-1];
        for (const [u,v] of ring) {
          if ((v>y) !== (b>y) && x < (a-u)*(y-v)/(b-v)+u) hit = !hit;
          a=u; b=v;
        }
      }
      return hit;
    });
  }
  async function pin(point, previous) {
    try {
      if (!boundary) boundary = await fetch(panel.dataset.brasil).then(response => response.json());
    } catch {
      render();
      return message('Não foi possível validar o pino. Tente novamente.', true);
    }
    const item = {type:'custom', latitude:+point.lat.toFixed(6), longitude:+point.lng.toFixed(6),
                  radius:previous?.radius || 5};
    if (!inside(item.longitude, item.latitude) || selected.some(other => other !== previous && same(other,item))) {
      render();
      return message('Escolha um novo ponto dentro do Brasil.', true);
    }
    if (previous) {
      Object.assign(previous,item);
      message();
      render();
    } else add(item);
    if (map.getZoom() < 9) map.setView(point, 10);
  }
  map.on('click', event => pin(event.latlng));

  search.addEventListener('input', () => {
    clearTimeout(timer);
    request?.abort();
    suggestions.replaceChildren();
    message();
    const q = search.value.trim();
    if (q.length < 2) return;
    timer = setTimeout(async () => {
      const controller = new AbortController();
      request = controller;
      message('Buscando na Meta…');
      try {
        const response = await fetch(panel.dataset.url + '?q=' + encodeURIComponent(q), {signal:controller.signal});
        const data = await response.json();
        if (controller.signal.aborted) return;
        if (!response.ok) {
          message('', true);
          mostrarErroMeta(status, data);
          return;
        }
        message(data.length ? '' : 'Nenhuma localização encontrada. Tente outro nome.');
        for (const item of data) suggestions.append(button('+ ' + name(item), () => add(item)));
      } catch {
        if (!controller.signal.aborted) message('Falha na busca. Tente novamente.', true);
      }
    }, 375);
  });
  search.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      suggestions.querySelector('button')?.click();
    }
  });
  function check(event) {
    if (selected.length) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    message('Selecione pelo menos uma localização para anunciar.', true);
    panel.scrollIntoView({block:'center'});
    (search.offsetWidth ? search : el('todo-br')).focus({preventScroll:true});
  }
  field.form.addEventListener('submit', check);
  field.form.querySelector('[type=submit]').addEventListener('click', check);
  render();
})();