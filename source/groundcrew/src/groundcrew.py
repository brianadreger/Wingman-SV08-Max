#!/usr/bin/env python3
# Black Box and Ground Crew | the part that runs on the printer
# Wingman for SV08 Max | Brian Dreger | GPL-3.0
#
#   python3 groundcrew.py blackbox     collect the settings (reads only)
#   python3 groundcrew.py status       what is there
#
# Needs nothing but the Python 3 that is already on the printer. Talks only to
# Moonraker on this same printer (127.0.0.1), never to the network.
import sys
# Python would also look for its own modules beside this file, that is in the
# config folder. A stray json.py there must never run
sys.path = [p for p in sys.path if p and not __file__.startswith(p + '/')]
import configparser
import contextlib
import ctypes
import datetime
import errno
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import time
import urllib.parse
import urllib.request

TOOL_VERSION = '0.9.0'
FORMAT = 1

# Sovol's 2.1.9 files: what is stock. Filled in by build.py.
DATA = json.loads(r'''@@DATA@@''')

# GROUNDCREW_ROOT: a made-up printer for the tests; empty on a real one
ROOT = os.environ.get('GROUNDCREW_ROOT', '')
HOME = ROOT + '/home/sovol'
CONFIG = HOME + '/printer_data/config'
LOGS = HOME + '/printer_data/logs'
VERSION_FILE = HOME + '/printer_data/build/.version.cfg'
KLIPPY = HOME + '/klipper/klippy'
MOONRAKER = os.environ.get('GROUNDCREW_MOONRAKER', 'http://127.0.0.1:7125')
OUT = CONFIG + '/groundcrew'

MAX_FILE = 2 << 20                # bytes: a settings file is never this large
MAX_TOTAL = 8 << 20
MAX_FILES = 60
MAX_DEPTH = 8
MAX_NAMES = 5000                  # more files than this: said, not cut silently
# The only files that are ever opened. Everything else is reported by name:
# moonraker-obico.cfg, for one, ends in .cfg too and holds a password.
# Three of Sovol's are links; each may lead to exactly one file.
KNOWN = {'printer.cfg': None, 'Macro.cfg': None, 'buffer_stepper.cfg': None,
         'plr.cfg': None, 'chamber_hot.cfg': None, 'GroundCrew.cfg': None,
         'mainsail.cfg': HOME + '/mainsail-config/client.cfg',
         'timelapse.cfg':
             HOME + '/moonraker-timelapse/klipper_macro/timelapse.cfg',
         'moonraker_obico_macros.cfg':
             HOME + '/moonraker-obico/include_cfgs/moonraker_obico_macros.cfg'}
BESIDE = ('Macro.cfg', 'buffer_stepper.cfg', 'plr.cfg', 'chamber_hot.cfg')


class Stop(Exception):
    """Something the owner has to know. Nothing was changed."""


class NotOpened(Exception):
    """This file is not one that Black Box may open."""


def say(text):
    # Names of files come from the printer: no control characters
    # and ASCII only, because Klipper reads the console output in pieces
    print(re.sub(r'[^\x20-\x7e]', '?', text))
    sys.stdout.flush()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def rel(path):
    """The path as it is on the printer, without the tests' made-up root."""
    return path[len(ROOT):] if ROOT and path.startswith(ROOT) else path


