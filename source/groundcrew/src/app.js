// The page itself. Text from the printer only ever goes in as text, never as HTML.
'use strict';
(function () {
  const $ = (id) => document.getElementById(id);
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  const BASE = window.GC.base, RULES = window.GC.rules, FILES = window.GC.files;
  let box = null, result = null, boxName = '';

  // ---- The file from the printer is not trusted: its shape is checked first
  const isStr = (v) => typeof v === 'string', isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
  const strOrNull = (v) => v === null || isStr(v);
  const config = (c) => isObj(c) && Object.values(c).every((s) => isObj(s) && Object.values(s).every(isStr));
  function shape(b) {
    return isObj(b) && isStr(b.created) && isObj(b.sovol_version) && strOrNull(b.sovol_version.version) &&
      Array.isArray(b.files) && b.files.length > 0 && b.files.every((f) => isObj(f) && isStr(f.name) && strOrNull(f.text)) && b.files.some((f) => f.name === 'printer.cfg') &&
      Array.isArray(b.refused) && b.refused.every((r) => isObj(r) && isStr(r.name)) &&
      Array.isArray(b.other_files) && b.other_files.every((r) => isObj(r) && isStr(r.name)) &&
      isObj(b.klipper) && Object.values(b.klipper).every(isStr) && isObj(b.live) && strOrNull(b.live.state) && strOrNull(b.live.version) &&
      (b.live.config === null || config(b.live.config)) && (b.live.others === null || (isObj(b.live.others) && Object.values(b.live.others).every((o) => Array.isArray(o) && o.every(isStr)))) &&
      isObj(b.live.boards) && Object.values(b.live.boards).every(isObj) && isObj(b.help);
  }
  function open(text) {
    let w;
    try { w = JSON.parse(text); } catch (e) { return 'This is not a Black Box file.'; }
    if (isObj(w) && w.format === 'wingman-help') return 'This is the help file, for asking questions. Ground Crew needs the other one: blackbox-PRIVATE-….json';
    if (!isObj(w) || w.wingman !== 'wingman-blackbox' || !isStr(w.payload)) return 'This is not a Black Box file.';
    if (w.format_version !== 1) return 'This file was made by another version of Black Box. Use the page and groundcrew.py from the same download.';
    if (GroundCrewEngine.sha256(w.payload) !== w.sha256) return 'The file is damaged. Download it again from the printer.';
    let b;
    try { b = JSON.parse(w.payload); } catch (e) { return 'The file is damaged. Download it again from the printer.'; }
    if (!shape(b)) return 'The file is not complete. Run Black Box again.';
    if (b.tool_version !== BASE.tool_version) return 'This file was made by another version of Black Box. Use the page and groundcrew.py from the same download.';
    box = b;
    return null;
  }

  // ---- Mainsail packs a ticked file into a zip. Only that one file is taken out of it
  const LARGE = 32 << 20, NO_ZIP = 'This zip cannot be read here. Unpack it first, then drop blackbox-PRIVATE-….json.';
  async function unzip(buffer) {
    const v = new DataView(buffer), bytes = new Uint8Array(buffer), found = [];
    let end = v.byteLength - 22;
    while (end >= 0 && v.getUint32(end, true) !== 0x06054b50) end--;
    if (end < 0) throw new Error('no zip');
    let at = v.getUint32(end + 16, true);
    for (let n = v.getUint16(end + 10, true); n > 0; n--) {
      if (v.getUint32(at, true) !== 0x02014b50) throw new Error('no entry');
      const long = v.getUint16(at + 28, true), name = new TextDecoder().decode(bytes.subarray(at + 46, at + 46 + long)).split('/').pop();
      if (/^blackbox-PRIVATE-[\w-]+\.json$/.test(name)) found.push({ name, how: v.getUint16(at + 10, true), packed: v.getUint32(at + 20, true), size: v.getUint32(at + 24, true), from: v.getUint32(at + 42, true) });
      at += 46 + long + v.getUint16(at + 30, true) + v.getUint16(at + 32, true);
    }
    if (found.length !== 1) return { count: found.length };
    const f = found[0];
    if (f.size > LARGE || v.getUint32(f.from, true) !== 0x04034b50) throw new Error('entry');
    const start = f.from + 30 + v.getUint16(f.from + 26, true) + v.getUint16(f.from + 28, true), data = bytes.subarray(start, start + f.packed);
    if (f.how === 0) return { name: f.name, text: new TextDecoder().decode(data) };
    if (f.how !== 8) throw new Error('method');
    const reader = new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader(), parts = [];
    for (let got = 0; ;) {
      const { done, value } = await reader.read();
      if (done) break;
      got += value.length;
      if (got > f.size) throw new Error('size');
      parts.push(value);
    }
    return { name: f.name, text: await new Blob(parts).text() };
  }

  // ---- The help file goes out in public: every field and every word in it must be one that we know
  const HELP = window.GC.help, NUMBER = /^[-+]?\d{1,5}(\.\d{1,6})?(\s*,\s*[-+]?\d{1,5}(\.\d{1,6})?){0,11}$/, WORDS = ['true', 'false', 'yes', 'no', 'on', 'off', 'changed', 'different'];
  const count = (v) => Number.isInteger(v) && v >= 0, only = (o, names) => isObj(o) && Object.keys(o).every((k) => names.includes(k)), one = (v, list) => list.includes(v);
  function helpIsClean(h) {
    return only(h, HELP.fields) && HELP.fields.every((k) => k in h) && h.format === 'wingman-help' && h.format_version === 1 && h.tool_version === BASE.tool_version &&
      isStr(h.created) && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(h.created) && one(h.sovol_version, ['unknown', 'other', BASE.sovol_version]) &&
      one(h['klipper state'], ['ready', 'startup', 'error', 'shutdown', null]) && one(h['Klipper version'], HELP.klipper) &&
      Array.isArray(h[HELP.differ]) && h[HELP.differ].every((n) => isStr(n) && Object.keys(BASE.klipper).includes(n)) && count(h['Klipper files that Sovol does not have']) &&
      only(h.boards, Object.keys(BASE.boards)) && Object.values(h.boards).every((v) => one(v, HELP.boards)) &&
      only(h['settings files'], Object.keys(HELP.config)) && Object.entries(h['settings files']).every(([file, f]) =>
        only(f, ['there', 'used', 'same as Sovol', 'readable', 'settings']) && ['there', 'used', 'same as Sovol', 'readable'].every((k) => !(k in f) || typeof f[k] === 'boolean') &&
        (!('settings' in f) || (only(f.settings, Object.keys(HELP.config[file])) && Object.entries(f.settings).every(([s, o]) => only(o, HELP.config[file][s]) && Object.values(o).every((v) => isStr(v) && (WORDS.includes(v) || NUMBER.test(v))))))) &&
      only(h['not from Sovol'], ['sections', 'options', 'macros']) && Object.values(h['not from Sovol']).every(count) && count(h['Sovol sections missing']) && count(h['files not opened']) &&
      (h.log === null || (only(h.log, HELP.log) && Object.values(h.log).every((e) => only(e, ['count', 'last']) && count(e.count) && (!('last' in e) || (isStr(e.last) && /^[-+]?\d{1,4}(\.\d{1,3})?$/.test(e.last))))));
  }

  // ---- What is in the file, in five lines
  const BOARD_NAMES = { mcu: 'main', 'mcu extra_mcu': 'print head', 'mcu buffer_mcu': 'filament buffer', 'mcu hot_mcu': 'chamber heater' };
  function contents() {
    const l = box.live, known = Object.keys(BASE.klipper), same = known.filter((n) => box.klipper[n] === BASE.klipper[n]).length;
    const bad = box.refused.filter((r) => BASE.known.includes(r.name)).map((r) => r.name).concat(box.files.filter((f) => f.text === null).map((f) => f.name));
    const boards = Object.keys(l.boards).filter((n) => l.boards[n].version && l.boards[n].chip);
    const rows = [['Sovol software', box.sovol_version.version, box.sovol_version.version !== null],
      ['Settings files', bad.length ? 'not readable: ' + bad.join(', ') : box.files.length + ' read', !bad.length],
      ['Settings that Klipper really uses', l.config === null ? 'no answer' : 'read', l.state === 'ready' && l.config !== null && l.others !== null],
      ['Klipper\'s own program files', same + ' of ' + known.length + ' are Sovol\'s', Object.keys(box.klipper).length > 0],
      ['Board firmware', boards.map((n) => BOARD_NAMES[n] || n).join(', ') || 'no answer', boards.length > 0 && boards.length === Object.keys(l.boards).length]];
    const all = rows.every((r) => r[2]), table = $('data-table');
    $('data-title').textContent = all ? 'Complete data set' : 'Something is missing in this file';
    table.textContent = '';
    for (const [what, value, ok] of rows) { const tr = el('tr'); tr.append(el('td', '', what), el('td', '', (value === null ? 'not readable' : value) + (ok ? ' ✓' : ' ✗'))); table.append(tr); }
  }

  // Everything that belongs to one printer goes away the moment another file is chosen. What an older reading still finds out is not used
  let turn = 0;
  function clear() {
    box = result = null; boxName = '';
    for (const id of ['data', 'help', 'result', 'downloads', 'checklist']) $(id).hidden = true;
    for (const id of ['data-table', 'details', 'list', 'list-setup', 'verdict-title', 'verdict-text']) $(id).textContent = '';
    $('questions').className = 'step off';
    // The answers were about the last printer. Nobody but the owner can give them for this one
    for (const i of document.querySelectorAll('input[type=radio]')) i.checked = false;
  }
  function say(problem, words) { $('file-state').className = problem ? 'state bad' : 'state good'; $('file-state').textContent = problem || words; }
  function load(file) {
    if (!file) return;
    const mine = ++turn, reader = new FileReader();
    clear();
    $('file-state').className = 'state'; $('file-state').textContent = 'Reading ' + file.name + ' …';
    reader.onerror = reader.onabort = () => { if (mine === turn) say('This file could not be read. Drop it here once more.'); };
    reader.onload = async () => {
      if (mine !== turn) return;
      let problem = null, text = '', name = file.name;
      const buffer = reader.result, zip = buffer.byteLength > 22 && new DataView(buffer).getUint32(0, true) === 0x04034b50;
      if (buffer.byteLength > LARGE) problem = 'This is not a Black Box file.';
      else if (!zip) text = new TextDecoder().decode(buffer);
      else {
        try {
          const got = await unzip(buffer);
          if (got.count === 0) problem = 'There is no blackbox-PRIVATE-….json in this zip.';
          else if (got.count) problem = 'There are ' + got.count + ' Black Box files in this zip. Tick only the newest one and download it again.';
          else ({ name, text } = got);
        } catch (e) { problem = NO_ZIP; }
        if (mine !== turn) return;              // another file was chosen while this one was unpacked
      }
      problem = problem || open(text);
      if (problem) { say(problem); return; }
      try {
        boxName = name || file.name;
        contents(); $('data').hidden = false; $('help').hidden = !helpIsClean(box.help);
        say(null, 'Read: ' + boxName + ' · Sovol ' + (box.sovol_version.version || '?') + ' · ' + box.created.slice(0, 10));
        show();
      } catch (e) { clear(); say('Something in this file is not as expected. Run Black Box again.'); }
    };
    reader.readAsArrayBuffer(file);
  }

  const answer = (name) => { const c = document.querySelector('input[name="' + name + '"]:checked'); return c ? c.value : null; };
  const FIRST = ['not_ready', 'save_pending', 'earlier', 'no_answer'];      // a restart or an edit before these are settled can lose a calibration or disturb an installation
  function show() {
    const buffer = answer('buffer'), heater = answer('heater'), parts = answer('parts');
    $('questions').className = box ? 'step' : 'step off';
    const ready = box && buffer && heater && parts;
    result = null;
    for (const id of ['result', 'downloads', 'checklist']) $(id).hidden = true;
    if (!ready) return;
    // The engine knows a complete heater or none. Not complete: everything else that stands in the way is still found, and nothing can be saved
    result = GroundCrewEngine.decide(box, { buffer, heater: heater === 'yes', original: parts === 'no' }, RULES, BASE);
    if (heater === 'partly') { result.stops = result.stops.filter((s) => s[0] !== 'heater_in_use').concat([['heater_parts', '']]); result.printer_cfg = null; }
    // "Not running" only if Klipper itself said so. An answer that did not come through must not send anybody past an unsaved calibration
    const state = box.live.state, silent = state === 'ready' || !state;
    if (silent) result.stops = result.stops.map((s) => s[0] === 'not_ready' ? ['no_answer', state || 'not given'] : s);
    // One card is one reason, however many files it names. What has to come first is on top, and only that card says what to do
    for (const code of FIRST.slice().reverse()) result.stops = result.stops.filter((s) => s[0] === code).concat(result.stops.filter((s) => s[0] !== code));
    const good = result.stops.length === 0, reasons = new Set(result.stops.map((s) => s[0])), first = !good && FIRST.includes(result.stops[0][0]);
    $('verdict').className = good ? 'verdict good' : 'verdict bad';
    $('verdict-title').textContent = good ? 'Configuration compatible. Hardware confirmed by you.' : reasons.size === 1 ? 'Not yet. One thing is in the way.' : 'Not yet. ' + reasons.size + ' things are in the way.';
    $('verdict-text').textContent = good ? 'This is what Ground Crew will change. It cannot see how the printer is built, so the checks on the list below stay yours.'
      : 'Nothing was changed. ' + (reasons.has('earlier') ? 'Files with Wingman\'s names are here, and Ground Crew is only for printers without it. ' + (reasons.size === 1 ? 'Look at them before you change anything.' : 'Start with the first point and leave the rest as it is.')
        : first && reasons.size > 1 ? 'Start with the first point and leave the rest as it is. Then run Black Box again, and drop the new file above.'
        : reasons.size === 1 && heater === 'partly' ? 'Fit the missing parts, or install without the chamber heater for now.'
        : 'Fix ' + (reasons.size === 1 ? 'this' : 'these') + ' on the printer, run Black Box again, and drop the new file above.');
    const list = $('details');
    list.textContent = '';
    if (good) changes(list); else problems(list);
    if (good) checklist(buffer, heater === 'yes'); else $('list').textContent = '';
    $('downloads').hidden = $('checklist').hidden = !good;
    $('result').hidden = false;
  }

  function problems(list) {
    const seen = new Map();
    for (const [code, detail] of result.stops) { if (!seen.has(code)) seen.set(code, []); seen.get(code).push(detail); }
    const top = result.stops[0][0], wait = (code) => code !== top && (FIRST.includes(top) || code === 'heater_parts');
    for (const [code, details] of seen) {
      const [title, what, todo] = STOP_TEXT[code] || [code, '%s', 'Please send us the help file.'], card = el('div', 'card stop');
      card.append(el('h3', '', title));
      for (const d of details.slice(0, 12)) card.append(el('p', 'what', what.replace('%s', () => d || 'nothing')));
      if (details.length > 12) card.append(el('p', 'what', 'and ' + (details.length - 12) + ' more'));
      card.append(wait(code) ? el('p', 'what', 'This comes later. Start with the first point above.') : el('p', 'todo', todo));
      list.append(card);
    }
  }

  function changes(list) {
    const groups = new Map();
    const kind = (n) => n[0] === 'added' || (n[0] === 'wingman' && !n[2]) ? 'own' : n[0] === 'wingman' ? 'tuning' : n[0];
    for (const n of result.notes) { const t = NOTE_TEXT[kind(n)][0]; if (!groups.has(t)) groups.set(t, []); groups.get(t).push(n); }
    for (const t of ['Yours, kept', 'Back to Sovol\'s value', 'Your changed macros, not used any more', 'Yours, switched off', 'What Wingman itself needs', 'General printer tuning']) {
      const notes = groups.get(t);
      if (!notes) continue;
      const d = el('details', 'card'), sum = el('summary', '', t + ' (' + notes.length + ')');
      d.open = t !== 'General printer tuning';
      d.append(sum, el('p', 'what', NOTE_TEXT[kind(notes[0])][1]));
      const table = el('table'), head = el('tr');
      for (const h of ['Section', 'Setting'].concat(t === 'Yours, kept' ? ['Standard', 'Yours'] : ['Was', 'Now'])) head.append(el('th', '', h));
      table.append(head);
      for (const [code, sec, opt, was, now] of notes) {
        const tr = el('tr');
        tr.append(el('td', 'mono', '[' + sec + ']'), el('td', 'mono', opt), el('td', 'mono', short(was)), el('td', 'mono', code === 'section_off' || code === 'option_off' || code === 'macro_back' ? 'off' : code === 'wingman' && !opt ? 'used by the chamber fans' : now === 'saved' ? 'your saved value' : short(now) || (code === 'wingman' ? 'removed' : code === 'added' ? 'added' : 'Sovol\'s')));
        table.append(tr);
      }
      d.append(table); list.append(d);
    }
  }
  const short = (v) => { const t = v.split(/\s+/).filter((x) => x).join(' '); return t.length > 60 ? t.slice(0, 57) + '…' : t; };

  // ---- The install file: the printer builds printer.cfg again itself and compares
  function save(name, text, type) {
    const a = el('a'); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name;
    document.body.append(a); a.click(); a.remove();
  }
  function installFile() {
    const buffer = answer('buffer'), heater = answer('heater') === 'yes', files = {};
    for (const n of Object.keys(FILES)) {
      if (/^sv08max_chamber|^SV08Max_Chamber/.test(n) && !heater) continue;
      if (n === (buffer === 'connected' ? 'SV08Max_Macros.cfg' : 'SV08Max_Macros_Stock.cfg')) continue;
      files[n] = FILES[n];
    }
    const payload = JSON.stringify({ format: 'wingman-install', format_version: 1, tool_version: BASE.tool_version, wingman: BASE.wingman, blackbox: box.created,
      setup: { buffer, heater, original: true }, printer_cfg: result.printer_cfg, files });
    return JSON.stringify({ about: 'PRIVATE: made for one printer. For GROUND_CREW_INSTALL only.', wingman: 'wingman-install', format_version: 1, sha256: GroundCrewEngine.sha256(payload), payload });
  }

  function command(text) { const box_ = el('span', 'copy'), code = el('code', '', text), button = el('button', '', 'Copy'); copies(button, code); box_.append(code, button); return box_; }
  function link(to) { const a = el('a', '', to); a.href = to; a.target = '_blank'; a.rel = 'noopener noreferrer'; return a; }      // only from our own checklist
  function checklist(buffer, heater) {
    const root = $('list'); root.textContent = '';
    $('list-setup').textContent = 'SV08 Max, filament buffer ' + buffer + ', ' + (heater ? 'with chamber heater' : 'no chamber heater');
    const limit = GroundCrewEngine.effective(result.printer_cfg, () => '').all.extruder;
    for (const [title, items] of CHECKLIST(buffer, heater, parseFloat(limit.max_temp), parseFloat(limit.min_extrude_temp))) {
      root.append(el('h3', '', title));
      const ul = el('ul', 'boxes');
      for (const item of items) { const li = el('li'), [t, ...commands] = item.split('\n> '); for (const part of t.split(/(\*\*[^*]+\*\*|`[^`]+`|https:\/\/\S+)/)) li.append(part.startsWith('**') ? el('b', '', part.slice(2, -2)) : part.startsWith('`') ? el('code', '', part.slice(1, -1)) : part.startsWith('https://') ? link(part) : document.createTextNode(part)); for (const c of commands) li.append(command(c)); ul.append(li); }
      root.append(ul);
    }
  }

  const drop = $('drop');
  for (const e of ['dragover', 'dragenter']) document.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add('over'); });
  for (const e of ['dragleave', 'drop']) document.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.remove('over'); });
  document.addEventListener('drop', (ev) => load(ev.dataTransfer.files[0]));
  $('file').addEventListener('change', (ev) => { load(ev.target.files[0]); ev.target.value = ''; });
  for (const i of document.querySelectorAll('input[type=radio]')) i.addEventListener('change', show);
  const usable = () => Boolean(box && result && result.printer_cfg && !result.stops.length);
  $('get-install').addEventListener('click', () => { if (usable()) save('groundcrew-install.json', installFile(), 'application/json'); });
  $('get-blackbox').addEventListener('click', () => save('BlackBox.txt', window.GC.blackbox, 'text/plain'));
  $('get-help').addEventListener('click', () => box && save(boxName.replace('PRIVATE', 'help').replace(/[^\w.-]/g, '_'), JSON.stringify(box.help, null, 1), 'application/json'));
  // ---- Copy one line. If the browser does not allow it, the line is marked for Ctrl + C
  function mark(node) { const r = document.createRange(), s = getSelection(); r.selectNodeContents(node); s.removeAllRanges(); s.addRange(r); }
  function copies(button, node) { button.addEventListener('click', async () => {
    let done = false;
    try { await navigator.clipboard.writeText(node.textContent); done = true; } catch (e) { mark(node); try { done = document.execCommand('copy'); } catch (e2) { done = false; } }
    button.textContent = done ? 'Copied' : 'Marked';
    setTimeout(() => { button.textContent = 'Copy'; }, 2000);
  }); }
  for (const button of document.querySelectorAll('[data-copy]')) copies(button, $(button.dataset.copy));
  $('get-cfg').addEventListener('click', () => { if (usable()) save('printer-new.txt', result.printer_cfg, 'text/plain'); });       // Chrome on Windows holds every .cfg back
  $('print-list').addEventListener('click', () => { if (usable()) window.print(); });
  for (const e of document.querySelectorAll('[data-fill]')) e.textContent = BASE[e.dataset.fill];
  show();
  window.GC.app = { open, helpIsClean, installFile, get box() { return box; }, get result() { return result; } };
}());
