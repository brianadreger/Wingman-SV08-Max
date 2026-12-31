# ----------------------------------------------------------------------
# Ground Crew's rules. The page (engine.js) and the printer both build the
# new printer.cfg from the same rule table, each with its own code, and the
# results must be the same to the byte.
# ----------------------------------------------------------------------
SAVED = ('\n#*# <---------------------- SAVE_CONFIG ---------------------->\n'
         '#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.'
         '\n#*#\n')
SECTION = re.compile(r'^\[([^\]]+)\]')
OPTION = re.compile(r'^([A-Za-z0-9_]+)\s*[:=]')
NUMBER = re.compile(r'^[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)$')
EARLIER = re.compile(r'^(sv08max_|sv08_|chamber_supervisor)', re.I)
BLOCK = '# ' + '-' * 70


class Unreadable(Exception):
    pass


def new_parser():
    return configparser.RawConfigParser(strict=False,
                                        inline_comment_prefixes=(';', '#'))


def read_text(text, fc, get, name, visited, used, unread):
    """As Klipper reads: a comment is cut off, an include is followed where it
    stands, the lines between two includes are read as one piece."""
    if name in visited:
        raise Unreadable(name)
    piece = []

    def flush():
        if piece:
            try:
                fc.read_string('\n'.join(piece))
            except configparser.Error:
                raise Unreadable(name)
            del piece[:]
    for line in text.split('\n'):
        line = line.split('#', 1)[0]
        m = SECTION.match(line)
        if m and m.group(1).startswith('include '):
            flush()
            inc = m.group(1)[8:].strip()
            sub = get(inc)
            if sub is None:
                unread.append(inc)
            else:
                used.append(inc)
                read_text(sub, fc, get, inc, visited + (name,), used, unread)
        else:
            piece.append(line)
    flush()


def to_dict(fc):
    return {s: dict(fc.items(s)) for s in fc.sections()}


def own_sections(text):
    """What stands in this one file itself; its includes are left out."""
    fc = new_parser()
    read_text(text, fc, lambda n: '', 'file', (), [], [])
    return to_dict(fc)


def split_saved(text):
    """The regular part, the saved block as it is, and its content."""
    pos = text.find(SAVED)
    if pos < 0:
        return text, '', ''
    regular, block = text[:pos], text[pos + 1:]
    out = ['']
    for line in text[pos + len(SAVED):].strip().split('\n'):
        if line and (not line.startswith('#*#')
                     or (len(line) >= 4 and not line.startswith('#*# '))):
            raise Unreadable('SAVE_CONFIG')
        out.append(line[4:])
    if '\n#*# ' in regular:
        raise Unreadable('SAVE_CONFIG')
    return regular, block, '\n'.join(out + [''])


def effective(text, get):
    """The settings as Klipper uses them. A saved value that also stands in
    the regular part, or in an included file, loses."""
    regular, block, saved_text = split_saved(text)
    used, unread = [], []
    fc = new_parser()
    read_text(regular, fc, get, 'printer.cfg', (), used, unread)
    reg = to_dict(fc)
    saved = own_sections(saved_text)
    out = {s: dict(o) for s, o in reg.items()}
    for s in saved:
        out.setdefault(s, {})
        for o in saved[s]:
            if o not in reg.get(s, {}):
                out[s][o] = saved[s][o]
    return {'all': out, 'regular': reg, 'saved': saved, 'block': block,
            'used': used, 'unread': unread}


def tokens(value):
    return [t for t in re.split(r'[\s,]+', re.sub(r'\s*:\s*', ':', value))
            if t]


def same(a, b):
    if a is None or b is None:
        return a is b
    ta, tb = tokens(a), tokens(b)
    if len(ta) != len(tb):
        return False
    for x, y in zip(ta, tb):
        if x == y:
            continue
        if NUMBER.match(x) and NUMBER.match(y):
            if abs(float(x) - float(y)) > 1e-9:
                return False
        elif not (x.lower() == y.lower() and x.lower() in ('true', 'false')):
            return False
    return True