def open_folder(path):
    """A folder below the home folder, opened step by step from there. None
    of the steps may be a link."""
    fd = os.open(HOME, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for step in os.path.relpath(path, HOME).split(os.sep):
            if step == '.':
                continue
            if step == '..':
                raise NotOpened('is outside of the home folder')
            new = os.open(step, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                          | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = new
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_regular(path):
    """One regular file, opened once: no link anywhere on the way from the
    home folder, no pipe that would wait. The open file itself is checked, so
    nobody can swap it between the check and the reading."""
    folder, name = os.path.split(path)
    try:
        at = open_folder(folder)
    except OSError as e:
        raise NotOpened('lies in a folder that is a link' if e.errno in (
            errno.ELOOP, errno.ENOTDIR) else
            (e.strerror or 'cannot be opened').lower())
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                     | os.O_CLOEXEC, dir_fd=at)
    except OSError as e:
        raise NotOpened('is a link' if e.errno == errno.ELOOP
                        else (e.strerror or 'cannot be opened').lower())
    finally:
        os.close(at)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise NotOpened('is not a normal file')
    return os.fdopen(fd, 'rb')


def open_checked(path, limit):
    """All bytes of one regular file, or NotOpened."""
    with open_regular(path) as f:
        data = f.read(limit + 1)
        if len(data) > limit:
            raise NotOpened('is larger than %d MB' % (limit >> 20)
                            if limit >> 20 else 'is too large')
        return data


def place_of(name):
    """Where this file of the config folder really lies."""
    if name not in KNOWN:
        raise NotOpened("is not one of Sovol's files")
    path = os.path.join(CONFIG, name)
    if os.path.islink(path):
        # The link's own text must name the one file it may lead to
        target = KNOWN[name]
        if target is None or os.path.normpath(os.path.join(
                CONFIG, os.readlink(path))) != target:
            raise NotOpened('is a link to an unknown file')
        path = target
    return path


def settings_file(name):
    """One file of the config folder by its plain name."""
    return open_checked(place_of(name), MAX_FILE)


def flush_folder(folder):
    d = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(d)
    finally:
        os.close(d)


def write_new(path, data, mode=0o600):
    """Write a new file: under a name of its own first, flushed, then given
    its real name in one step. Never over a file that is there, also not one
    that somebody makes in this very moment."""
    tmp = '%s.%s.part' % (path, secrets.token_hex(4))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 mode)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        try:
            os.link(tmp, path, follow_symlinks=False)
        except FileExistsError:
            raise Stop("%s is already there" % rel(path))
    finally:
        os.unlink(tmp)                  # ours: nobody else knows this name
    flush_folder(os.path.dirname(path))


def exchange(a, b):
    """Two names swap their files in one step. Linux, renameat2."""
    libc = ctypes.CDLL(None, use_errno=True)
    call = getattr(libc, 'renameat2', None)
    if call is None:
        raise Stop("this system cannot exchange two files in one step")
    if call(-100, os.fsencode(a), -100, os.fsencode(b), 2) != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), a)


def own_folder(*parts):
    """groundcrew/ in the config folder, or a new folder in it. For the owner
    only: they hold calibration and board IDs."""
    path = CONFIG
    try:
        os.close(open_folder(path))
    except (OSError, NotOpened):
        raise Stop("%s is not a normal folder" % rel(path))
    for step in ('groundcrew',) + parts:
        path = os.path.join(path, step)
        if os.path.islink(path) or (os.path.lexists(path)
                                    and not os.path.isdir(path)):
            raise Stop("%s is in the way: it is not a folder" % rel(path))
        if not os.path.isdir(path):
            os.mkdir(path, 0o700)
            flush_folder(os.path.dirname(path))
        elif stat.S_IMODE(os.stat(path).st_mode) & 0o077:
            os.chmod(path, 0o700)
    return path


def fresh_stamp(*kinds, folder=OUT):
    """Date and time, with -2, -3 ... if something of this second is there."""
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    for n in range(1, 10):
        s = stamp if n == 1 else '%s-%d' % (stamp, n)
        if not any(os.path.lexists(folder + '/' + k % s) for k in kinds):
            return s
    raise Stop("too many at once. Try again")


