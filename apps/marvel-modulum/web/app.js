'use strict';
const byId = id => document.getElementById(id);
const appId = 'marvel-modulum';
const routeFormat = /^[a-f0-9]{16}\/[a-z0-9][a-z0-9._-]{0,31}\/[a-f0-9]{24}$/;
async function loadJSON(name) {
  const res = await fetch(name, {cache:'no-store'});
  if (!res.ok) throw new Error('Could not load the project inventory.');
  return res.json();
}
async function setup() {
  const catalog = (await loadJSON('catalog.json'))[appId];
  const configured = await loadJSON('card.json');
  const params = new URLSearchParams(location.hash.slice(1));
  const host = params.has('host') ? params.get('host') : configured.host;
  if (host !== configured.host || !routeFormat.test(host)) throw new Error('Open the link issued by the host window.');
  const link = catalog.website + '#' + new URLSearchParams({host});
  if (host === configured.host) {
    byId('qr').src = 'card.svg';
    byId('qr').hidden = false;
  }
  const rows = Object.entries(catalog.rows);
  const group = byId('category'), choice = byId('choice'), base = byId('revision');
  for (const name of new Set(rows.map(([,r]) => r.group))) group.add(new Option(name,name));
  group.disabled = choice.disabled = false;
  let nonce;
  function render() {
    nonce = crypto.randomUUID().replaceAll('-','');
    const row = catalog.rows[choice.value];
    const writes = ['edit','publish'].includes(row.kind);
    byId('revision-box').hidden = !writes;
    byId('preview').textContent = row.prompt || row.text || (row.kind === 'publish' ?
      'Publishes the verified static website to the Marvel Modulum production project.' : 'Returns the host’s current website revision.');
    const isJob = row.kind === 'job' || row.patch;
    byId('job-box').hidden = !isJob;
    const bytes = new TextEncoder().encode(byId('job').value);
    const jobOK = !isJob || (byId('job').value.trim() && bytes.length <= 3600);
    if (isJob) byId('preview').textContent = 'Your instructions go to the project Embassy through Dropship.';
    if (row.patch) byId('preview').textContent = 'Supply JSON with file, before and after strings. The selected text must occur once in the named presentation file.';
    if (row.kind === 'permissions') byId('preview').textContent = 'Read the permissions granted to your authenticated session.';
    const valid = !writes || /^[0-9a-f]{64}$/.test(base.value);
    const words = ['hypernym','dropship','app','run',appId,host,choice.value,row.digest,nonce];
    if (writes) words.push(base.value);
    if (isJob && jobOK) words.push(btoa(String.fromCharCode(...bytes)).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,''));
    byId('command').value = valid && jobOK ? words.join(' ') : '';
    byId('copy').disabled = !valid || !jobOK;
    byId('status').textContent = '';
  }
  function options() {
    choice.replaceChildren();
    for (const [id,row] of rows) if (row.group === group.value) choice.add(new Option(row.title,id));
    render();
  }
  group.onchange = options;
  choice.onchange = render;
  base.oninput = render;
  byId('job').oninput = render;
  options();
  byId('copy').onclick = async () => {
    try { await navigator.clipboard.writeText(byId('command').value); byId('status').textContent = 'Copied. Paste into your Dropship window.'; }
    catch { byId('command').select(); byId('status').textContent = 'Command selected. Use your device’s Copy action.'; }
  };
  byId('roam').disabled = false;
  byId('roam').onclick = async () => {
    const command = 'hypernym dropship roam ' + link;
    try { await navigator.clipboard.writeText(command); byId('status').textContent = 'Roamer command copied.'; }
    catch { byId('share-note').textContent = command; }
  };
  byId('share').disabled = false;
  byId('share').onclick = async () => {
    try { await navigator.clipboard.writeText(link); byId('status').textContent = 'App link copied.'; }
    catch { byId('share-note').textContent = link; }
  };
}
byId('choices').onsubmit = event => event.preventDefault();
setup().catch(error => { byId('status').textContent = error.message; });