def number(value):
    v = (value or '').strip()
    return float(v) if NUMBER.match(v) else None


def in_range(value, rule):
    if rule[0] == 'number':
        n = number(value)
        return n is not None and rule[1] <= n <= rule[2]
    if rule[0] == 'word':
        return value.strip() in rule[1].split()
    # The eddy probe's table: frequency:height pairs or a list of numbers
    t = [x for x in re.split(r'[\s,:]+', value) if x]
    return len(t) >= 20 and all(NUMBER.match(x) for x in t)


def stricter(mine, theirs, direction):
    a, b = number(mine), number(theirs)
    if a is None or b is None:
        return False
    return a < b if direction == 'lower' else a > b


def kept_limit(mine, row, ours):
    """An owner's limit that is stricter than ours and that Wingman can work
    with. It stays."""
    keep = row.get('keep')
    return (mine is not None and keep is not None
            and stricter(mine, ours, row['strict'])
            and (keep == 'any' or number(mine) >= number(keep)))


def compare(files, live):
    """Places where the files and Klipper's own answer differ. Klipper's
    values are there for known options, for all others the names."""
    out = []
    for s in sorted(set(files) | set(live['config']) | set(live['others'])):
        a, b = live['config'].get(s), files.get(s)
        names = live['others'].get(s)
        if b is None or (a is None and names is None):
            out.append(s)
            continue
        a = a or {}
        for o in sorted(set(a) | set(names or []) | set(b)):
            if o not in b or (o in a and not same(a[o], b[o])) \
                    or (o not in a and o not in (names or [])):
                out.append(s + ' ' + o)
    return out


def section_text(options):
    return '\n'.join(o + ' ' + ' '.join(tokens(options[o]))
                     for o in sorted(options) if o != 'canbus_uuid')


def fingerprint(text):
    """The settings of one file without comments, layout and board IDs."""
    d = own_sections(text)
    return sha256('\n'.join(
        ['include ' + n for n in includes(text)]
        + ['[' + s + ']\n' + section_text(d[s]) for s in sorted(d)])
        .encode('utf-8'))


def section_prints(text):
    """The same for every section of a file by itself."""
    d = own_sections(text)
    return {s: sha256(section_text(d[s]).encode('utf-8')) for s in d}


class Text:
    """The lines of Sovol's printer.cfg while they are being changed."""

    def __init__(self, text):
        self.lines = text.split('\n')

    def section(self, name):
        """First and last line of a section, empty lines at its end left out."""
        first = None
        for i, line in enumerate(self.lines):
            m = SECTION.match(line)
            if first is None:
                if m and m.group(1) == name:
                    first = i
            elif m or line.startswith('#['):
                break
        else:
            i = len(self.lines)
        if first is None:
            return None
        last = i - 1
        while last > first and not self.lines[last].strip():
            last -= 1
        return first, last

    def option(self, sec, opt):
        first, last = self.section(sec)
        for i in range(first + 1, last + 1):
            m = OPTION.match(self.lines[i])
            if m and m.group(1).lower() == opt:
                j = i
                while (j < last and self.lines[j + 1][:1] in (' ', '\t')
                       and self.lines[j + 1].strip()):
                    j += 1
                return i, j
        return None

    def set(self, sec, opt, value, note):
        i, j = self.option(sec, opt)
        name = OPTION.match(self.lines[i]).group(1)
        self.lines[i:j + 1] = ['%s: %s  # %s' % (name, one_line(value), note)]

    def off(self, sec, opt, note):
        i, j = self.option(sec, opt)
        self.lines[i] = self.lines[i].rstrip() + '  # ' + note
        for k in range(i, j + 1):
            self.lines[k] = '#' + self.lines[k]

    def add(self, sec, opt, value, note):
        first, last = self.section(sec)
        self.lines.insert(last + 1, '%s: %s  # %s'
                          % (opt, one_line(value), note))

    def section_off(self, sec, note):
        first, last = self.section(sec)
        self.lines[first] = self.lines[first].rstrip() + '  # ' + note
        for k in range(first, last + 1):
            if self.lines[k].strip():
                self.lines[k] = '#' + self.lines[k]

    def replace(self, line, new):
        i = self.lines.index(line)
        self.lines[i:i + 1] = new