# ----------------------------------------------------------------------
# Moonraker, on this printer only
# ----------------------------------------------------------------------
def moonraker(path, timeout=5.):
    """The answer's 'result', or None if Moonraker does not answer."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(MOONRAKER + path, timeout=timeout) as r:
            data = r.read(MAX_TOTAL + 1)
            if len(data) > MAX_TOTAL:
                return None
            return json.loads(data.decode('utf-8')).get('result')
    except Exception:
        return None


def dig(value, *keys):
    for k in keys:
        if not isinstance(value, dict) or k not in value:
            return None
        value = value[k]
    return value


REST = ('standby', 'complete', 'cancelled', 'error')


def printing():
    """Why it is not certain that no print runs, or None if it is."""
    state = dig(moonraker('/printer/info'), 'state')
    if state in ('error', 'shutdown'):
        return None                     # Klipper has stopped: nothing prints
    if state is None:
        return "Moonraker does not answer, so I cannot see whether a print " \
            "is running"
    if state != 'ready':
        return "Klipper is still starting"
    s = dig(moonraker('/printer/objects/query?print_stats=state'
                      '&virtual_sdcard=is_active'), 'status')
    if dig(s, 'print_stats', 'state') in ('printing', 'paused') \
            or dig(s, 'virtual_sdcard', 'is_active') is True:
        return "a print is running or paused"
    if dig(s, 'print_stats', 'state') not in REST \
            or dig(s, 'virtual_sdcard', 'is_active') is not False:
        return "I cannot see whether a print is running"
    return None


def live(without=()):
    """What Klipper itself says: the settings it really uses, and which
    board answers with which firmware. A value is taken only if section and
    option stand in Sovol's files, in Wingman's or in GroundCrew.cfg. Of
    everything else only the names are taken."""
    info = moonraker('/printer/info')
    out = {'state': dig(info, 'state'),
           'version': dig(info, 'software_version'), 'config': None, 'others': None, 'save_pending': None,
           'boards': {}}
    if out['state'] != 'ready':
        return out
    names = dig(moonraker('/printer/objects/list'), 'objects') or []
    config = dig(moonraker('/printer/objects/query?configfile=config'),
                 'status', 'configfile', 'config')
    if isinstance(config, dict):
        out['config'], out['others'] = {}, {}
        for s, options in config.items():
            if s in without:
                continue
            covered = DATA['covered'].get(s)
            options = options if isinstance(options, dict) else {}
            if covered is not None:
                out['config'][s] = {o: str(v) for o, v in options.items()
                                    if o in covered}
            other = sorted(o for o in options if o not in (covered or ()))
            if covered is None or other:
                out['others'][s] = other
    out['save_pending'] = dig(
        moonraker('/printer/objects/query?configfile=save_config_pending'),
        'status', 'configfile', 'save_config_pending')
    for n in names:
        if isinstance(n, str) and re.match(r'^mcu( \w{1,40})?$', n):
            s = dig(moonraker('/printer/objects/query?%s=mcu_version,'
                              'mcu_build_versions,mcu_constants'
                              % n.replace(' ', '%20')), 'status', n) or {}
            out['boards'][n] = {'version': s.get('mcu_version'),
                                'build': s.get('mcu_build_versions'),
                                'chip': dig(s, 'mcu_constants', 'MCU')}
    return out


# ----------------------------------------------------------------------
# Reading the settings
# ----------------------------------------------------------------------
INCLUDE = re.compile(r'^\[include\s+([^\]]+)\]')


def includes(text):
    """The include lines of a file. Klipper cuts a comment off first."""
    out = []
    for line in text.split('\n'):
        m = INCLUDE.match(line.split('#', 1)[0].strip())
        if m:
            out.append(m.group(1).strip())
    return out


def collect(clean=None):
    """printer.cfg, those of Sovol's files that it includes, and Sovol's four
    beside it. The include lines are not trusted: a name that is not in KNOWN
    is reported and stays unread. What such a file sets in Sovol's sections
    still shows in Klipper's own answer, see live(). clean(name, bytes) may
    take out what Black Box put in itself."""
    files, refused, total, named = [], [], [0], set()
    seen = {}

    def refuse(name, source, why):
        if name in named:
            return
        if len(refused) >= MAX_NAMES:
            raise Stop("there are more than %d include lines that lead to "
                       "unknown files" % MAX_NAMES)
        named.add(name)
        refused.append({'name': name, 'from': source, 'why': why})

    def take(name, source, chain):
        if name in chain:
            return refuse(name, source, 'includes itself')
        if name in seen:
            seen[name]['times'] += 1
            return
        if len(chain) >= MAX_DEPTH or len(files) >= MAX_FILES:
            return refuse(name, source, 'is one include too many')
        try:
            data = settings_file(name)
        except NotOpened as e:
            return refuse(name, source, str(e))
        data = clean(name, data) if clean else data
        total[0] += len(data)
        if total[0] > MAX_TOTAL:
            raise Stop("the settings files are larger than %d MB together"
                       % (MAX_TOTAL >> 20))
        entry = {'name': name, 'size': len(data), 'sha256': sha256(data),
                 'from': source, 'times': 1, 'text': None}
        seen[name] = entry
        files.append(entry)
        try:
            entry['text'] = data.decode('utf-8')
        except UnicodeDecodeError:
            return refuse(name, source, 'is not plain text (UTF-8)')
        for inc in includes(entry['text']):
            take(inc, name, chain + (name,))

    if not os.path.lexists(CONFIG + '/printer.cfg'):
        raise Stop("there is no printer.cfg in %s" % rel(CONFIG))
    take('printer.cfg', None, ())
    if 'printer.cfg' not in seen:
        raise Stop("printer.cfg %s" % refused[0]['why'])
    used = len(files)
    for name in BESIDE:
        if name not in seen and os.path.lexists(os.path.join(CONFIG, name)):
            take(name, None, ())
    for f in files[used:]:
        f['times'] = 0                  # there, but not included
    return files, refused


def other_files(without=()):
    """Names and sizes in the config folder. Nothing is opened."""
    out = []
    names = sorted(os.listdir(CONFIG))
    if len(names) > MAX_NAMES:
        raise Stop("there are more than %d files in the config folder. Move "
                   "what does not belong there somewhere else" % MAX_NAMES)
    for n in names:
        if n in without:
            continue
        st = os.lstat(os.path.join(CONFIG, n))
        out.append({'name': n, 'size': st.st_size,
                    'kind': 'folder' if stat.S_ISDIR(st.st_mode) else 'link'
                    if stat.S_ISLNK(st.st_mode) else 'file'})
    return out


def sovol_version():
    try:
        raw = open_checked(VERSION_FILE, 64 << 10).decode('utf-8', 'replace')
    except NotOpened as e:
        return {'version': None, 'problem': str(e)}
    # Every line that sets a version counts, whatever stands behind it. Only
    # if there is exactly one, and it is nothing but a number, is it known
    m = re.findall(r'(?im)^[ \t]*version[ \t]*[=:]([^\n]*)$', raw)
    v = m[0].strip() if len(m) == 1 else ''
    return {'version': v if re.match(r'^[0-9]+(\.[0-9]+)+$', v) else None}


def klipper_files():
    """SHA-256 of Klipper's own Python files: is this Sovol's software?"""
    out = {}
    for base, dirs, names in os.walk(KLIPPY):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__')
        for n in sorted(names):
            if n.endswith('.py'):
                if len(out) >= MAX_NAMES:
                    raise Stop("there are more than %d files in Klipper's "
                               "folder" % MAX_NAMES)
                p = os.path.join(base, n)
                try:
                    out[os.path.relpath(p, KLIPPY)] = sha256(
                        open_checked(p, MAX_FILE))
                except NotOpened as e:
                    out[os.path.relpath(p, KLIPPY)] = str(e)
    return out


# ----------------------------------------------------------------------
# The help file: built from allowed fields, never by cleaning
# ----------------------------------------------------------------------
NUMBERS = re.compile(r'^[-+]?\d{1,5}(\.\d{1,6})?'
                     r'(\s*,\s*[-+]?\d{1,5}(\.\d{1,6})?){0,11}$')
WORDS = ('true', 'false', 'yes', 'no', 'on', 'off')

# Messages of klippy.log that help. Only these are counted, and only the
# numbers in brackets are taken along. No line of the log is copied.
N = r'([-+]?\d{1,4}(?:\.\d{1,3})?)'
LOG = (
    ('Klipper started', r'^Start printer at '),
    ('Klipper ready', r'^Klipper state: Ready|printer_state.*ready'),
    ('Shutdown', r'^Transition to shutdown state'),
    ('Shutdown: timer too close', r'shutdown: Timer too close'),
    ('Shutdown: lost communication', r'Lost communication with MCU'),
    ('Shutdown: heater not heating as expected',
     r'not heating at expected rate'),
    ('Shutdown: temperature out of range', r'ADC out of range'),
    ('Shutdown: emergency stop', r'Command request|Shutdown due to webhooks'),
    ('Config error', r'^Config error'),
    ('Python error', r'^Traceback \(most recent call last\)'),
    ('Eddy sensor error', r'Eddy current sensor error|probe_eddy_current sensor'),
    ('Print start stopped', r'Print start stopped'),
    ('Wrong printer', r'WRONG PRINTER'),
    ('Heat-up done, min', r'^Heat-up done in %s min' % N),
    ('Heat soak done, min', r'^Heat soak done in %s min' % N),
    ('Touch check changed, um', r'^Touch check \d+: the gap changed %s um' % N),
    ('Zero check spread, um',
     r'^Zero check after the mesh .* within %s um' % N),
    ('Z offset, mm', r'^Z offset %s mm: saved babystep' % N),
    ('Prime blob laid, bed mm', r'^Prime blob at .*\(bed there %s mm' % N),
    ('Prime blob skipped', r'Prime blob skipped'),
)


def parse_loose(text):
    """Sections and options for the counts, or None. Not the engine."""
    fc = configparser.RawConfigParser(strict=False, allow_no_value=True,
                                      inline_comment_prefixes=('#', ';'))
    try:
        fc.read_string(re.sub(r'(?m)^#\*# ?', '', text))
    except configparser.Error:
        return None
    return fc


def help_value(section, option, value, stock):
    """What may be shown of one stock setting; None if it is Sovol's."""
    value = ' '.join(value.split())
    if option in ('gcode', 'canbus_uuid'):
        # DATA has only a fingerprint of these two
        if 'text ' + sha256(value.encode('utf-8'))[:16] == stock:
            return None
        return 'changed' if option == 'gcode' else 'different'
    if value == stock:
        return None
    # Only where Sovol's own value is of the same kind: a number for a number
    if value.lower() in WORDS and stock.lower() in WORDS:
        return value.lower()
    if (NUMBERS.match(value) and NUMBERS.match(stock)
            and value.count(',') == stock.count(',')
            and all(abs(float(a)) <= 10. * max(1., abs(float(b)))
                    for a, b in zip(value.split(','), stock.split(',')))):
        return value
    return 'changed'


