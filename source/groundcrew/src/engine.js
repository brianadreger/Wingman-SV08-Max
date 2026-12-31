// Ground Crew's rules in the page. The printer builds the same file again with
// its own code (builder.py) and compares every byte. No browser parts in here.
'use strict';
const GroundCrewEngine = (function () {
  const SAVED = '\n#*# <---------------------- SAVE_CONFIG ---------------------->\n' +
    '#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n#*#\n';
  // White space as Python sees it: JavaScript's own \s is another set
  const W = '\\t-\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000';
  const re = (text, flags) => new RegExp(text.replace(/~S/g, '[^' + W + ']').replace(/~/g, '[' + W + ']'), flags);
  const SECTION = /^\[([^\]]+)\]/, OPTION = re('^([A-Za-z0-9_]+)~*[:=]');
  const NUMBER = /^[-+]?(\d+\.?\d*|\.\d+)$/, EARLIER = /^(sv08max_|sv08_|chamber_supervisor)/i;
  const BLOCK = '# ' + '-'.repeat(70);
  const has = (o, k) => o != null && Object.prototype.hasOwnProperty.call(o, k);
  const get = (o, k) => (has(o, k) ? o[k] : undefined);
  // In the order of the code points, as Python sorts
  const order = (a, b) => {
    const x = Array.from(a), y = Array.from(b), n = Math.min(x.length, y.length);
    for (let i = 0; i < n; i++) if (x[i] !== y[i]) return x[i].codePointAt(0) - y[i].codePointAt(0);
    return x.length - y.length;
  };
  const sorted = (list) => Array.from(new Set(list)).sort(order);
  const dict = () => Object.create(null);
  const LEFT = re('^~+'), RIGHT = re('~+$'), SPACE = re('~'), COMMENT = re('^~*[#;]'), FIRST = re('~S'), PAIR = re('^([^\\n]*?)~*[=:]~*([^\\n]*)$');
  const COLON = re('~*:~*', 'g'), SPLIT = re('[~,]+'.replace('~', W)), SPLIT3 = re('[~,:]+'.replace('~', W)), WORDS = re('~+'), INCLUDE = re('^\\[include~+([^\\]]+)\\]');
  const strip = (s) => s.replace(LEFT, '').replace(RIGHT, '');
  const rstrip = (s) => s.replace(RIGHT, '');

  class Unreadable extends Error {}

  // ---- SHA-256 of a text (UTF-8). The page has no crypto when it is opened as a file
  function sha256(text) {
    const bytes = new TextEncoder().encode(text), n = bytes.length;
    const total = ((n + 9 + 63) >> 6) << 6, b = new Uint8Array(total), v = new DataView(b.buffer);
    b.set(bytes); b[n] = 0x80; v.setUint32(total - 4, (n << 3) >>> 0); v.setUint32(total - 8, Math.floor(n / 0x20000000));
    const K = [], H = [], prime = (q) => { for (let d = 2; d * d <= q; d++) if (q % d === 0) return false; return true; };
    const frac = (x) => ((x - Math.floor(x)) * 0x100000000) >>> 0;
    for (let q = 2; K.length < 64; q++) if (prime(q)) { if (H.length < 8) H.push(frac(Math.sqrt(q))); K.push(frac(Math.cbrt(q))); }
    const w = new Uint32Array(64), r = (x, k) => (x >>> k) | (x << (32 - k));
    for (let p = 0; p < total; p += 64) {
      for (let i = 0; i < 16; i++) w[i] = v.getUint32(p + 4 * i);
      for (let i = 16; i < 64; i++) {
        const a = w[i - 15], c = w[i - 2];
        w[i] = (w[i - 16] + (r(a, 7) ^ r(a, 18) ^ (a >>> 3)) + w[i - 7] + (r(c, 17) ^ r(c, 19) ^ (c >>> 10))) | 0;
      }
      let [a, c, d, e, f, g, h, k] = H;
      for (let i = 0; i < 64; i++) {
        const t1 = (k + (r(f, 6) ^ r(f, 11) ^ r(f, 25)) + ((f & g) ^ (~f & h)) + K[i] + w[i]) | 0;
        const t2 = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & c) ^ (a & d) ^ (c & d))) | 0;
        k = h; h = g; g = f; f = (e + t1) | 0; e = d; d = c; c = a; a = (t1 + t2) | 0;
      }
      [a, c, d, e, f, g, h, k].forEach((x, i) => { H[i] = (H[i] + x) >>> 0; });
    }
    return H.map((x) => x.toString(16).padStart(8, '0')).join('');
  }

  // ---- One piece of a settings file, as Python's RawConfigParser reads it
  function readPiece(lines, out, name) {
    let section = null, option = null, indent = 0;
    const lists = [];
    for (let line of lines) {
      // ';' starts a comment at the beginning or after white space
      let cut = -1;
      for (let i = 0; i < line.length; i++) {
        if (line[i] === ';' && (i === 0 || SPACE.test(line[i - 1]))) { cut = i; break; }
      }
      const full = COMMENT.test(line);
      const value = strip(full ? '' : cut >= 0 ? line.slice(0, cut) : line);
      if (!value) {
        // An empty line belongs to the value, a comment line does not
        if (!full && cut < 0 && section !== null && option) section[option].push('');
        continue;
      }
      const at = line.search(FIRST);
      if (section !== null && option && at > indent) { section[option].push(value); continue; }
      indent = at;
      const m = /^\[([^\]]+)\]/.exec(value);
      if (m) {
        if (m[1] === 'DEFAULT') throw new Unreadable(name);
        if (!has(out, m[1])) out[m[1]] = dict();
        section = {}; lists.push([m[1], section]); option = null;
        continue;
      }
      if (section === null) throw new Unreadable(name);
      const o = PAIR.exec(value);
      if (!o || !strip(o[1])) throw new Unreadable(name);
      option = strip(o[1]).toLowerCase();
      section[option] = [strip(o[2])];
    }
    for (const [s, values] of lists) for (const o of Object.keys(values)) out[s][o] = rstrip(values[o].join('\n'));
  }

  function readText(text, out, find, name, visited, used, unread) {
    if (visited.includes(name)) throw new Unreadable(name);
    let piece = [];
    const flush = () => { if (piece.length) readPiece(piece, out, name); piece = []; };
    for (const whole of text.split('\n')) {
      const line = whole.split('#')[0], m = SECTION.exec(line);
      if (m && m[1].startsWith('include ')) {
        flush();
        const inc = strip(m[1].slice(8)), sub = find(inc);
        if (sub === null) unread.push(inc);
        else { used.push(inc); readText(sub, out, find, inc, visited.concat([name]), used, unread); }
      } else piece.push(line);
    }
    flush();
  }

  function ownSections(text) {
    const out = dict();
    readText(text, out, () => '', 'file', [], [], []);
    return out;
  }

  function splitSaved(text) {
    const pos = text.indexOf(SAVED);
    if (pos < 0) return [text, '', ''];
    const regular = text.slice(0, pos), out = [''];
    for (const line of strip(text.slice(pos + SAVED.length)).split('\n')) {
      if (line && (!line.startsWith('#*#') || (line.length >= 4 && !line.startsWith('#*# ')))) throw new Unreadable('SAVE_CONFIG');
      out.push(line.slice(4));
    }
    if (regular.includes('\n#*# ')) throw new Unreadable('SAVE_CONFIG');
    return [regular, text.slice(pos + 1), out.concat(['']).join('\n')];
  }

  function effective(text, find) {
    const [regular, block, savedText] = splitSaved(text), used = [], unread = [], reg = dict();
    readText(regular, reg, find, 'printer.cfg', [], used, unread);
    const saved = ownSections(savedText), all = dict();
    for (const s of Object.keys(reg)) all[s] = Object.assign(dict(), reg[s]);
    for (const s of Object.keys(saved)) {
      if (!has(all, s)) all[s] = dict();
      for (const o of Object.keys(saved[s])) if (!has(get(reg, s), o)) all[s][o] = saved[s][o];
    }
    return { all, regular: reg, saved, block, used, unread };
  }

  const tokens = (v) => v.replace(COLON, ':').split(SPLIT).filter((t) => t);
  function same(a, b) {
    if (a == null || b == null) return a == null && b == null;
    const x = tokens(a), y = tokens(b);
    return x.length === y.length && x.every((t, i) => {
      const u = y[i];
      if (t === u) return true;
      if (NUMBER.test(t) && NUMBER.test(u)) return !(Math.abs(parseFloat(t) - parseFloat(u)) > 1e-9);
      return t.toLowerCase() === u.toLowerCase() && ['true', 'false'].includes(t.toLowerCase());
    });
  }
  const number = (v) => { const t = strip(v || ''); return NUMBER.test(t) ? parseFloat(t) : null; };
  function inRange(value, rule) {
    if (rule[0] === 'number') { const n = number(value); return n !== null && rule[1] <= n && n <= rule[2]; }
    if (rule[0] === 'word') return rule[1].split(' ').includes(strip(value));
    const t = value.split(SPLIT3).filter((x) => x);
    return t.length >= 20 && t.every((x) => NUMBER.test(x));
  }
  function stricter(mine, theirs, direction) {
    const a = number(mine), b = number(theirs);
    return a !== null && b !== null && (direction === 'lower' ? a < b : a > b);
  }
  // An owner's limit that is stricter than ours and that Wingman can work with. It stays
  function keptLimit(mine, r, ours) {
    return mine !== undefined && r.keep !== undefined && stricter(mine, ours, r.strict) && (r.keep === 'any' || number(mine) >= number(r.keep));
  }
  function includes(text) {
    const out = [];
    for (const line of text.split('\n')) {
      const m = INCLUDE.exec(strip(line.split('#')[0]));
      if (m) out.push(strip(m[1]));
    }
    return out;
  }
  const sectionText = (d) => sorted(Object.keys(d)).filter((o) => o !== 'canbus_uuid').map((o) => o + ' ' + tokens(d[o]).join(' ')).join('\n');
  function fingerprint(text) {
    const d = ownSections(text);
    return sha256(includes(text).map((n) => 'include ' + n).concat(sorted(Object.keys(d)).map((s) => '[' + s + ']\n' + sectionText(d[s]))).join('\n'));
  }

  const oneLine = (v) => v.split(WORDS).filter((t) => t).join(' ');
  const commented = (v) => v.split('\n').map((l, i) => '#' + (i ? '    ' : '') + rstrip(l)).join('\n');

  // ---- The lines of Sovol's printer.cfg while they are being changed
  class Text {
    constructor(text) { this.lines = text.split('\n'); }
    section(name) {
      let first = -1, i = 0;
      for (; i < this.lines.length; i++) {
        const m = SECTION.exec(this.lines[i]);
        if (first < 0) { if (m && m[1] === name) first = i; } else if (m || this.lines[i].startsWith('#[')) break;
      }
      let last = i - 1;
      while (last > first && !strip(this.lines[last])) last--;
      return [first, last];
    }
    option(sec, opt) {
      const [first, last] = this.section(sec);
      for (let i = first + 1; i <= last; i++) {
        const m = OPTION.exec(this.lines[i]);
        if (m && m[1].toLowerCase() === opt) {
          let j = i;
          while (j < last && /^[ \t]/.test(this.lines[j + 1]) && strip(this.lines[j + 1])) j++;
          return [i, j, m[1]];
        }
      }
      throw new Error(sec + ' ' + opt);
    }
    set(sec, opt, value, note) {
      const [i, j, name] = this.option(sec, opt);
      this.lines.splice(i, j - i + 1, name + ': ' + oneLine(value) + '  # ' + note);
    }
    off(sec, opt, note) {
      const [i, j] = this.option(sec, opt);
      this.lines[i] = rstrip(this.lines[i]) + '  # ' + note;
      for (let k = i; k <= j; k++) this.lines[k] = '#' + this.lines[k];
    }
    add(sec, opt, value, note) {
      const last = this.section(sec)[1];
      this.lines.splice(last + 1, 0, opt + ': ' + oneLine(value) + '  # ' + note);
    }
    sectionOff(sec, note) {
      const [first, last] = this.section(sec);
      this.lines[first] = rstrip(this.lines[first]) + '  # ' + note;
      for (let k = first; k <= last; k++) if (strip(this.lines[k])) this.lines[k] = '#' + this.lines[k];
    }
    replace(line, lines) {
      const i = this.lines.indexOf(line);
      if (i < 0) throw new Error(line);
      this.lines.splice(i, 1, ...lines);
    }
  }

  // Klipper's values are there for known options, for all others the names
  function compare(files, live) {
    const out = [];
    for (const s of sorted(Object.keys(files).concat(Object.keys(live.config), Object.keys(live.others)))) {
      const a = get(live.config, s), b = get(files, s), names = get(live.others, s);
      if (b === undefined || (a === undefined && names === undefined)) { out.push(s); continue; }
      for (const o of sorted(Object.keys(a || {}).concat(names || [], Object.keys(b)))) {
        if (!has(b, o) || (has(a, o) && !same(a[o], b[o])) || (!has(a, o) && !(names || []).includes(o))) out.push(s + ' ' + o);
      }
    }
    return out;
  }

  function decide(box, ans, rules, base) {
    const stops = [], notes = [], result = { stops, notes, printer_cfg: null, heater_id: null };
    const stop = (code, detail = '') => { if (!stops.some((s) => s[0] === code && s[1] === detail)) stops.push([code, detail]); };
    const note = (code, sec, opt = '', mine = '', now = '') => notes.push([code, sec, opt, mine || '', now || '']);
    const live = box.live, files = dict(), heater = ans.heater, connected = ans.buffer === 'connected';
    for (const f of box.files) files[f.name] = f.text;
    // ---- the printer's software
    if (box.sovol_version.version !== base.sovol_version) stop('sovol_version', box.sovol_version.version || '');
    if (live.version !== base.klipper_version) stop('klipper_version', live.version || '');
    for (const n of sorted(Object.keys(base.klipper))) if (get(box.klipper, n) !== base.klipper[n]) stop('klipper_file', n);
    const names = box.other_files.map((f) => f.name).concat(Object.keys(box.klipper).map((n) => n.split('/').pop()));
    for (const n of sorted(names)) if (EARLIER.test(n)) stop('earlier', n);
    if (!ans.original) stop('not_confirmed');
    if (live.state !== 'ready' || live.config == null || live.others == null) stop('not_ready', live.state || '');
    if (live.save_pending !== false) stop('save_pending');
    for (const r of box.refused) if (base.known.includes(r.name)) stop('file', r.name);
    for (const n of sorted(Object.keys(files))) if (files[n] == null) stop('file', n);
    if (stops.length) return result;
    // ---- the settings in use, from Klipper and from the files
    const lf = (t) => t.replace(/\r\n/g, '\n'), fromFiles = dict();
    let eff, mineText;
    try {
      eff = effective(lf(files['printer.cfg']), (n) => (has(files, n) ? lf(files[n]) : null));
      mineText = ownSections(splitSaved(lf(files['printer.cfg']))[0]);
      for (const n of sorted(Object.keys(files))) if (n !== 'printer.cfg') fromFiles[n] = ownSections(lf(files[n]));
    } catch (e) {
      if (!(e instanceof Unreadable)) throw e;
      stop('unreadable', e.message);
      return result;
    }
    const cur = eff.all, saved = eff.saved;
    for (const n of sorted(eff.unread)) stop('include', n);
    if (stops.length) return result;
    for (const where of compare(cur, live)) stop('files_differ', where);
    // ---- the boards
    for (const s of sorted(Object.keys(cur).filter((k) => k === 'mcu' || k.startsWith('mcu ')).concat(['mcu', 'mcu extra_mcu']))) {
      const b = get(live.boards, s), want = get(base.boards, s);
      if (want == null) stop('board_unknown', s);
      else if (!b || b.version !== want[0] || b.chip !== want[1]) stop('board', s);
    }
    // ---- the set-up that was chosen
    const used = eff.used;
    if (connected && !used.includes('buffer_stepper.cfg')) stop('buffer_not_in_use');
    if (!heater && used.includes('chamber_hot.cfg')) stop('heater_in_use');
    if (heater) {
      const hot = get(get(cur, 'mcu hot_mcu') || get(get(fromFiles, 'chamber_hot.cfg'), 'mcu hot_mcu') || {}, 'canbus_uuid');
      if (!/^[0-9a-f]{12}$/.test(hot || '')) stop('heater_id');
      result.heater_id = hot === undefined ? null : hot;
    }
    let keep = ['mainsail.cfg', 'timelapse.cfg', 'moonraker_obico_macros.cfg'].filter((n) => used.includes(n));
    if (!used.includes('mainsail.cfg')) stop('stock_file', 'mainsail.cfg');
    if (connected) keep = keep.concat(['buffer_stepper.cfg', 'plr.cfg']);
    if (used.includes('GroundCrew.cfg')) keep.push('GroundCrew.cfg');
    for (const n of keep) if (!has(files, n) || fingerprint(lf(files[n])) !== base.fingerprints[n]) stop('stock_file', n);
    // ---- every setting of Sovol's printer.cfg against its rule
    const text = new Text(base.template), off = 'Ground Crew: ', plan = [], extra = [], ids = dict();
    for (const s of sorted(Object.keys(rules.rows))) {
      const rows = rules.rows[s];
      let have = get(cur, s);
      if (have === undefined) {
        if (Object.values(rows).some((r) => ['hardware', 'id', 'nozzle'].includes(r.kind))) stop('hardware', s); else note('back', s);
        have = dict();
      }
      for (const o of sorted(Object.keys(rows))) {
        const r = rows[o], mine = get(have, o), stock = r.stock, inSaved = has(get(saved, s), o);
        if (inSaved && r.kind !== 'measured') { stop('saved', s + ' ' + o); continue; }
        if (r.kind === 'wingman') {
          const now = r.value;
          if (!same(mine, stock) && keptLimit(mine, r, now)) { plan.push(['set', s, o, mine, "yours, stricter than Wingman's " + now]); note('kept', s, o, now, mine); continue; }
          if (r.strict && mine !== undefined && !same(mine, stock) && (number(mine) === null || stricter(mine, now === null ? stock : now, r.strict))) stop('stricter', s + ' ' + o);
          if (stock === null) { if (now !== null) plan.push(['add', s, o, now, 'Wingman']); }
          else if (now === null) plan.push(['off', s, o, null, 'Wingman: not used']);
          else if (!same(stock, now)) plan.push(['set', s, o, now, "Wingman, Sovol's is " + oneLine(stock)]);
          if (!same(mine, now)) note('wingman', s, o, mine, now);
        } else if (r.kind === 'id') {
          if (!/^[0-9a-f]{12}$/.test(mine || '')) stop('id', s);
          ids[s] = mine;
        } else if (r.kind === 'nozzle') {
          if (!same(mine, '0.4')) stop('nozzle', mine || '');
        } else if (r.kind === 'measured') {
          if (mine === undefined) { if (stock !== null) note('back', s, o, mine, stock); continue; }
          if (inSaved && !same(mine, saved[s][o])) stop('two_values', s + ' ' + o);
          else if (!inRange(mine, r.range)) stop('range', s + ' ' + o);
          else if (inSaved) { if (stock !== null) plan.push(['off', s, o, null, off + 'the saved value at the end of this file is used']); }
          else if (stock === null) plan.push(['add', s, o, mine, 'yours']);
          else if (!same(mine, stock)) plan.push(['set', s, o, mine, "yours, Sovol's is " + oneLine(stock)]);
          if (!same(mine, stock)) note('kept', s, o, stock, inSaved ? 'saved' : mine);
        } else if (!same(mine, stock)) {
          if (r.kind === 'hardware') stop('hardware', s + ' ' + o);
          else if (r.kind === 'safety' && keptLimit(mine, r, stock)) { plan.push(['set', s, o, mine, "yours, stricter than Sovol's " + oneLine(stock)]); note('kept', s, o, stock, mine); }
          else if (r.kind === 'safety' && mine !== undefined && (number(mine) === null || stricter(mine, stock, r.strict))) stop('stricter', s + ' ' + o);
          else if (mine === undefined && r.missing !== undefined) stop('limit_missing', o + ': ' + oneLine(stock) + ' in [' + s + '] (without it Klipper uses ' + r.missing + ')');
          else note('back', s, o, mine, stock);
        }
      }
      for (const o of sorted(Object.keys(have))) {
        if (has(rows, o)) continue;
        if (has(get(saved, s), o)) stop('saved', s + ' ' + o);
        else if (rules.guarded_sections.includes(s.split(' ')[0]) && !rules.harmless_options.includes(o) && !keep.some((n) => has(get(fromFiles[n], s), o))) stop('added', s + '] ' + o);
        else if (has(get(mineText, s), o)) { note('option_off', s, o, have[o]); extra.push(commented('[' + s + '] ' + o + ': ' + have[o])); }
        else if (!keep.some((n) => has(get(fromFiles[n], s), o))) note('option_off', s, o, have[o]);
      }
    }
    // ---- limits that exclude each other: Klipper would not start with them
    const hot = ['min_extrude_temp', 'max_temp'].map((o) => {
      const r = rules.rows.extruder[o], mine = get(get(cur, 'extruder'), o);
      return number(keptLimit(mine, r, r.stock) ? mine : r.stock);
    });
    if (hot[0] >= hot[1]) stop('stricter', 'extruder max_temp');
    // ---- the toolhead board's sensor
    const tool = rules.toolhead_sensor, want = Object.assign({}, tool.options), head = get(cur, tool.section);
    if (head === undefined) note('added', tool.section);
    else {
      const t = number(get(head, 'max_temp'));
      if (get(head, 'sensor_type') !== want.sensor_type || get(head, 'sensor_mcu') !== want.sensor_mcu) stop('hardware', tool.section);
      else if (t !== null && t < tool.lowest_max_temp) stop('range', tool.section + ' max_temp');
      else if (t !== null && t < number(want.max_temp)) { want.max_temp = strip(head.max_temp); note('kept', tool.section, 'max_temp', tool.options.max_temp, want.max_temp); }
      else if (!same(get(head, 'max_temp'), want.max_temp)) note('back', tool.section, 'max_temp', get(head, 'max_temp'), want.max_temp);
    }
    // ---- the saved block
    for (const s of sorted(Object.keys(saved))) if (!has(rules.rows, s) && !s.startsWith('bed_mesh ')) stop('saved', s);
    for (const o of ['calibrate', 'reg_drive_current']) if (!has(get(cur, 'probe_eddy_current eddy'), o)) stop('eddy', o);
    // ---- what is neither Sovol's nor Wingman's
    const inFiles = (s) => Object.keys(fromFiles).some((n) => has(fromFiles[n], s));
    const judge = (s) => {                 // an added section: may it be switched off?
      const sp = s.indexOf(' '), kind = sp < 0 ? s : s.slice(0, sp), name = sp < 0 ? '' : strip(s.slice(sp + 1));
      if (kind === 'gcode_macro' && rules.commands.includes(name.toUpperCase())) stop('replaces', s);
      else if (!rules.may_be_switched_off.includes(kind)) stop('added', s);
      else { note('section_off', s); return true; }
      return false;
    };
    const ruled = (s) => has(rules.rows, s) || s === tool.section;
    // Sovol's files that go out of use: what the owner put into them goes too
    for (const n of sorted(used.filter((x) => !keep.includes(x)))) {
      const stock = base.stock_sections[n];
      for (const s of sorted(Object.keys(fromFiles[n]))) {
        if (ruled(s)) continue;            // judged above by its rows
        if (!has(stock, s)) judge(s);
        else if (sha256(sectionText(fromFiles[n][s])) !== stock[s]) {
          if (s.startsWith('gcode_macro ')) note('macro_back', s, '', n); else stop('stock_file', n + ', [' + s + ']');
        }
      }
    }
    for (const s of sorted(Object.keys(mineText))) {
      if (ruled(s)) continue;
      if (inFiles(s)) stop('replaces', s);
      else if (!has(saved, s) && judge(s)) {
        extra.push('#[' + s + ']');
        for (const o of sorted(Object.keys(mineText[s]))) extra.push(commented(o + ': ' + mineText[s][o]));
      }
    }
    if (stops.length) return result;
    // ---- the new file: Sovol's text, changed
    for (const s of sorted(Object.keys(ids))) text.set(s, 'canbus_uuid', ids[s], 'yours');
    for (const [what, s, o, value, why] of plan) if (what === 'off') text.off(s, o, why); else text[what](s, o, value, why);
    if (heater) for (const s of ['fan_generic fan2', 'fan_generic fan3']) { text.sectionOff(s, 'Wingman: SV08Max_Chamber.cfg uses this fan'); note('wingman', s); }
    const macros = connected ? 'SV08Max_Macros_Stock.cfg' : 'SV08Max_Macros.cfg';
    text.replace('[include Macro.cfg]', ['#[include Macro.cfg]  # Wingman: ' + macros + ' replaces it', '[include ' + macros + ']']
      .concat(heater ? ['[include SV08Max_Chamber.cfg]'] : [], ['[include SV08Max_Print.cfg]', '[include GroundCrew.cfg]']));    // always: see builder.py
    if (!connected) for (const n of ['buffer_stepper.cfg', 'plr.cfg']) text.replace('[include ' + n + ']', ['#[include ' + n + ']  # Wingman: the buffer is bypassed']);
    for (const n of ['timelapse.cfg', 'moonraker_obico_macros.cfg']) if (!used.includes(n)) text.replace('[include ' + n + ']', ['#[include ' + n + ']  # Ground Crew: you had it off']);
    let out = ['# printer.cfg for Wingman ' + base.wingman + ', made by Ground Crew ' + base.tool_version + " from Sovol's " + base.sovol_version + ' file.',
      '# Your old file is in the folder groundcrew.'].concat(text.lines);
    while (!strip(out[out.length - 1])) out.pop();
    out = out.concat(['', '[' + tool.section + ']  # Wingman: the protection of the print head reads it'],
      ['sensor_type', 'sensor_mcu', 'min_temp', 'max_temp'].map((o) => o + ': ' + want[o]));
    if (extra.length) out = out.concat(['', BLOCK, "# Yours, switched off by Ground Crew: neither Sovol's nor Wingman's", BLOCK], extra);
    const made = out.join('\n') + '\n' + (eff.block ? '\n' + eff.block : '');
    if (!checkResult(made, cur, eff, rules, heater, connected, tool, want, macros)) { stop('internal'); return result; }
    result.printer_cfg = made;
    return result;
  }

  const equal = (a, b) => { const k = sorted(Object.keys(a)); return k.join('\n') === sorted(Object.keys(b)).join('\n') && k.every((x) => (typeof a[x] === 'string' ? a[x] === b[x] : equal(a[x], b[x]))); };
  function checkResult(made, cur, eff, rules, heater, connected, tool, want, macros) {
    const seen = [];
    let res;
    try { res = effective(made, (n) => { seen.push(n); return ''; }); } catch (e) { if (e instanceof Unreadable) return false; throw e; }
    if (res.block !== eff.block || !equal(res.saved, eff.saved)) return false;
    const expect = eff.used.filter((n) => ['mainsail.cfg', 'timelapse.cfg', 'moonraker_obico_macros.cfg'].includes(n))
      .concat([macros, 'SV08Max_Print.cfg', 'GroundCrew.cfg'], heater ? ['SV08Max_Chamber.cfg'] : [], connected ? ['buffer_stepper.cfg', 'plr.cfg'] : []);
    if (sorted(expect).join('\n') !== seen.slice().sort(order).join('\n')) return false;
    const gone = heater ? ['fan_generic fan2', 'fan_generic fan3'] : [];
    const sections = sorted(Object.keys(rules.rows).concat(Object.keys(eff.saved), [tool.section]).filter((s) => !gone.includes(s)));
    if (sorted(Object.keys(res.all)).join('\n') !== sections.join('\n') || !equal(res.all[tool.section], want)) return false;
    for (const s of Object.keys(rules.rows)) {
      if (gone.includes(s)) continue;
      const rows = rules.rows[s], have = res.all[s];
      if (Object.keys(have).some((o) => !has(rows, o))) return false;
      for (const o of Object.keys(rows)) {
        const r = rows[o], mine = get(get(cur, s), o), now = get(have, o);
        const ours = r.kind === 'wingman' ? r.value : r.stock;
        const expected = !same(mine, r.stock) && keptLimit(mine, r, ours) ? mine : r.kind === 'wingman' ? r.value : r.kind === 'id' || (r.kind === 'measured' && mine !== undefined) ? mine : r.stock;
        if (!same(now, expected)) return false;
      }
    }
    return true;
  }
  return { decide, effective, ownSections, splitSaved, fingerprint, sha256, same, Unreadable };
}());
if (typeof module !== 'undefined') module.exports = GroundCrewEngine;
