#!/usr/bin/env python3
"""Builds everything into dist/: groundcrew.py, GroundCrew.cfg and GroundCrew.html.
rules.json comes from make_rules.py (it needs Sovol's Klipper) and is committed."""
import base64, hashlib, json, os, re, sys
from gcbuild import B, HERE, MARK, RELEASED, S, badge, baseline_data, module, one_file, read, released_files, source, write
os.makedirs(os.path.join(HERE, 'dist'), exist_ok=True)
def help_words(m, data):
    """Every field and word that may stand in a help file, for the page's check before it is saved."""
    text = read(S, 'groundcrew.py'); known = lambda t: t if t in text else sys.exit('not in groundcrew.py any more: ' + t)
    return {'fields': ['format', 'format_version', 'tool_version', 'created', 'sovol_version', 'klipper state', 'Klipper version', known("Klipper files that are not Sovol's 2.1.9"),
                       'Klipper files that Sovol does not have', 'boards', 'settings files', 'not from Sovol', 'Sovol sections missing', 'files not opened', 'log'],
            'differ': "Klipper files that are not Sovol's 2.1.9", 'klipper': [known("Sovol's 2.1.9"), known('other or no answer')], 'boards': [known("Sovol's 2.1.9 firmware"), known('other firmware')],
            'log': [name for name, _ in m.LOG], 'config': {f: {s: sorted(o) for s, o in c.items()} for f, c in data['config'].items()}}
data = baseline_data(); src = json.loads(read(B, 'sovol_2.1.9.json')); NAMES = ['BlackBox.txt', 'groundcrew.py', 'GroundCrew.cfg']; single = one_file(data)
if os.path.exists(os.path.join(HERE, 'rules.json')):          # Ground Crew too, not Black Box alone
    NAMES.append('GroundCrew.html'); m = module(source(data)); raw = read(B, 'printer.cfg'); rules = json.loads(read(HERE, 'rules.json'))
    files = released_files()
    WINGMAN = re.search(r"(?m)^VERSION = '([^']+)'", files['sv08max_print.py']).group(1)
    # ---- what both builders know besides the rules. No board IDs: a mark in their place
    template = re.sub(r'(?m)^(canbus_uuid\s*:\s*)[0-9a-f]{12}\s*$', r'\1YOURS', m.split_saved(raw)[0])
    assert template.count('canbus_uuid: YOURS') == 2 and not re.search(r'\b[0-9a-f]{12}\b', template)
    base = {'sovol_version': src['sovol_version'], 'klipper_version': src['klipper_version'], 'klipper': src['klipper'], 'boards': src['boards'],
            'wingman': WINGMAN, 'tool_version': m.TOOL_VERSION, 'template': template, 'known': sorted(m.KNOWN),
            'fingerprints': {n: m.fingerprint(read(B, n)) for n in ('mainsail.cfg', 'timelapse.cfg', 'moonraker_obico_macros.cfg', 'buffer_stepper.cfg', 'plr.cfg')},
            'stock_sections': {n: m.section_prints(read(B, n)) for n in ('Macro.cfg', 'buffer_stepper.cfg', 'plr.cfg', 'chamber_hot.cfg')}}
    base['fingerprints']['GroundCrew.cfg'] = m.fingerprint(read(HERE, 'GroundCrew.cfg'))
    write(json.dumps(base, indent=1, sort_keys=True), HERE, 'base.json')
    # ---- the printer's part
    data.update(rules=rules, base=base, badge=badge(WINGMAN), release={n: {'folder': f, 'sha256': hashlib.sha256(files[n].encode('utf-8')).hexdigest()} for n, f in RELEASED.items()})
    # ---- the page: one file, one fixed script, no network
    page_data = json.dumps({'rules': rules, 'base': base, 'files': files, 'blackbox': single, 'help': help_words(m, data)}, sort_keys=True).replace('<', '\\u003c')
    script = '\n'.join(["'use strict';", 'window.GC = ' + page_data + ';'] + [read(S, n) for n in ('engine.js', 'messages.js', 'checklist.js', 'app.js')])
    assert '</script' not in script.lower() and '<!--' not in script
    style, page = read(S, 'style.css'), read(S, 'page.html')
    h = lambda t: "'sha256-%s'" % base64.b64encode(hashlib.sha256(t.encode('utf-8')).digest()).decode()
    for mark, value in (('@@CSP@@', h(script)), ('@@CSS_CSP@@', h(style)), ('@@STYLE@@', style), ('@@SCRIPT@@', script)):
        assert page.count(mark) == 1; page = page.replace(mark, value)
    write(page, HERE, 'dist', 'GroundCrew.html')
write(single, HERE, 'dist', 'BlackBox.txt'); write('\n'.join(l for l in single.split('\n') if l.startswith('#:')) + '\n', HERE, 'BlackBox.packed')
write(source(data), HERE, 'dist', 'groundcrew.py'); write(read(HERE, 'GroundCrew.cfg'), HERE, 'dist', 'GroundCrew.cfg')
ids = {i for n in src['config'] for i in re.findall(r'canbus_uuid\s*[:=]\s*([0-9a-f]{12})', read(B, n))}
for n in NAMES:
    t = read(HERE, 'dist', n); assert not [i for i in ids if i in t], 'a board ID is in ' + n
    print('%-16s %7d bytes  %s' % (n, len(t.encode('utf-8')), hashlib.sha256(t.encode('utf-8')).hexdigest()))