def log_counts():
    path = LOGS + '/klippy.log'
    out = {name: {'count': 0} for name, _ in LOG}
    rules = [(name, re.compile(pat)) for name, pat in LOG]
    try:
        with open_regular(path) as f:
            size = os.fstat(f.fileno()).st_size
            f.seek(max(0, size - MAX_TOTAL))
            lines = f.read(MAX_TOTAL).decode('utf-8', 'replace').split('\n')
    except (OSError, NotOpened):
        return None
    for line in lines:
        if len(line) > 2000:
            continue
        for name, pat in rules:
            m = pat.search(line)
            if m:
                out[name]['count'] += 1
                if m.groups():
                    out[name]['last'] = m.group(1)
                break
    return {k: v for k, v in out.items() if v['count']}


def help_file(box):
    stock = DATA['config']
    settings, not_stock = {}, {'sections': 0, 'options': 0, 'macros': 0}
    gone = 0
    for name in sorted(stock):
        entry = next((f for f in box['files'] if f['name'] == name), None)
        info = {'there': entry is not None}
        settings[name] = info
        if entry is None or entry['text'] is None:
            continue
        info['used'] = entry['times'] > 0
        info['same as Sovol'] = entry['sha256'] == DATA['config_sha256'][name]
        if info['same as Sovol'] or name == 'mainsail.cfg':
            continue
        fc = parse_loose(entry['text'])
        info['readable'] = fc is not None
        if fc is None:
            continue
        info['settings'] = out = {}
        for sec in fc.sections():
            if sec.startswith('include '):
                continue
            if sec not in stock[name]:
                if sec.startswith('gcode_macro '):
                    not_stock['macros'] += 1
                else:
                    not_stock['sections'] += 1
                continue
            for opt in fc.options(sec):
                if opt not in stock[name][sec]:
                    not_stock['options'] += 1
                    continue
                shown = help_value(sec, opt, fc.get(sec, opt) or '',
                                   stock[name][sec][opt])
                if shown is not None:
                    out.setdefault(sec, {})[opt] = shown
        for sec in stock[name]:
            gone += not fc.has_section(sec)
    known = DATA['klipper']
    differ = sorted(n for n in known if box['klipper'].get(n) != known[n])
    # Only the one release that we know; any other text stays here
    version = box['sovol_version']['version']
    version = ('unknown' if version is None else version if version
               == DATA['sovol_version'] else 'other')
    boards = {}
    for role in ('mcu', 'mcu extra_mcu', 'mcu buffer_mcu', 'mcu hot_mcu'):
        b = box['live']['boards'].get(role)
        if b:
            boards[role] = "Sovol's 2.1.9 firmware" if [
                b['version'], b['chip']] == DATA['boards'].get(role) \
                else 'other firmware'
    return {
        'format': 'wingman-help', 'format_version': FORMAT,
        'tool_version': TOOL_VERSION, 'created': box['created'],
        'sovol_version': version, 'klipper state': box['live']['state'] if box['live']['state'] in (
            'ready', 'startup', 'error', 'shutdown') else None,
        "Klipper version": "Sovol's 2.1.9" if box['live']['version']
        == DATA['klipper_version'] else 'other or no answer',
        "Klipper files that are not Sovol's 2.1.9": differ,
        'Klipper files that Sovol does not have': len(
            [n for n in box['klipper'] if n not in known]),
        'boards': boards, 'settings files': settings,
        'not from Sovol': not_stock, 'Sovol sections missing': gone,
        'files not opened': len(box['refused']),
        'log': log_counts()}


