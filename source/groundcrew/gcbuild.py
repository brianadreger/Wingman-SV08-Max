"""The parts of the build that the tests use too."""
import base64, configparser, hashlib, json, os, re, sys, types, zlib
HERE = os.path.dirname(os.path.abspath(__file__)); B = os.path.join(HERE, 'baseline'); S = os.path.join(HERE, 'src')
W = os.environ.get('WINGMAN') or os.path.dirname(HERE)          # the folder with the Wingman files
RELEASED = {'SV08Max_Macros.cfg': 'config', 'SV08Max_Macros_Stock.cfg': 'config', 'SV08Max_Print.cfg': 'config', 'SV08Max_Chamber.cfg': 'config',
            'sv08max_print.py': 'extras', 'sv08max_chamber.py': 'extras'}
MARK = 'canbus_uuid: REPLACE_WITH_YOURS'


def read(*p):
    with open(os.path.join(*p), encoding='utf-8', newline='') as f: return f.read()


def write(text, *p):
    with open(os.path.join(*p), 'w', encoding='utf-8', newline='') as f: f.write(text)


def released_files():
    """The Wingman files as they are published: the same, without a board ID."""
    out = {n: read(W, n) for n in RELEASED}
    t, n = re.subn(r'(?m)^canbus_uuid:\s*(?:[0-9a-f]{12}|REPLACE_WITH_YOURS)[ \t]*$', MARK, out['SV08Max_Chamber.cfg'])
    old = ("# YOUR OWN heater board's ID goes here (this one belongs to the printer this\n# file came from). Upgrading: keep the ID you already have.\n",
           "# YOUR OWN heater board's ID goes here. It is in your own chamber_hot.cfg,\n# under the same section. Upgrading: keep the ID you already have.\n")
    assert n == 1 and t.count(old[0]) + t.count(old[1]) == 1; out['SV08Max_Chamber.cfg'] = t.replace(*old)
    return out


def baseline_data():
    """What Black Box knows of Sovol's files."""
    base = json.loads(read(B, 'sovol_2.1.9.json')); config = {}
    # The public source has made-up board IDs in Sovol's files, and this list, so that the same bytes come out
    swap = json.loads(read(B, 'made_up_ids.json')) if os.path.exists(os.path.join(B, 'made_up_ids.json')) else {'files': {}, 'ids': {}}
    for name in sorted(base['config']):
        raw = open(os.path.join(B, name), 'rb').read()
        assert hashlib.sha256(raw).hexdigest() == swap['files'].get(name, base['config'][name]), name
        if name in ('timelapse.cfg', 'moonraker_obico_macros.cfg', 'mainsail.cfg'): config[name] = {}; continue      # only: same as Sovol's, or not
        fc = configparser.RawConfigParser(strict=False, allow_no_value=True, inline_comment_prefixes=('#', ';'))
        fc.read_string(re.sub(r'(?m)^#\*# ?', '', raw.decode('utf-8')))
        config[name] = {s: {o: ' '.join((fc.get(s, o) or '').split()) if o not in ('gcode', 'canbus_uuid')
                            else swap['ids'].get(' '.join((fc.get(s, o) or '').split())) or 'text ' + hashlib.sha256(' '.join(fc.get(s, o).split()).encode()).hexdigest()[:16] for o in fc.options(s)}
                        for s in fc.sections() if not s.startswith('include ')}
    # The only options whose values are taken from Klipper's answer
    covered = {s: set(o) for s, o in {
        'temperature_sensor Toolhead_Temp': ('sensor_type', 'sensor_mcu', 'min_temp', 'max_temp'), 'bed_mesh': ('split_delta_z', 'move_check_distance'),
        'input_shaper': ('shaper_type', 'shaper_type_x', 'shaper_type_y', 'shaper_freq_x', 'shaper_freq_y'), 'probe_eddy_current eddy': ('calibrate', 'reg_drive_current')}.items()}
    for text in [read(B, n) for n in base['config']] + [read(W, n) for n in RELEASED if n.endswith('.cfg')] + [read(HERE, 'GroundCrew.cfg')]:
        fc = configparser.RawConfigParser(strict=False, allow_no_value=True, inline_comment_prefixes=('#', ';')); fc.read_string(re.sub(r'(?m)^#\*# ?', '', text))
        for s in fc.sections():
            if not s.startswith('include '): covered.setdefault(s, set()).update(o for o in fc.options(s) if re.match('^[a-z0-9_]+$', o))
    return {'klipper_version': base['klipper_version'], 'boards': base['boards'], 'covered': {s: sorted(o) for s, o in covered.items()},
            'sovol_version': base['sovol_version'], 'klipper': base['klipper'], 'config_sha256': base['config'], 'config': config}


def badge(version):
    """The block for Mainsail's style sheet: our logo and the version next to the printer's name."""
    def logo(wings, body):
        art = read(S, 'badge.svg').strip().replace('WINGS', wings).replace('BODY', body)
        for sign in '#<>': art = art.replace(sign, '%%%02X' % ord(sign))
        return 'url("data:image/svg+xml,' + art + '")'
    return read(S, 'badge.css').replace('@@VERSION@@', version).replace('@@DARK@@', logo('#6fb1f2', '#fff')).replace('@@LIGHT@@', logo('#3f78b8', '#1f5fae'))


def source(data):
    """groundcrew.py from its parts."""
    text = json.dumps(data, sort_keys=True, indent=0); src = read(S, 'groundcrew.py')
    assert "'''" not in text and '\\' not in re.sub(r'\\[ntu"\\]', '', text)
    assert src.count('@@DATA@@') == 1 and src.count('# @@INCLUDE@@') == 1
    parts = [read(S, n).rstrip() for n in ('builder.py', 'installer.py') if os.path.exists(os.path.join(S, n))]
    return src.replace('# @@INCLUDE@@', '\n\n\n'.join(parts)).replace('@@DATA@@', '\n' + text + '\n')


def unpacked(cfg):
    """The program inside a BlackBox.txt."""
    return zlib.decompress(base64.b64decode(''.join(l[2:].strip() for l in cfg.split('\n') if l.startswith('#:')))).decode('utf-8')


def one_file(data):
    """BlackBox.txt: the collector without the installer, packed into comment lines."""
    text = json.dumps(data, sort_keys=True, indent=0)
    program = read(S, 'groundcrew.py').replace('# @@INCLUDE@@', read(S, 'once.py').rstrip()).replace('@@DATA@@', '\n' + text + '\n')
    # zlib packs differently from one version to the next. BlackBox.packed keeps the packed lines; they are used as long as this very program is in them
    lines, old = None, os.path.join(HERE, 'BlackBox.packed')
    if os.path.exists(old):
        try: lines = [l for l in read(old).split('\n') if l.startswith('#:')] if unpacked(read(old)) == program else None
        except (ValueError, zlib.error): pass
    if lines is None:
        packed = base64.b64encode(zlib.compress(program.encode('utf-8'), 9)).decode(); lines = ['#:' + packed[i:i + 120] for i in range(0, len(packed), 120)]
    out = read(HERE, 'BlackBox.txt').replace('@@PROGRAM@@', '\n'.join(lines))
    assert out.isascii() and '@@' not in out
    return out


def module(text, path=os.path.join(HERE, 'dist', 'groundcrew.py')):
    m = types.ModuleType('gc_module'); m.__file__ = path
    exec(compile(text, path, 'exec'), m.__dict__)
    return m