def one_line(value):
    return ' '.join(value.split())


def commented(value):
    """A value of the owner's behind a comment sign, whatever is in it."""
    return '\n'.join('#' + ('    ' if i else '') + l.rstrip()
                     for i, l in enumerate(value.split('\n')))


def decide(box, ans, rules, base):
    """Returns stops, notes and, if there are no stops, the new printer.cfg."""
    stops, notes = [], []

    def stop(code, detail=''):
        if [code, detail] not in stops:
            stops.append([code, detail])

    def note(code, sec, opt='', mine='', new=''):
        notes.append([code, sec, opt, mine or '', new or ''])
    result = {'stops': stops, 'notes': notes, 'printer_cfg': None,
              'heater_id': None}
    live = box['live']
    files = {f['name']: f['text'] for f in box['files']}
    heater, connected = ans['heater'], ans['buffer'] == 'connected'
    # ---- the printer's software
    if box['sovol_version']['version'] != base['sovol_version']:
        stop('sovol_version', box['sovol_version']['version'] or '')
    if live['version'] != base['klipper_version']:
        stop('klipper_version', live['version'] or '')
    for n in sorted(base['klipper']):
        if box['klipper'].get(n) != base['klipper'][n]:
            stop('klipper_file', n)
    for n in sorted([f['name'] for f in box['other_files']]
                    + [n.split('/')[-1] for n in box['klipper']]):
        if EARLIER.match(n):
            stop('earlier', n)
    if not ans['original']:
        stop('not_confirmed')
    if live['state'] != 'ready' or live['config'] is None \
            or live['others'] is None:
        stop('not_ready', live['state'] or '')
    if live['save_pending'] is not False:   # not known is not enough
        stop('save_pending')
    for r in box['refused']:
        if r['name'] in base['known']:
            stop('file', r['name'])
    for n in sorted(files):
        if files[n] is None:
            stop('file', n)
    if stops:
        return result
    # ---- the settings in use, from Klipper and from the files
    try:
        eff = effective(files['printer.cfg'].replace('\r\n', '\n'),
                        lambda n: (files.get(n) or '').replace('\r\n', '\n')
                        if n in files else None)
        mine_text = own_sections(split_saved(
            files['printer.cfg'].replace('\r\n', '\n'))[0])
        from_files = {}
        for n in sorted(files):
            if n != 'printer.cfg':
                from_files[n] = own_sections(files[n].replace('\r\n', '\n'))
    except Unreadable as e:
        stop('unreadable', str(e))
        return result
    cur, saved = eff['all'], eff['saved']
    # An unknown name or a wildcard could pick up the new files too early
    for n in sorted(set(eff['unread'])):
        stop('include', n)
    if stops:
        return result
    for where in compare(cur, live):
        stop('files_differ', where)
    # ---- the boards
    needed = set(s for s in cur if s == 'mcu' or s.startswith('mcu '))
    for s in sorted(needed | {'mcu', 'mcu extra_mcu'}):
        b = live['boards'].get(s)
        want = base['boards'].get(s)
        if want is None:
            stop('board_unknown', s)
        elif not b or [b['version'], b['chip']] != want:
            stop('board', s)
    # ---- the set-up that was chosen
    used = set(eff['used'])
    if connected and 'buffer_stepper.cfg' not in used:
        stop('buffer_not_in_use')
    if not heater and 'chamber_hot.cfg' in used:
        stop('heater_in_use')
    if heater:
        hot = (cur.get('mcu hot_mcu') or from_files.get(
            'chamber_hot.cfg', {}).get('mcu hot_mcu') or {}).get('canbus_uuid')
        if hot is None or not re.match(r'^[0-9a-f]{12}$', hot):
            stop('heater_id')
        result['heater_id'] = hot
    keep = [n for n in ('mainsail.cfg', 'timelapse.cfg',
                        'moonraker_obico_macros.cfg') if n in used]
    if 'mainsail.cfg' not in used:
        stop('stock_file', 'mainsail.cfg')
    if connected:
        keep += ['buffer_stepper.cfg', 'plr.cfg']
    if 'GroundCrew.cfg' in used:
        keep += ['GroundCrew.cfg']
    for n in keep:
        if (n not in files or fingerprint(files[n].replace('\r\n', '\n'))
                != base['fingerprints'][n]):
            stop('stock_file', n)
    # ---- every setting of Sovol's printer.cfg against its rule
    text = Text(base['template'])
    off = 'Ground Crew: '
    plan, extra, ids = [], [], {}
    for s in sorted(rules['rows']):
        rows, have = rules['rows'][s], cur.get(s)
        if have is None:
            if any(r['kind'] in ('hardware', 'id', 'nozzle')
                   for r in rows.values()):
                stop('hardware', s)
            else:
                note('back', s)
            have = {}
        for o in sorted(rows):
            r, mine = rows[o], have.get(o)
            stock, kind = r['stock'], r['kind']
            in_saved = o in saved.get(s, {})
            if in_saved and kind != 'measured':
                stop('saved', s + ' ' + o)
                continue
            if kind == 'wingman':
                new = r['value']
                if not same(mine, stock) and kept_limit(mine, r, new):
                    plan.append(('set', s, o, mine, "yours, stricter than "
                                 "Wingman's " + new))
                    note('kept', s, o, new, mine)
                    continue
                if (r.get('strict') and mine is not None
                        and not same(mine, stock)
                        and (number(mine) is None or stricter(
                            mine, stock if new is None else new,
                            r['strict']))):
                    stop('stricter', s + ' ' + o)
                if stock is None:
                    if new is not None:
                        plan.append(('add', s, o, new, 'Wingman'))
                elif new is None:
                    plan.append(('off', s, o, None, 'Wingman: not used'))
                elif not same(stock, new):
                    plan.append(('set', s, o, new, "Wingman, Sovol's is "
                                 + one_line(stock)))
                if not same(mine, new):
                    note('wingman', s, o, mine, new)
            elif kind == 'id':
                if not re.match(r'^[0-9a-f]{12}$', mine or ''):
                    stop('id', s)
                ids[s] = mine
            elif kind == 'nozzle':
                if not same(mine, '0.4'):
                    stop('nozzle', mine or '')
            elif kind == 'measured':
                if mine is None:
                    if stock is not None:
                        note('back', s, o, mine, stock)
                    continue
                if in_saved and not same(mine, saved[s][o]):
                    stop('two_values', s + ' ' + o)
                elif not in_range(mine, r['range']):
                    stop('range', s + ' ' + o)
                elif in_saved:
                    if stock is not None:
                        plan.append(('off', s, o, None, off + 'the saved '
                                     'value at the end of this file is used'))
                elif stock is None:
                    plan.append(('add', s, o, mine, 'yours'))
                elif not same(mine, stock):
                    plan.append(('set', s, o, mine, "yours, Sovol's is "
                                 + one_line(stock)))
                if not same(mine, stock):
                    note('kept', s, o, stock, 'saved' if in_saved else mine)
            elif not same(mine, stock):
                if kind == 'hardware':
                    stop('hardware', s + ' ' + o)
                elif kind == 'safety' and kept_limit(mine, r, stock):
                    plan.append(('set', s, o, mine, "yours, stricter than "
                                 "Sovol's " + one_line(stock)))
                    note('kept', s, o, stock, mine)
                elif (kind == 'safety' and mine is not None
                      and (number(mine) is None
                           or stricter(mine, stock, r['strict']))):
                    stop('stricter', s + ' ' + o)
                elif mine is None and 'missing' in r:
                    stop('limit_missing', '%s: %s in [%s] (without it Klipper '
                         'uses %s)' % (o, one_line(stock), s, r['missing']))
                else:
                    note('back', s, o, mine, stock)
        for o in sorted(have):
            if o not in rows:
                if o in saved.get(s, {}):
                    stop('saved', s + ' ' + o)
                elif (s.split(' ')[0] in rules['guarded_sections'] and o not in
                      rules['harmless_options'] and not any(
                          o in from_files[n].get(s, {}) for n in keep)):
                    stop('added', s + '] ' + o)
                elif o in mine_text.get(s, {}):
                    note('option_off', s, o, have[o])
                    extra.append(commented('[' + s + '] ' + o + ': '
                                           + have[o]))
                elif not any(o in from_files[n].get(s, {}) for n in keep):
                    note('option_off', s, o, have[o])
    # ---- limits that exclude each other: Klipper would not start with them
    hot = {}
    for o in ('min_extrude_temp', 'max_temp'):
        r, mine = rules['rows']['extruder'][o], cur.get('extruder', {}).get(o)
        hot[o] = number(mine if kept_limit(mine, r, r['stock'])
                        else r['stock'])
    if hot['min_extrude_temp'] >= hot['max_temp']:
        stop('stricter', 'extruder max_temp')
    # ---- the toolhead board's sensor
    tool = rules['toolhead_sensor']
    want = dict(tool['options'])
    mine = cur.get(tool['section'])
    if mine is None:
        note('added', tool['section'])
    else:
        t = number(mine.get('max_temp'))
        if (mine.get('sensor_type') != want['sensor_type']
                or mine.get('sensor_mcu') != want['sensor_mcu']):
            stop('hardware', tool['section'])
        elif t is not None and t < tool['lowest_max_temp']:
            stop('range', tool['section'] + ' max_temp')
        elif t is not None and t < number(want['max_temp']):
            want['max_temp'] = mine['max_temp'].strip()
            note('kept', tool['section'], 'max_temp',
                 tool['options']['max_temp'], want['max_temp'])
        elif not same(mine.get('max_temp'), want['max_temp']):
            note('back', tool['section'], 'max_temp', mine.get('max_temp'),
                 want['max_temp'])
    # ---- the saved block
    for s in sorted(saved):
        if s not in rules['rows'] and not s.startswith('bed_mesh '):
            stop('saved', s)
    for o in ('calibrate', 'reg_drive_current'):
        if o not in cur.get('probe_eddy_current eddy', {}):
            stop('eddy', o)
    # ---- what is neither Sovol's nor Wingman's
    def judge(s):
        """An added section: may it be switched off?"""
        kind, _, name = s.partition(' ')
        if kind == 'gcode_macro' and name.strip().upper() in rules['commands']:
            stop('replaces', s)
        elif kind not in rules['may_be_switched_off']:
            stop('added', s)
        else:
            note('section_off', s)
            return True
        return False
    ruled = set(rules['rows']) | {tool['section']}
    # Sovol's files that go out of use: what the owner put into them goes too
    for n in sorted(used - set(keep)):
        stock = base['stock_sections'][n]
        prints = section_prints(files[n].replace('\r\n', '\n'))
        for s in sorted(prints):
            if s in ruled:
                continue                # judged above by its rows
            if s not in stock:
                judge(s)
            elif prints[s] != stock[s]:
                if s.startswith('gcode_macro '):
                    note('macro_back', s, '', n)
                else:
                    stop('stock_file', n + ', [' + s + ']')
    for s in sorted(mine_text):
        if s in ruled:
            continue
        if any(s in from_files[n] for n in from_files):
            stop('replaces', s)
        elif s not in saved and judge(s):
            extra.append('#[' + s + ']')
            for o in sorted(mine_text[s]):
                extra.append(commented(o + ': ' + mine_text[s][o]))
    if stops:
        return result
    # ---- the new file: Sovol's text, changed
    for s in sorted(ids):
        text.set(s, 'canbus_uuid', ids[s], 'yours')
    for what, s, o, value, why in plan:
        if what == 'off':
            text.off(s, o, why)
        else:
            getattr(text, what)(s, o, value, why)
    if heater:
        for s in ('fan_generic fan2', 'fan_generic fan3'):
            text.section_off(s, 'Wingman: SV08Max_Chamber.cfg uses this fan')
            note('wingman', s)
    macros = 'SV08Max_Macros_Stock.cfg' if connected else 'SV08Max_Macros.cfg'
    text.replace('[include Macro.cfg]', [
        '#[include Macro.cfg]  # Wingman: ' + macros + ' replaces it',
        '[include ' + macros + ']'] + (
        ['[include SV08Max_Chamber.cfg]'] if heater else [])
        # Always there: Black Box has no line of ours in its file, but the
        # printer needs the buttons, for the way back too
        + ['[include SV08Max_Print.cfg]', '[include GroundCrew.cfg]'])
    if not connected:
        for n in ('buffer_stepper.cfg', 'plr.cfg'):
            text.replace('[include ' + n + ']', [
                '#[include ' + n + ']  # Wingman: the buffer is bypassed'])
    for n in ('timelapse.cfg', 'moonraker_obico_macros.cfg'):
        if n not in used:
            text.replace('[include ' + n + ']', [
                '#[include ' + n + ']  # Ground Crew: you had it off'])
    out = ['# printer.cfg for Wingman ' + base['wingman'] + ', made by '
           'Ground Crew ' + TOOL_VERSION + " from Sovol's " +
           base['sovol_version'] + ' file.',
           '# Your old file is in the folder groundcrew.'] + text.lines
    while not out[-1].strip():
        out.pop()
    out += ['', '[' + tool['section'] + ']  # Wingman: the protection of the '
            'print head reads it'] + [o + ': ' + want[o] for o in (
                'sensor_type', 'sensor_mcu', 'min_temp', 'max_temp')]
    if extra:
        out += ['', BLOCK, "# Yours, switched off by Ground Crew: neither "
                "Sovol's nor Wingman's", BLOCK] + extra
    new = '\n'.join(out) + '\n'
    new += '\n' + eff['block'] if eff['block'] else ''
    if not check_result(new, cur, eff, rules, base, heater, connected, tool,
                        want, macros):
        stop('internal')
        return result
    result['printer_cfg'] = new
    return result