# ----------------------------------------------------------------------
# Black Box
# ----------------------------------------------------------------------
def wrap(payload, first):
    """One file with its own checksum, which finds damage and nothing more.
    The payload is a string, so that the page checks exactly these bytes."""
    text = json.dumps(payload, sort_keys=True)
    return json.dumps({'about': first, 'wingman': payload['format'],
                       'format_version': FORMAT,
                       'sha256': sha256(text.encode('ascii')),
                       'payload': text}).encode('ascii')


def backup(files, stamp, kind='backup-'):
    """A dated copy of the settings files, where Mainsail can reach it."""
    folder = own_folder(kind + stamp)
    for f in files:
        data = settings_file(f['name'])
        if sha256(data) != f['sha256']:
            raise Stop("%s changed while it was being read. Run it again"
                       % f['name'])
        path = os.path.join(folder, f['name'])
        write_new(path, data)
        if sha256(open_checked(path, MAX_FILE)) != f['sha256']:
            raise Stop("the copy of %s is not the same as the original"
                       % f['name'])
    return folder


ABOUT = ('PRIVATE: settings, calibration and board IDs of one printer. For '
         'the Ground Crew page only. Do not post it.')


def make_box(clean=None, files_out=(), sections_out=()):
    """Everything that Ground Crew needs. The help file lies in it too."""
    why = printing()
    if why:
        raise Stop(why + ". Black Box waits for a printer at rest. Nothing "
                   "was written")
    created = datetime.datetime.now(datetime.timezone.utc)
    files, refused = collect(clean)
    box = {'format': 'wingman-blackbox', 'format_version': FORMAT,
           'tool_version': TOOL_VERSION,
           'created': created.strftime('%Y-%m-%dT%H:%M:%SZ'),
           'sovol_version': sovol_version(), 'files': files,
           'refused': refused, 'other_files': other_files(files_out),
           'klipper': klipper_files(), 'live': live(sections_out)}
    why = printing()                    # did one start in the meantime?
    if why:
        raise Stop(why + ". Nothing was written")
    box['help'] = help_file(box)
    return box


def blackbox():
    box = make_box()
    files, refused, version = (box[k] for k in (
        'files', 'refused', 'sovol_version'))
    own_folder()
    stamp = fresh_stamp('copy-%s', 'blackbox-PRIVATE-%s.json',
                        'blackbox-help-%s.json')
    backup(files, stamp, 'copy-')
    name = 'blackbox-PRIVATE-%s.json' % stamp
    write_new(os.path.join(OUT, name), wrap(box, ABOUT))
    say("Black Box: %d settings files, Sovol software %s."
        % (len(files), version['version'] or 'version not readable'))
    for r in refused[:20]:
        say("  Not opened: %s %s." % (r['name'][:200], r['why']))
    if len(refused) > 20:
        say("  ... and %d more. All names are in the private file."
            % (len(refused) - 20))
    say("For Ground Crew (private): Machine, Root config, folder groundcrew: "
        "%s" % name)
    help_name = 'blackbox-help-%s.json' % stamp
    write_new(os.path.join(OUT, help_name), json.dumps(
        box['help'], indent=1).encode('ascii'))
    say("To ask for help: %s. It holds no names, IDs, network data or text of "
        "yours. Read it before you post it." % help_name)
    say("A copy of your settings is in groundcrew/copy-%s." % stamp)
    say("Nothing else on the printer was changed.")


def status():
    say("Ground Crew %s, Sovol software %s" % (
        TOOL_VERSION, sovol_version()['version'] or 'not readable'))
    say(printing() or "The printer is at rest.")


COMMANDS = {'blackbox': blackbox, 'status': status}


# @@INCLUDE@@


def main(argv):
    if len(argv) == 4 and argv[1] == 'watch' and 'install' in COMMANDS:
        watch(argv[2])                  # argv[3]: the lock, kept open
        return 0
    if len(argv) != 2 or argv[1] not in COMMANDS:
        say("Use: python3 groundcrew.py " + " | ".join(sorted(COMMANDS)))
        return 2
    if os.geteuid() == 0 and not ROOT:
        # Files that belong to root could not be changed from Mainsail
        say("STOPPED: run it without sudo, as the user sovol.")
        return 1
    try:
        COMMANDS[argv[1]]()
        return 0
    except Stop as e:
        say("STOPPED: %s." % str(e).rstrip('.'))
    except NotOpened as e:
        say("STOPPED: a file changed while it was being read (%s)." % e)
    except OSError as e:
        say("STOPPED: %s: %s." % (rel(str(e.filename or 'a file')),
                                  e.strerror or e))
    return 1


if __name__ == '__main__':
    code = main(sys.argv)
    if not sys.stdout.isatty():
        time.sleep(.3)                  # let Klipper read the last lines
    sys.exit(code)