def check_result(new, cur, eff, rules, base, heater, connected, tool, want,
                 macros):
    """Read the result again as Klipper does. Nothing but what the rules say
    may be different."""
    seen = []
    try:
        res = effective(new, lambda n: seen.append(n) or '')
    except Unreadable:
        return False
    if res['block'] != eff['block'] or res['saved'] != eff['saved']:
        return False
    expect = [n for n in eff['used'] if n in (
        'mainsail.cfg', 'timelapse.cfg', 'moonraker_obico_macros.cfg')] + [
        macros, 'SV08Max_Print.cfg', 'GroundCrew.cfg']
    expect += ['SV08Max_Chamber.cfg'] if heater else []
    expect += ['buffer_stepper.cfg', 'plr.cfg'] if connected else []
    if sorted(set(expect)) != sorted(seen):
        return False
    gone = ('fan_generic fan2', 'fan_generic fan3') if heater else ()
    sections = set(rules['rows']) | set(eff['saved']) | {tool['section']}
    if set(res['all']) != sections - set(gone):
        return False
    if res['all'][tool['section']] != want:
        return False
    for s in rules['rows']:
        if s in gone:
            continue
        rows, have = rules['rows'][s], res['all'][s]
        if set(have) - set(rows):
            return False
        for o in rows:
            r = rows[o]
            mine = cur.get(s, {}).get(o)
            ours = r['value'] if r['kind'] == 'wingman' else r['stock']
            if not same(mine, r['stock']) and kept_limit(mine, r, ours):
                ok = same(have.get(o), mine)
            elif r['kind'] == 'wingman':
                ok = same(have.get(o), r['value'])
            elif r['kind'] == 'id' or (r['kind'] == 'measured'
                                       and mine is not None):
                ok = same(have.get(o), mine)
            else:
                ok = same(have.get(o), r['stock'])
            if not ok:
                return False
    return True
