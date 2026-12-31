# ----------------------------------------------------------------------
# Install and Return to Base
#
# Every Wingman file has a new name and does nothing until printer.cfg names
# it. So there is one moment that counts: the exchange of two files.
#
# Klipper is restarted only if it runs and the printer is at rest, or right
# after our own restart failed and Klipper still reports just that. In every
# other case files are put back, and the owner restarts.
# ----------------------------------------------------------------------
RULES, BASE = DATA.get('rules'), DATA.get('base')
RELEASE = DATA.get('release') or {}      # name: folder and SHA-256
EXTRAS = KLIPPY + '/extras'
ROOT_CFG = CONFIG + '/printer.cfg'
BESIDE_CFG = CONFIG + '/printer.cfg.groundcrew'
REQUEST = CONFIG + '/groundcrew-install.json'
JOURNAL = OUT + '/journal.jsonl'
RESULT = OUT + '/last-result.txt'
STATE_FILE = CONFIG + '/sv08max_state.json'
MARK = 'canbus_uuid: REPLACE_WITH_YOURS'
WAIT_READY, WAIT_START, POLL = 90., 180., 1.
FREE = 50 << 20
COLD = 50.
DONE = ('tidied', 'returned')          # nothing of ours is in use after these
STEPS = DONE + ('prepared', 'switching', 'switched', 'confirmed',
                'rolling_back', 'returning')
HELPER = [sys.executable, '-I', os.path.abspath(__file__), 'watch']


class Undone(Stop):
    """Stopped at the last moment; everything is as it was."""


class NotBack(Stop):
    """printer.cfg could not be put back. Nothing more may be touched."""


# ---- files
def swap_root():
    exchange(BESIDE_CFG, ROOT_CFG)
    flush_folder(CONFIG)


def hash_of(path, limit=MAX_FILE):
    """SHA-256 of a regular file, or None if it is not there or not one."""
    try:
        return sha256(open_checked(path, limit))
    except NotOpened:
        return None


def drop_file(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    flush_folder(os.path.dirname(path))


def drop_parts(path):
    """Half-written files of ours that a power cut left behind."""
    folder, name = os.path.split(path)
    for n in os.listdir(folder):
        if re.match('^' + re.escape(name) + r'\.[0-9a-f]{8}\.part$', n):
            drop_file(folder + '/' + n)


def beside(data, mode):
    """printer.cfg.groundcrew with this content, written and read back."""
    drop_parts(BESIDE_CFG)
    drop_file(BESIDE_CFG)
    write_new(BESIDE_CFG, data, mode)
    if hash_of(BESIDE_CFG) != sha256(data):
        raise Stop("printer.cfg could not be written correctly")


@contextlib.contextmanager
def lock():
    """One at a time. The helper takes the open lock over."""
    own_folder()
    fd = os.open(OUT + '/lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Stop("Ground Crew is already working. Wait until it is done")
        yield fd
    finally:
        os.close(fd)


# ---- the journal: one line for each step, flushed before the next one
def journal(step, tid, **more):
    line = json.dumps(dict(more, step=step, id=tid), sort_keys=True)
    fd = os.open(JOURNAL, os.O_RDWR | os.O_CREAT | os.O_APPEND
                 | os.O_NOFOLLOW, 0o600)
    try:
        size = os.fstat(fd).st_size
        cut = size and os.pread(fd, 1, size - 1) != b'\n'
        # A line that a power cut left unfinished is closed off first
        os.write(fd, ('\n' if cut else '').encode() + line.encode() + b'\n')
        os.fsync(fd)
    finally:
        os.close(fd)
    flush_folder(OUT)


def last_step():
    """The last whole line, and whether the end of the file is damaged."""
    try:
        lines = open_checked(JOURNAL, MAX_TOTAL).decode('utf-8', 'replace') \
            .split('\n')
    except NotOpened:
        return None, False
    broken = bool(lines[-1])
    for line in reversed(lines):
        try:
            v = json.loads(line)
            if isinstance(v, dict) and v.get('step') in STEPS \
                    and isinstance(v.get('id'), str) \
                    and re.match(r'^\d{8}-\d{6}(-\d)?$', v['id']):
                return v, broken
        except ValueError:
            pass
        broken = broken or bool(line)
    return None, broken


def lost_backup():
    """The newest backup folder, if there are Wingman files as well. Without
    a journal that is an installation whose record is gone. None: there is
    no backup, or none of our files is in place."""
    try:
        names = sorted(n for n in os.listdir(OUT) if n.startswith('backup-'))
    except OSError:
        return None
    if names and any(os.path.lexists(p) for p in
                     [BESIDE_CFG] + [place(n) for n in RELEASE]):
        return names[-1]
    return None


def folder_of(tid):
    return OUT + '/backup-' + tid


def read_manifest(tid):
    """What was there before the install. Checked by its own checksum."""
    try:
        w = json.loads(open_checked(folder_of(tid) + '/manifest.json',
                                    MAX_FILE).decode('utf-8'))
        if sha256(w['payload'].encode('ascii')) == w['sha256']:
            return json.loads(w['payload'])
    except (NotOpened, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


# ---- the printer's state
def post(path):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(urllib.request.Request(
                MOONRAKER + path, data=b'', method='POST'), timeout=10.) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def klipper_state():
    """'ready', 'startup', 'error', 'shutdown'; None: Moonraker is silent or
    cannot reach Klipper."""
    return dig(moonraker('/printer/info'), 'state')


def reading_ok(v):
    """A real, finite number. False, NaN and null are no readings."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) \
        and abs(v) < 1e6                # NaN is not smaller than anything


HEATER = re.compile(r'^(extruder\d*|heater_bed|heater_generic .+)$')


def heaters_of(settings):
    return sorted(s for s in settings if HEATER.match(s))


def not_at_rest(man=None):
    """Why the printer is not at rest, or None. Asked just before a change.
    man: the heaters that must be there are known from the installation, with
    the old settings and with Wingman. No answer can make that list shorter.
    """
    state = klipper_state()
    if state != 'ready':
        return ("Moonraker does not answer" if state is None
                else "Klipper is not ready (%s)" % state)
    if dig(moonraker('/printer/objects/query?configfile=save_config_pending'),
           'status', 'configfile', 'save_config_pending') is not False:
        return ("a calibration is not saved yet, or Klipper does not say. "
                "Type SAVE_CONFIG, or restart to drop it")
    names = dig(moonraker('/printer/objects/query?heaters'), 'status',
                'heaters', 'available_heaters')
    used = dig(moonraker('/printer/objects/query?configfile=config'),
               'status', 'configfile', 'config')
    if not isinstance(names, list) or not isinstance(used, dict) \
            or not all(isinstance(n, str) and n for n in names):
        return "the heaters could not be read"
    need = set(heaters_of(used)) | {'extruder', 'heater_bed'}
    if man:
        runs = wingman_runs()
        if runs is None:
            return "Klipper does not say whether Wingman is loaded"
        need |= set(man['heaters']['new' if runs else 'old'])
    if not need <= set(names) <= set(used):
        return "not all heaters could be read"
    query = '&'.join(urllib.parse.quote(str(n)) + '=temperature,target'
                     for n in names)
    s = dig(moonraker('/printer/objects/query?print_stats&virtual_sdcard'
                      '=is_active&' + query), 'status')
    printing = dig(s, 'print_stats', 'state')
    if printing not in ('standby', 'complete', 'cancelled', 'error'):
        return "a print is running or paused"
    if dig(s, 'virtual_sdcard', 'is_active') is not False:
        return "a print file is active"
    for n in names:
        target, t = dig(s, n, 'target'), dig(s, n, 'temperature')
        low, high = (number(v) if isinstance(v, str) else None for v in (
            dig(used, n, 'min_temp'), dig(used, n, 'max_temp')))
        if not reading_ok(target) or not reading_ok(t) or low is None \
                or high is None or not low <= t <= high:
            return "%s gives no proper reading" % n
        if target != 0:
            return "%s is on. Switch all heaters off" % n
    if not dig(s, 'extruder', 'temperature') < COLD:
        return "the nozzle is not below %d C yet" % COLD
    if 'sv08max_chamber' in used or 'heater_generic chamber_outlet' in need:
        # After chamber heat the duct fans run on until the heater has cooled
        # down. A restart would stop them, so its own word counts, not a
        # temperature: then no hot summer day locks anybody out
        c = dig(moonraker('/printer/objects/query?sv08max_chamber='
                          'fans_on,heated'), 'status', 'sv08max_chamber')
        on = [dig(c, n) for n in ('fans_on', 'heated')]
        if any(v is True for v in on):
            return ("the chamber heater is still cooling down. Its fans stop "
                    "by themselves when it is done")
        if not all(v is False for v in on):
            return "the chamber control gives no proper answer"
    return None


def gather():
    """The same facts as in a Black Box file, taken now."""
    files, refused = collect()
    return {'sovol_version': sovol_version(), 'files': files,
            'refused': refused, 'other_files': other_files(),
            'klipper': klipper_files(), 'live': live()}


def tree_facts(old_text, names=None):
    """Hashes of Klipper and of the files that a printer.cfg uses."""
    names = chain(old_text)[0] if names is None else names
    return {'sovol_version': sovol_version()['version'],
            'klipper': {n: h for n, h in klipper_files().items()
                        if n in BASE['klipper']},
            'used': {n: file_hash(n) for n in names}}


def file_hash(name):
    try:
        return sha256(settings_file(name))
    except NotOpened:
        return None


def chain(text):
    """The include names of a printer.cfg, nested ones too: known names,
    and what is not one of them."""
    found, strange = [], []

    def walk(t, depth):
        for n in includes(t):
            if n not in KNOWN or n == 'printer.cfg' or depth > MAX_DEPTH:
                strange.append(n)
            elif n not in found:
                found.append(n)
                try:
                    walk(settings_file(n).decode('utf-8', 'replace'),
                         depth + 1)
                except NotOpened:
                    strange.append(n)
    walk(text, 0)
    return found, strange


# ---- what the next start of Klipper reads
def bytes_of(name):
    """One file by its plain name, Sovol's or ours. None: it is not there."""
    try:
        if name in KNOWN:
            return settings_file(name)
        if name in RELEASE:
            return open_checked(place(name), MAX_FILE)
    except NotOpened:
        pass
    return None


def tree_of(text, checked):
    """{name: SHA-256} of every file that a printer.cfg pulls in, nested ones
    too. checked: {name: (SHA-256, text)} of what was looked at."""
    out = {}

    def walk(t):
        for n in includes(t):
            if n not in checked:
                raise Stop("the include line [include %s] leads to a file "
                           "that was not checked" % n)
            if n not in out:
                out[n] = checked[n][0]
                walk(checked[n][1])
    walk(text)
    return out


def software_changed(man):
    then, now = man['before'], tree_facts(None, ())
    if now['sovol_version'] != then['sovol_version']:
        return "Sovol's software is now %s, it was %s" % (
            now['sovol_version'], then['sovol_version'])
    for n in sorted(then['klipper']):
        if now['klipper'].get(n) != then['klipper'][n]:
            return "Klipper's file %s was changed" % n
    return ''


def read_as_checked(man, root, tree):
    """Everything that the next start reads, each file read once: (texts by
    name, None) if every byte is the one that was checked, else (None, words
    for the first that is not). root None: without printer.cfg."""
    texts = {}
    for n, h in ([('printer.cfg', root)] if root else []) \
            + sorted(tree.items()):
        data = bytes_of(n)
        if data is None or sha256(data) != h:
            return None, "%s %s" % (n, "is missing" if data is None else
                                    "was changed after it was checked")
        texts[n] = data.decode('utf-8', 'replace')
    why = software_changed(man)
    return (None, why) if why else (texts, None)


def old_tree(man):
    return man['old'], man['before']['used']


# ---- the install file
def read_request():
    # A browser adds a number to a second download: "... (1).json". Then the
    # old file would be used, or none would be found
    more = sorted(n for n in os.listdir(CONFIG) if re.match(
        r'(?i)^groundcrew-install.*\.json$', n)
        and n != os.path.basename(REQUEST))
    if more:
        raise Stop("there is another install file: %s. Your browser adds a "
                   "number when you download it again. In Mainsail delete "
                   "every groundcrew-install file, download it once more "
                   "from the Ground Crew page, and upload it as exactly "
                   "groundcrew-install.json" % ', '.join(more[:3]))
    try:
        w = json.loads(open_checked(REQUEST, MAX_TOTAL).decode('utf-8'))
    except NotOpened as e:
        raise Stop("groundcrew-install.json %s. Upload it to the config "
                   "folder" % ('is not there' if 'no such' in str(e) else e))
    except ValueError:
        raise Stop("groundcrew-install.json is damaged. Upload it again")
    try:
        if w['wingman'] != 'wingman-install' or w['format_version'] != FORMAT:
            raise Stop("this is not an install file of this version")
        if sha256(w['payload'].encode('utf-8')) != w['sha256']:
            raise Stop("groundcrew-install.json is damaged. Upload it again")
        r = json.loads(w['payload'])
        s = r['setup']
        ok = (set(r) == {'format', 'format_version', 'tool_version',
                         'wingman', 'blackbox', 'setup', 'printer_cfg',
                         'files'}
              and r['format'] == 'wingman-install'
              and set(s) == {'buffer', 'heater', 'original'}
              and s['buffer'] in ('bypassed', 'connected')
              and isinstance(s['heater'], bool) and s['original'] is True
              and isinstance(r['printer_cfg'], str)
              and isinstance(r['files'], dict)
              and all(isinstance(t, str) for t in r['files'].values()))
    except (KeyError, TypeError, AttributeError, ValueError):
        ok = False
    if not ok:
        raise Stop("groundcrew-install.json is not complete")
    if (r['tool_version'], r['wingman']) != (TOOL_VERSION, BASE['wingman']):
        raise Stop("the install file was made by another version of Ground "
                   "Crew. Use the page and groundcrew.py from one download")
    return r


def files_of(setup):
    """The released files of this set-up."""
    skip = {'SV08Max_Macros.cfg' if setup['buffer'] == 'connected'
            else 'SV08Max_Macros_Stock.cfg'}
    if not setup['heater']:
        skip |= {'SV08Max_Chamber.cfg', 'sv08max_chamber.py'}
    return sorted(n for n in RELEASE if n not in skip)


def place(name):
    return (EXTRAS if RELEASE[name]['folder'] == 'extras'
            else CONFIG) + '/' + name


def new_files(request, heater_id):
    """The bytes to install. Only what is on our own list, unchanged."""
    want = files_of(request['setup'])
    if sorted(request['files']) != want:
        raise Stop("the install file does not have the files of this set-up")
    out = {}
    for n in want:
        data = request['files'][n].encode('utf-8')
        if sha256(data) != RELEASE[n]['sha256']:
            raise Stop("%s in the install file is not the released one" % n)
        if n == 'SV08Max_Chamber.cfg':
            data = data.replace(MARK.encode(), b'canbus_uuid: '
                                + heater_id.encode())
        out[n] = data
    return out


# ---- leftovers of a step that was interrupted before the exchange
def put_aside(path, folder, name):
    """Move a file that is not as we wrote it to the owner's copies. True if
    it is gone from its place."""
    for k in range(1, 10):
        to = '%s/changed%s-%s' % (folder, '' if k == 1 else '-%d' % k, name)
        if not os.path.lexists(to):
            try:
                os.rename(path, to)
            except OSError:
                return False
            flush_folder(folder)
            flush_folder(os.path.dirname(path))
            return True
    return False


# ---- the badge in Mainsail: logo and version next to the printer's name
# Mainsail loads .theme/custom.css from the config folder for an owner's own
# styles. Ours is one block in it, always the same bytes, and only by these it
# is found. A version that leaves its place there goes to this installation's
# backup folder in one step, is looked at afterwards, and stays there. So one
# that somebody saves in that very moment is found, and comes back.
THEME = CONFIG + '/.theme'
THEME_CSS = THEME + '/custom.css'
BADGE = (DATA.get('badge') or '').encode('utf-8')
BADGE_MARK = b'Wingman badge'


def styles():
    """(bytes, rights) of custom.css, (None, None) if there is none. Stop: it
    is there, and it is not one to change."""
    try:
        os.close(open_folder(THEME))
    except FileNotFoundError:
        return None, None
    except OSError as e:
        raise Stop(".theme " + (
            "is a link or not a folder" if e.errno in (
                errno.ELOOP, errno.ENOTDIR) else "cannot be opened"))
    if not os.path.lexists(THEME_CSS):
        return None, None
    try:
        data = open_checked(THEME_CSS, MAX_FILE)
    except NotOpened as e:
        raise Stop(".theme/custom.css %s" % e)
    mode = stat.S_IMODE(os.stat(THEME_CSS).st_mode)
    if not mode & stat.S_IWUSR:
        raise Stop(".theme/custom.css is write-protected")
    return data, mode


def beside_styles(folder):
    """A free name for one version of custom.css in the backup folder."""
    k = 1
    while os.path.lexists('%s/custom.css-%d' % (folder, k)):
        k += 1
    return '%s/custom.css-%d' % (folder, k)


def busy_styles(folder):
    return (".theme/custom.css is being changed by somebody. The versions "
            "from this moment are in %s, custom.css-1 and on"
            % folder[len(CONFIG) + 1:])


def rights(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def swap_styles(data, mode, new, folder):
    """new takes the place of data. False: somebody saved the file or changed
    its rights in this moment, then the newest version is back in its place.
    Whatever is in the backup folder afterwards stays there, used or not: it
    can be the only copy of what somebody just saved."""
    aside = beside_styles(folder)
    write_new(aside, new, mode)
    try:
        exchange(aside, THEME_CSS)
        there, out = sha256(new), hash_of(aside)
        if out == sha256(data) and rights(aside) == mode:
            return True
        for _ in range(20):                 # out is newer than what is there
            exchange(aside, THEME_CSS)
            before, there, out = there, out, hash_of(aside)
            if out == before:
                break
        return False
    except FileNotFoundError:               # taken away in this moment
        return False
    finally:
        flush_folder(THEME)
        flush_folder(folder)


def put_badge(tid):
    """Wingman runs: the badge goes behind the owner's own styles. Stop with
    the reason if it cannot be done without a risk for them."""
    folder = folder_of(tid)
    for _ in range(3):
        data, mode = styles()
        if BADGE_MARK in (data or b''):
            raise Stop("an older badge is still in .theme/custom.css")
        if len((data or b'') + BADGE) > MAX_FILE:
            raise Stop(".theme/custom.css is too large")
        note = folder + '/badge.json'       # first, for the way back
        if not os.path.lexists(note):
            write_new(note, json.dumps({
                'folder': os.path.lexists(THEME),
                'file': data is not None}).encode('ascii'))
        if data is not None:
            if swap_styles(data, mode, data + BADGE, folder):
                return
            continue
        if not os.path.lexists(THEME):
            os.mkdir(THEME, 0o755)
            flush_folder(CONFIG)
        new = beside_styles(folder)
        write_new(new, BADGE, 0o644)
        try:
            os.link(new, THEME_CSS)         # never over one that appears now
            flush_folder(THEME)
            return
        except FileExistsError:
            pass
        finally:
            drop_file(new)
    raise Stop(busy_styles(folder))


def take_badge(tid):
    """The badge goes, an owner's own styles stay byte for byte. Stop with
    the reason if it is still there."""
    folder = folder_of(tid)
    if not os.path.lexists(folder + '/badge.json'):
        return                              # it was never put in
    try:
        was = json.loads(open_checked(folder + '/badge.json', 1 << 10)
                         .decode('ascii'))
        file_, folder_ = was['file'] is True, was['folder'] is True
    except (NotOpened, ValueError, KeyError, TypeError):
        file_ = folder_ = True              # then nothing is taken away
    for _ in range(3):
        data, mode = styles()
        if BADGE_MARK not in (data or b''):
            break
        rest = data.replace(BADGE, b'')
        if data.count(BADGE) != 1 or BADGE_MARK in rest:
            raise Stop("it was changed, so it was left alone")
        if rest or file_:
            if swap_styles(data, mode, rest, folder):
                break
            continue
        aside = beside_styles(folder)
        try:
            os.rename(THEME_CSS, aside)
        except FileNotFoundError:
            continue
        flush_folder(folder)
        flush_folder(THEME)
        if hash_of(aside) == sha256(data) and rights(aside) == mode:
            break                           # nothing but our bytes. It stays
        with contextlib.suppress(FileExistsError):      # saved in this moment
            os.link(aside, THEME_CSS)
            flush_folder(THEME)
    else:
        raise Stop(busy_styles(folder))
    if not folder_:
        with contextlib.suppress(OSError):              # only if it is empty
            os.rmdir(THEME)
            flush_folder(CONFIG)


def tidy(tid, man):
    """Take away what we laid down. What is no longer exactly that goes to
    the backup folder. Returns names: (kept there, still in their place), and
    why the badge is still in Mainsail, if it is."""
    kept, left, badge = [], [], ''
    try:
        take_badge(tid)
    except (Stop, OSError) as e:            # a picture: never in the way
        badge = str(e) or type(e).__name__
    names = [(place(n), n, (h,)) for n, h in sorted(man['installed'].items())]
    names.append((BESIDE_CFG, 'printer.cfg', (man['new'], man['old'])))
    for path, n, ours in names:
        drop_parts(path)
        if not os.path.lexists(path):
            continue
        if hash_of(path) in ours:
            drop_file(path)
        elif put_aside(path, folder_of(tid), n):
            kept.append(n)
        else:
            left.append(n)
    cache = EXTRAS + '/__pycache__'
    if os.path.isdir(cache) and not os.path.islink(cache):
        for n in os.listdir(cache):
            if n.split('.')[0] + '.py' in man['installed'] \
                    and n.endswith('.pyc'):
                drop_file(cache + '/' + n)
    return kept, left, badge


def install():
    with lock() as fd:
        step, broken = last_step()
        if step and step['step'] in ('prepared', 'switching'):
            man = read_manifest(step['id'])
            if man and hash_of(ROOT_CFG) == man['old']:
                tidy(step['id'], man)
                journal('tidied', step['id'])
            else:
                raise Stop("an earlier installation was interrupted. Type "
                           "RETURN_TO_BASE in the console first")
        elif step and step['step'] not in DONE:
            raise Stop("Wingman was already installed by Ground Crew. Type "
                       "RETURN_TO_BASE in the console first")
        elif broken:
            raise Stop("the record of an earlier installation is damaged. "
                       "Run groundcrew.py status")
        request = read_request()
        why = not_at_rest()
        if why:
            raise Stop(why)
        v = os.statvfs(CONFIG)
        if v.f_bavail * v.f_frsize < FREE:
            raise Stop("less than 50 MB are free on the printer")
        box = gather()
        if not any(f['name'] == 'GroundCrew.cfg' and f['times']
                   for f in box['files']):
            raise Stop("GroundCrew.cfg is not in use. Upload it, put the line "
                       "[include GroundCrew.cfg] at the top of printer.cfg, "
                       "save and restart. It has the command for the "
                       "way back")
        done = decide(box, request['setup'], RULES, BASE)
        if done['stops']:
            for code, detail in done['stops'][:10]:
                say("  %s: %s" % (code, detail))
            raise Stop("the printer is not ready for Wingman any more. Run "
                       "Black Box again and drop the new file on the Ground Crew "
                       "page: it says what to do")
        new = done['printer_cfg'].encode('utf-8')
        if done['printer_cfg'] != request['printer_cfg']:
            raise Stop("the install file does not fit the settings of this "
                       "printer. They were changed, or it is for another "
                       "printer. Run Black Box again and make a new one")
        files = new_files(request, done['heater_id'])
        for n in files:
            if os.path.lexists(place(n)):
                raise Stop("%s is already there" % rel(place(n)))
        # ---- backup, with everything that is needed to go back
        stamp = fresh_stamp('backup-%s')
        root = next(f for f in box['files'] if f['name'] == 'printer.cfg')
        st = os.stat(ROOT_CFG)
        folder = backup(box['files'], stamp)
        man = {'format': 'wingman-manifest', 'format_version': FORMAT,
               'tool_version': TOOL_VERSION, 'wingman': BASE['wingman'],
               'id': stamp, 'setup': request['setup'], 'old': root['sha256'],
               'old_mode': stat.S_IMODE(st.st_mode), 'new': sha256(new),
               'before': dict(tree_facts(root['text']), root_uid=st.st_uid),
               'includes': sorted(includes(done['printer_cfg'])),
               'installed': {n: sha256(d) for n, d in files.items()}}
        checked = {f['name']: (f['sha256'], f['text']) for f in box['files']}
        checked.update({n: (sha256(d), d.decode('utf-8'))
                        for n, d in files.items()})
        man['tree'] = dict(tree_of(done['printer_cfg'], checked),
                           **man['installed'])
        man['heaters'] = {k: heaters_of(effective(
            t, lambda n: checked[n][1])['all']) for k, t in (
                ('old', root['text']), ('new', done['printer_cfg']))}
        write_new(folder + '/manifest.json', wrap(
            man, 'What was on the printer before the installation.'))
        if read_manifest(stamp) != man:
            raise Stop("the backup could not be read back")
        journal('prepared', stamp)
        try:
            # ---- lay the new files down. Nothing names them yet
            for n, data in sorted(files.items()):
                write_new(place(n), data, 0o644)
                if hash_of(place(n)) != man['installed'][n]:
                    raise Stop("%s could not be written correctly" % n)
            beside(new, man['old_mode'])
            # ---- once more, now that it counts
            check_unchanged(man, box['files'])
            journal('switching', stamp)
            check_unchanged(man, box['files'])
            bad = read_as_checked(man, None, man['tree'])[1]
            if bad or hash_of(BESIDE_CFG) != man['new']:
                raise Undone((bad or "the new printer.cfg was changed after "
                              "it was checked") + ". Nothing was switched")
            swap_root()
            old = root['text'].encode('utf-8')
            if hash_of(BESIDE_CFG) not in (None, man['old']) \
                    and hash_of(ROOT_CFG) == man['new']:
                swap_root()             # somebody saved it in that moment
                raise Undone("printer.cfg was saved by somebody in this very "
                             "moment. Nothing was changed. Run Black Box "
                             "again and make a new install file")
            bad = read_as_checked(man, man['new'], man['tree'])[1]
            if bad or hash_of(BESIDE_CFG) != man['old']:
                # Not what was approved: not used
                raise Undone(undo_switch(stamp, man, bad or "a file was "
                                         "changed in this moment", old))
        except NotBack:
            raise
        except (Stop, NotOpened, OSError):
            # Not switched, or back already. Else RETURN_TO_BASE goes on
            if last_step()[0]['step'] not in DONE \
                    and hash_of(BESIDE_CFG) != man['old'] \
                    and os.path.lexists(ROOT_CFG):
                tidy(stamp, man)
                journal('tidied', stamp)
            raise
        journal('switched', stamp)
        try:
            start_helper(fd, stamp)
        except OSError:                 # nobody would watch the restart
            raise Undone(undo_switch(stamp, man, "the helper that watches "
                                     "the restart could not be started"))
        say("Backup in groundcrew/backup-%s." % stamp)
        say("The new settings are in place. Klipper restarts now, and Ground "
            "Crew watches it. This takes up to 3 minutes.")
        say("If Klipper does not start, your old settings come back by "
            "themselves. The result: groundcrew/last-result.txt")


def check_unchanged(man, files):
    why = not_at_rest(man)
    if why:
        raise Undone(why + ". Nothing was changed")
    text = ''
    for f in files:
        try:
            data = settings_file(f['name'])
        except NotOpened:
            data = b''
        if sha256(data) != f['sha256']:
            raise Undone("%s was changed while Ground Crew was working. "
                         "Nothing else was changed" % f['name'])
        if f['name'] == 'printer.cfg':
            text = data.decode('utf-8')
    strange = chain(text)[1]
    if strange:
        raise Undone("an extra file is included: %s" % strange[0])
    if tree_facts(text) != {k: man['before'][k] for k in (
            'sovol_version', 'klipper', 'used')}:
        raise Undone("Sovol's software or one of its files was changed while "
                     "Ground Crew was working")


def start_helper(fd, tid):
    """Goes on by itself: it does not end with the button's command. With
    the ID it gets the journal's hash, as it was just written."""
    job = '%s.%s' % (tid, hash_of(JOURNAL))
    subprocess.Popen(HELPER + [job, str(fd)], pass_fds=(fd,),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True,
                     cwd='/')


# ---- after the restart
def boards_problem(roles, seen):
    for role in roles:
        b = seen['boards'].get(role)
        if not b or [b['version'], b['chip']] != BASE['boards'].get(role):
            return "the board '%s' does not answer as expected" % role
    return None


def used_settings_problem(texts, seen):
    """Does Klipper use exactly what stood in the files when they were
    checked? What is on the disk by now does not count."""
    want = effective(texts['printer.cfg'], texts.get)['all']
    for where in compare(want, seen):
        return "Klipper does not use the settings as written: %s" % where
    return None


def started_with_wingman(man, texts):
    """Why the new installation is not all right, or None."""
    seen = live()
    if seen['state'] != 'ready' or seen['config'] is None:
        return "Klipper is not ready"
    for name in ['sv08max_print'] + (['sv08max_chamber']
                                     if man['setup']['heater'] else []):
        s = dig(moonraker('/printer/objects/query?' + name), 'status', name)
        if dig(s, 'version') != man['wingman'] \
                or dig(s, 'config_version') != man['wingman']:
            return "%s does not run with version %s" % (name, man['wingman'])
    m = 'gcode_macro _SVMAX_MACROS_VERSION'
    if dig(moonraker('/printer/objects/query?' + urllib.parse.quote(m)),
           'status', m, 'version') != man['wingman']:
        return "the macros are not version %s" % man['wingman']
    roles = ['mcu', 'mcu extra_mcu']
    roles += ['mcu buffer_mcu'] if man['setup']['buffer'] == 'connected' \
        else []
    roles += ['mcu hot_mcu'] if man['setup']['heater'] else []
    return boards_problem(roles, seen) or used_settings_problem(texts, seen)


def started_as_before(texts):
    """Ready, on the boards that Ground Crew knows, with these settings."""
    seen = live()
    if seen['state'] != 'ready' or seen['config'] is None:
        return "Klipper is not ready"
    roles = [s for s in seen['config'] if s == 'mcu' or s.startswith('mcu ')]
    return boards_problem(roles, seen) or used_settings_problem(texts, seen)


OURS = ('sv08max_print', 'sv08max_chamber',
        'gcode_macro _SVMAX_MACROS_VERSION')


def wingman_runs():
    """True or False; None: Klipper does not run or does not say. Asked for
    an object by name, Klipper answers {} if it has none of that name. So
    False is its own word, in one answer together with its state, and never
    concluded from something that is missing."""
    st = dig(moonraker('/printer/objects/query?webhooks=state&' + '&'.join(
        urllib.parse.quote(n) for n in OURS)), 'status')
    if dig(st, 'webhooks', 'state') != 'ready':
        return None
    if not all(isinstance(st.get(n), dict) for n in OURS):
        return None
    return any(st[n] for n in OURS)


def is_whole():
    """Can the settings files on the disk be read, with the main sections in
    them? Not a judgement of the owner's settings."""
    data = bytes_of('printer.cfg')
    if data is None:
        return False
    try:
        texts = {'printer.cfg': data.decode('utf-8', 'replace')}
        for n in chain(texts['printer.cfg'])[0]:
            texts[n] = (bytes_of(n) or b'').decode('utf-8', 'replace')
        have = effective(texts['printer.cfg'], texts.get)['all']
    except Unreadable:
        return False
    return all(have.get(n) for n in ('printer', 'mcu', 'extruder',
                                     'heater_bed', 'stepper_x'))


def changed_words(tid, man):
    """The settings files that are not as they were before the installation,
    each with a copy that has just been checked. '' if there is none."""
    out = []
    for n, h in [('printer.cfg', man['old'])] + sorted(
            man['before']['used'].items()):
        data = bytes_of(n)
        if data is not None and sha256(data) == h:
            continue
        copy = 'groundcrew/backup-%s/%s' % (tid, n)
        if hash_of(CONFIG + '/' + copy) != h:
            copy = next((c for c, d in all_copies(tid) if n == 'printer.cfg'
                         and d is not None and sha256(d) == h), None)
        out.append("%s (%s)" % (n, "as it was: " + copy if copy else
                                "no good copy of it is left"))
    return ', '.join(out)


def klipper_report():
    """{'state', 'says'}: both from one answer, so they belong together."""
    info = moonraker('/printer/info')
    m = dig(info, 'state_message')
    return {'state': dig(info, 'state'),
            'says': ' '.join(m.split())[:400] if isinstance(m, str) else ''}


def klipper_says():
    return klipper_report()['says']


def says_words():
    says = klipper_says()
    return ' Klipper says: ' + says if says else ''


def restart_checked(man, root, tree, problem, mark=None):
    """The only place where Klipper is restarted. What it is going to read is
    read here first, and there is no restart unless every byte is the checked
    one. Klipper's answer is then compared with just those texts, and at the
    end the files are looked at once more.
    mark: what Klipper reported after our last restart. Only if it still
    reports exactly that, it may be in error or shutdown. Every other fault
    is not ours to clear.
    Returns None if all is well, else (kind, words, Klipper's state, mark).
    There is a mark only if Klipper was never ready in between and reported
    one and the same, answer after answer, from the first fault on:
      changed   not restarted: a file is not as it was checked
      busy      not restarted: the printer is not at rest
      refused   Moonraker did not take the restart
      failed    restarted, and it does not run as it should
      touched   it runs as it should, but a file was changed meanwhile"""
    texts, why = read_as_checked(man, root, tree)
    if why:
        return 'changed', why, klipper_state(), None
    why = None if mark and klipper_report() == mark else not_at_rest(man)
    if why:
        return 'busy', why, klipper_state(), None
    if not post('/printer/restart'):
        return ('refused', 'Moonraker did not take the restart',
                klipper_state(), None)
    begin, bad, why = time.monotonic(), 0, 'Klipper did not answer'
    mark, sure = None, True
    while True:
        time.sleep(POLL)
        now, gone = klipper_report(), time.monotonic() - begin
        state = now['state']
        if state == 'ready':
            sure = False                # it ran: a later fault is its own
            why = problem(texts)
            if why is None:
                why = read_as_checked(man, root, tree)[1]
                return ('touched', why, state, None) if why else None
        if state in ('error', 'shutdown'):
            bad, mark = bad + 1, mark or now
            sure = sure and now['says'] != '' and now == mark
            if bad >= 5:
                return ('failed', now['says'] or 'Klipper stopped with an '
                        'error', state, mark if sure else None)
        else:
            bad, sure = 0, sure and mark is None    # no gap between faults
        if gone > (WAIT_READY if state == 'ready' else WAIT_START):
            return 'failed', why, state, None


def report(text):
    """For the owner: into last-result.txt and, if possible, the console."""
    drop_parts(RESULT)
    tmp = '%s.%s' % (RESULT, secrets.token_hex(4))
    write_new(tmp + '.part', (datetime.datetime.now().strftime(
        '%Y-%m-%d %H:%M') + '\n' + text + '\n').encode('utf-8'))
    os.rename(tmp + '.part', RESULT)
    flush_folder(OUT)
    line = re.sub(r'[^A-Za-z0-9 .,:()_/-]', ' ', text.split('\n')[0])[:200]
    post('/printer/gcode/script?script=' + urllib.parse.quote(
        'RESPOND PREFIX="Ground Crew:" MSG="%s"' % line))


def watch(job):
    """The helper. It holds the lock that install() or go_back() took. Its
    last word is always a result, as long as one can be written."""
    tid, _, written = job.partition('.')
    try:
        step, broken = last_step()
        if step and not broken and step['id'] > tid:
            return                      # a newer run has its own result
        man = read_manifest(tid)
        if man is None or broken or step is None or step['id'] != tid \
                or step['step'] not in ('switched', 'returning') \
                or hash_of(JOURNAL) != written:
            raise Stop("the record of this run cannot be read, so Klipper "
                       "was not restarted")
        time.sleep(2 * POLL)            # the button's command ends first
        if step['step'] == 'switched':
            finish_install(tid, man)
        else:
            finish_return(tid, man, step)
    except NotBack as e:
        report(str(e))
    except (Stop, NotOpened, OSError) as e:
        report("Stopped: %s.\n%s" % (str(e).rstrip('.'), NEXT))
    except Exception as e:              # never without a result
        report("Stopped by a fault that Ground Crew does not know (%s).\n%s"
               % (type(e).__name__, NEXT))


# After a stop of the helper. It holds in every state of Klipper
NEXT = ("Nothing more happens by itself. Do not restart. By SSH, groundcrew.py "
        "status says what is allowed now, and it changes nothing. No SSH? If "
        "Klipper runs and the printer is idle and cold, type RETURN_TO_BASE "
        "in the console. It checks everything first and says so if it cannot "
        "go on.")


def finish_install(tid, man):
    bad = restart_checked(man, man['new'], man['tree'],
                          lambda texts: started_with_wingman(man, texts))
    kind = bad and bad[0]
    if kind is None:
        journal('confirmed', tid)
        keep = folder_of(tid) + '/printer.cfg.from-exchange'
        if hash_of(BESIDE_CFG) == man['old'] and not os.path.lexists(keep):
            os.rename(BESIDE_CFG, keep)
            flush_folder(CONFIG)
            flush_folder(folder_of(tid))
        badge = ''
        try:
            put_badge(tid)
        except (Stop, OSError) as e:        # a picture: Wingman runs anyway
            badge = ("\nThere is no badge in Mainsail: %s. Wingman works "
                     "without it." % (str(e) or type(e).__name__))
        report("Wingman %s is installed and running. Now go on with your "
               "checklist.%s" % (man['wingman'], badge))
    elif kind in ('changed', 'busy') or (kind == 'refused' and
                                         wingman_runs() is False):
        report(undo_switch(tid, man, bad[1]))
    elif kind == 'touched':
        report("Klipper runs with Wingman, but it is not confirmed: %s.\n"
               "Ground Crew did not check that change, and Klipper reads it "
               "at the next restart at the latest. Look at the file. To go "
               "back type RETURN_TO_BASE in the console." % bad[1])
    else:
        roll_back(tid, man, bad)


def root_back(tid, data, mode):
    """Klipper has not read the printer.cfg that is there now. These bytes
    come back in its place, and whatever lies in the two places is kept. True
    only if they are there at the end."""
    if data is None:
        return False
    try:
        if hash_of(BESIDE_CFG) != sha256(data):
            if os.path.lexists(BESIDE_CFG) and not put_aside(
                    BESIDE_CFG, folder_of(tid), 'printer.cfg'):
                return False
            beside(data, mode)
        if os.path.lexists(ROOT_CFG):
            swap_root()
        else:
            os.link(BESIDE_CFG, ROOT_CFG)   # never over one that appears now
            flush_folder(CONFIG)
            drop_file(BESIDE_CFG)
    except (Stop, NotOpened, OSError):
        pass
    return hash_of(ROOT_CFG) == sha256(data)


NOT_BACK = ("DO NOT RESTART THE PRINTER. printer.cfg is not the one that was "
            "checked, and the right one could not be put back. Klipper has "
            "not read it, so nothing happens as long as you do not restart. "
            "Run groundcrew.py status: it says which copies are intact and "
            "what is allowed.")


def undo_switch(tid, man, why, old=None):
    """The installation stops before the restart: the old printer.cfg comes
    back byte for byte. Returns the words for it."""
    if not root_back(tid, old or verified_bytes(tid, man)[1],
                     man['old_mode']):
        raise NotBack("Not installed: %s.\n%s" % (why, NOT_BACK))
    moved = tidy(tid, man)
    journal('tidied', tid)
    return ("Not installed: %s. Your old printer.cfg is in place, Klipper "
            "was not restarted.%s" % (why, left_over(tid, moved)))


def again(state):
    """The command that goes on with a return, as Klipper is now."""
    return ("type RETURN_TO_BASE in the console again"
            if state == 'ready' else "run groundcrew.py return")


def finish_words(state, changed=''):
    """The old printer.cfg is back, only the last step is missing. What the
    owner does depends on whether the console and Moonraker answer. changed:
    files that are not as before, then nothing is said to be in order."""
    if state == 'ready':
        return ("When the printer is idle and cold, type RETURN_TO_BASE in "
                "the console. If Klipper still runs with Wingman, that "
                "restarts it. Then the Wingman files are taken away.")
    left = ("Look at the changed files first." if changed else "Nothing has "
            "to be restored, only the unused Wingman files are left.")
    if state in ('error', 'shutdown'):
        return ("Klipper is down, so the console takes no commands. " + left
                + " As long as Klipper is down, groundcrew.py return takes "
                "the Wingman files away by SSH, without a restart. If Klipper runs again "
                "by then, ask groundcrew.py status first.")
    return ("%s Wait until Mainsail opens and Klipper has started or shows "
            "an error, then run groundcrew.py status by SSH. %s" % (
                "The printer does not answer." if state is None else
                "Klipper is still starting.", left))


def not_done(tid, bad):
    """The old printer.cfg is in place, but this is no success. Why, and what
    the owner does now."""
    kind, why, state = bad[:3]
    if kind == 'busy':
        return ("Your old printer.cfg is in place, but Klipper was not "
                "restarted: %s.%s\n%s" % (
                    why, '' if state == 'ready' else says_words(),
                    "Type RETURN_TO_BASE in the console again when the "
                    "printer is at rest."
                    if state == 'ready' else "See to that first, then run "
                    "groundcrew.py return: it takes the Wingman files away."))
    if kind == 'refused':
        return ("Your old printer.cfg is in place, but %s.\n%s"
                % (why, finish_words(state, changed_words(
                    tid, read_manifest(tid)))))
    if kind == 'changed':
        return ("The switch back is made, but Klipper was not "
                "restarted: %s.\nGround Crew did not check that change, so it "
                "stops here. Not as before: %s.\nTo finish: put that back "
                "in its place (keep yours under another name) and %s. Make "
                "your change after that."
                % (why, changed_words(tid, read_manifest(tid)) or 'nothing',
                   again(state)))
    if kind == 'touched':
        return ("Klipper runs with your old settings, but this is not "
                "finished: %s.\nGround Crew did not check that change and "
                "keeps it. Klipper reads it at the next restart at the "
                "latest, so look at the file. The one from before is in "
                "groundcrew/backup-%s.\nThen type RETURN_TO_BASE in the "
                "console once more: it takes the Wingman files away."
                % (why, tid))
    return ("Your old settings are in place, but Klipper does not run with "
            "them: %s\nGround Crew stops here. These files are the same as "
            "before Wingman, so look at what Klipper names first. Often it is "
            "a cable or a board. When that is solved, %s: it takes the unused "
            "Wingman files away." % (why, again(state)))


def roll_back(tid, man, first):
    """Our restart failed: the old settings again, if that is allowed."""
    a, reason = assess(), first[1]
    if a['state'] == 'ready' and wingman_runs() is None:
        return report("Klipper runs, but it does not say whether it runs "
                      "with Wingman: %s\nNothing more was changed. Do not "
                      "restart the printer. Wait a minute, then type "
                      "RETURN_TO_BASE in the console: it puts your old "
                      "settings back." % reason)
    if a['problems'] and not (a['problems'] == ['ready'] and
                              not_at_rest(man) is None):
        return report("%s: %s\n%s" % (
            "Klipper runs, but not as it was checked"
            if a['state'] == 'ready' else
            "Klipper did not start with the new settings",
            reason, '\n'.join(advice(a))))
    if first[3] is None and a['state'] != 'ready':
        # Not certain that this is the failed start: files only
        return report("Not installed. " + files_only(tid, man, a['data']))
    put_back(tid, man, a)
    bad = restart_checked(man, *old_tree(man), problem=started_as_before,
                          mark=first[3])
    if bad is None:
        take_state(folder_of(tid))
        moved = tidy(tid, man)
        journal('tidied', tid)
        report("Not installed. Your old settings are back and Klipper runs."
               "\nThe reason: %s%s" % (reason, left_over(tid, moved)))
    else:
        report("Not installed. %s\nThe first reason was: %s"
               % (not_done(tid, bad), reason))


def take_state(folder):
    """Wingman's own memory (babystep, growth) goes to the owner's copies. It
    was not there before the installation, so it must not stay behind."""
    try:
        data = open_checked(STATE_FILE, MAX_FILE)
    except NotOpened:
        return
    for n in ('sv08max_state.json', 'sv08max_state-later.json'):
        path = folder + '/' + n
        if hash_of(path) is None and not os.path.lexists(path):
            write_new(path, data)
        if hash_of(path) == sha256(data):
            return drop_file(STATE_FILE)


def left_over(tid, moved):
    kept, left, badge = moved
    return ("\nChanged meanwhile, kept in groundcrew/backup-%s: %s."
            % (tid, ', '.join(kept)) if kept else '') + (
        "\nChanged meanwhile and left where they are: %s." % ', '.join(left)
        if left else '') + (
        "\nThe badge is still in Mainsail: %s. To take it out yourself, make "
        "a copy of .theme/custom.css first. Then delete everything from "
        "'/* >>> Wingman badge' to '<<< Wingman badge */', these two marks "
        "too, and nothing else. More than one such mark? Then leave it and "
        "ask for help." % badge if badge else '')


def put_back(tid, man, a):
    """Exchange with a copy whose bytes are checked right now."""
    journal('rolling_back', tid)
    if hash_of(BESIDE_CFG) != man['old']:
        data = verified_bytes(tid, man)[1]
        if data is None:
            raise Stop("no copy of the old settings is intact")
        beside(data, man['old_mode'])
    if hash_of(ROOT_CFG) != man['new'] or hash_of(BESIDE_CFG) != man['old']:
        raise Stop("printer.cfg was changed in this moment. Nothing was done")
    swap_root()
    if hash_of(BESIDE_CFG) != man['new']:
        swap_root()
        raise Stop("printer.cfg was saved by somebody in this very moment. "
                   "Nothing was changed")


# ---- which copy is good, and what is allowed now
def verified_bytes(tid, man):
    """The first copy of the old printer.cfg that has its recorded hash at
    this moment. (name, bytes) or (None, None)."""
    for name, data in all_copies(tid):
        if data is not None and sha256(data) == man['old']:
            return name, data
    return None, None


def all_copies(tid):
    """(name for the owner, bytes or None) of every place."""
    out = []
    for path in (BESIDE_CFG, folder_of(tid) + '/printer.cfg.from-exchange',
                 folder_of(tid) + '/printer.cfg'):
        if os.path.lexists(path) or path.endswith('/printer.cfg'):
            try:
                out.append((rel(path)[len(rel(CONFIG)) + 1:],
                            open_checked(path, MAX_FILE)))
            except NotOpened:
                out.append((rel(path)[len(rel(CONFIG)) + 1:], None))
    boxes = sorted(n for n in os.listdir(OUT)
                   if re.match(r'^blackbox-PRIVATE-[0-9-]+\.json$', n))
    for n in reversed(boxes[-5:]):
        try:
            w = json.loads(open_checked(OUT + '/' + n, MAX_TOTAL * 2)
                           .decode('ascii'))
            if sha256(w['payload'].encode('ascii')) != w['sha256']:
                raise ValueError
            text = next(f['text'] for f in json.loads(w['payload'])['files']
                        if f['name'] == 'printer.cfg')
            out.append(('groundcrew/' + n + ' (inside)', text.encode('utf-8')))
        except (NotOpened, ValueError, KeyError, TypeError, StopIteration,
                AttributeError):
            out.append(('groundcrew/' + n + ' (inside)', None))
    return out


COMMANDS.update(install=lambda: install(), status=lambda: show_status())
COMMANDS['return'] = lambda: go_back()
ORDER = ('nothing', 'manifest', 'copies', 'missing', 'journal', 'changed',
         'later', 'drift', 'include', 'silent', 'busy', 'ready')


def assess():
    """The facts for putting the old files back while Klipper does not run
    with Wingman. An intact copy is one of them; it is allowed only if no
    problem is left. Reads only."""
    step, broken = last_step()
    out = {'step': step, 'problems': [], 'copies': [], 'copy': None,
           'data': None, 'man': None, 'differs': '', 'line': '',
           'broken': broken, 'state': klipper_state(), 'where': ''}
    bad = out['problems']
    if step is None:
        bad.append('journal' if broken or lost_backup() else 'nothing')
        return out
    tid = step['id']
    man = out['man'] = read_manifest(tid)
    if man is None:
        bad.append('manifest')
        return out
    out['copies'] = [(n, d is not None and sha256(d) == man['old'])
                     for n, d in all_copies(tid)
                     if d is None or sha256(d) != man['new']]
    out['copy'], out['data'] = verified_bytes(tid, man)
    now = hash_of(ROOT_CFG)
    out['where'] = ('old' if now == man['old'] else
                    'new' if now == man['new'] else 'other')
    if out['copy'] is None:
        bad.append('copies')
    if not os.path.lexists(ROOT_CFG):
        bad.append('missing')
    if step['step'] == 'confirmed' and not broken:
        if out['state'] != 'ready':
            bad.append('later')         # it ran with Wingman; this is new
    else:
        if broken or not (step['step'] in ('switched', 'rolling_back')
                          or (step['step'] == 'switching'
                              and out['where'] == 'new')):
            bad.append('journal')
        if out['where'] != 'new' and 'missing' not in bad:
            bad.append('changed')
    old = None if out['data'] is None else out['data'].decode('utf-8',
                                                              'replace')
    out['differs'] = drift(man, old)
    if out['differs']:
        bad.append('drift')
    if old is not None:
        strange = chain(old)[1]
        if strange:
            out['line'] = strange[0]
            bad.append('include')
    if out['state'] is None:
        bad.append('silent')
    elif out['state'] == 'ready':
        bad.append('ready')
    elif out['state'] not in ('error', 'shutdown'):
        bad.append('busy')
    bad.sort(key=ORDER.index)
    return out


def drift(man, text):
    """What the old settings need and is no longer as it was; '' if nothing."""
    then = man['before']['used']
    # Without a good copy: the files that the record names
    names = sorted(then) if text is None else chain(text)[0]
    for n in sorted(set(then) | set(names)):
        h = file_hash(n)
        if h is None or h != then.get(n):
            return software_changed(man) or "%s was changed" % n
    return software_changed(man)


def before_words(tid, man):
    """Where the owner finds a changed file of Sovol's as it was."""
    out = ['groundcrew/backup-%s/%s' % (tid, n)
           for n, h in sorted(man['before']['used'].items())
           if file_hash(n) != h and hash_of(folder_of(tid) + '/' + n) == h]
    return (" As it was: %s. Put it back and %s."
            % (', '.join(out), again('ready')) if out else '')


NO = "RESTORE NOT ALLOWED. "
HELP = "Ask for help and add the newest file groundcrew/blackbox-help-*.json."


def advice(a):
    """What the owner reads. The first problem decides what he may do, the
    others are named too."""
    bad, out = a['problems'], []
    first = bad[0] if bad else None
    if 'ready' in bad and not set(bad) & {'manifest', 'copies', 'missing',
                                          'journal'}:
        first = 'ready'                 # nothing has to be restored
    words = {
        'nothing': "Ground Crew has not installed anything on this printer.",
        'manifest': "The record of the installation is damaged.",
        'copies': "None of the copies of your old printer.cfg is intact.",
        'missing': "There is no printer.cfg.",
        'journal': "I cannot tell how far the last step got.",
        'changed': "printer.cfg is not the one that Ground Crew wrote.",
        'later': "The installation was complete and Klipper ran with it. What "
        "stops it now came later.%s" % (says_words() if 'later' in bad
                                        else ''),
        'drift': "The old settings do not fit this software any more: %s."
        % a['differs'],
        'include': "The old printer.cfg includes a file that Ground Crew "
        "does not know: [include %s]." % a['line'],
        'silent': "Moonraker does not answer, so I cannot see whether the "
        "printer is at rest.",
        'busy': "Klipper is still starting.",
        'ready': "Klipper is running."}
    for name, good in a['copies']:
        out.append("  %s: %s" % (name, "intact" if good else "DAMAGED"))
    for p in bad:
        out.append(words[p])
    if first is None:
        out.append("RESTORE ALLOWED, with this file only: %s" % a['copy'])
        out.append("groundcrew.py return puts it back. It does not restart "
                   "the printer, you do that when it is cold.")
        out.append("By hand, only if groundcrew.py return does not work: the "
                   "printer stands still and is cold (look at it). Copy that "
                   "file over printer.cfg, then restart the printer.")
    elif first == 'nothing':
        pass
    elif first in ('manifest', 'copies'):
        out.append(NO + "Do not restart the printer and do not copy anything "
                   "over printer.cfg, also not a file from this list. " + HELP
                   + " A printer.cfg that you saved yourself, and that you "
                   "know is right, helps too.")
    elif first == 'missing':
        out.append(NO + "Do not restart the printer: Klipper cannot start "
                   "without this file. Change nothing. " + HELP)
    elif first in ('journal', 'changed'):
        out.append(NO + "Change nothing and do not restart. Nothing will be "
                   "written over your files. " + HELP)
    elif first == 'later':
        out.append(NO + "Your old settings are not the cure for this. Repair "
                   "what Klipper names. As soon as it runs again, "
                   "RETURN_TO_BASE works. " + HELP)
    elif first in ('drift', 'include'):
        out.append(NO + "The copies stay where they are, but do not put them "
                   "back: " + ("they were made for other software. "
                               if first == 'drift' else "the new files could "
                               "be read by that line. ") + HELP)
    elif first == 'silent':
        out.append(NO + "First get the connection back. Is the printer on? "
                   "Does Mainsail open? Then run groundcrew.py status again. "
                   "Do not copy or restart anything until it answers.")
    elif first == 'busy':
        out.append(NO + "Wait two minutes, then run groundcrew.py status "
                   "again.")
    else:
        out.append("Nothing has to be repaired. To go back to your old "
                   "settings type RETURN_TO_BASE in the console.")
    return out


# ---- Return to Base
def old_in_place(man, step):
    """The switch back is made, but the last step was not finished. The
    owner may have edited his printer.cfg since; it names no file of ours."""
    if hash_of(ROOT_CFG) == man['old']:
        return True
    data = bytes_of('printer.cfg')
    return step['step'] != 'confirmed' and data is not None and not any(
        n in RELEASE for n in includes(data.decode('utf-8', 'replace')))


def not_read_yet(step):
    """Switched to Wingman, but Klipper still runs on the old settings."""
    return step['step'] in ('switching', 'switched') \
        and wingman_runs() is False


def go_back():
    with lock() as fd:
        step, broken = last_step()
        man = read_manifest(step['id']) if step else None
        if step is None and not broken:
            if lost_backup():
                raise Stop("the record of what Ground Crew did is gone, so "
                           "it cannot tell whether Wingman is installed. "
                           "Nothing was changed. Do not restart. The backup "
                           "is still there: groundcrew/%s" % lost_backup())
            raise Stop("Ground Crew has not installed anything here")
        if man is not None and not broken:
            tid = step['id']
            if step['step'] in DONE:
                raise Stop("nothing of Ground Crew is in use. Your own "
                           "settings are")
            if old_in_place(man, step):
                return finish_old(fd, tid, man, step)
            if not_read_yet(step):
                return say_all(files_only(tid, man,
                                          verified_bytes(tid, man)[1]))
            if klipper_state() == 'ready' and os.path.lexists(ROOT_CFG):
                return ordinary_return(fd, tid, man)
        # Klipper does not run: only with all facts, see assess()
        a = assess()
        if a['problems']:
            for line in advice(a):
                say(line)
            raise Stop("nothing was changed")
        say_all(files_only(a['step']['id'], a['man'], a['data']))


def say_all(text):
    for line in text.split('\n'):
        say(line)


def files_only(tid, man, old):
    """The old files again, without a restart: Klipper is down, or it has not
    read the new ones. Why it is down is not ours to judge. Returns words."""
    if not root_back(tid, old, man['old_mode']):
        raise NotBack(NOT_BACK)
    take_state(folder_of(tid))
    moved = tidy(tid, man)
    journal('tidied', tid)
    return ("Your old printer.cfg is back and the Wingman files are gone. "
            "Klipper was not restarted.%s%s" % (left_over(tid, moved),
                                                down_words(man)))


def down_words(man):
    """What the owner does if Klipper is down, with his own files in place."""
    if klipper_state() == 'ready':
        return ''
    why = read_as_checked(man, *old_tree(man))[1]
    return "\n%s\nSee to that first. %s" % (says_words().strip(), (
        "But do not restart yet: %s. Look at that file." % why) if why else
        "When the printer stands still and is cold (look at it), restart it "
        "yourself.")


def finish_old(fd, tid, man, step):
    """The old printer.cfg is in place, but the last step was not finished."""
    strange = chain(bytes_of('printer.cfg').decode('utf-8', 'replace'))[1]
    gone = [n for n in strange if n in KNOWN and bytes_of(n) is None]
    if gone:
        raise Stop("your old settings are back, but a file that they need is "
                   "not there or cannot be read. Do not restart. Changed "
                   "since the way back: %s. Put it back as it was, then %s"
                   % (changed_words(tid, man), again(klipper_state())))
    if strange:                         # it could read the files that are left
        raise Stop("your old settings are back, but they include [%s]. Put a "
                   "# in front of that line and %s" % (
                       strange[0], again(klipper_state())))
    if step['step'] in ('prepared', 'switching'):
        moved = tidy(tid, man)
        journal('tidied', tid)
        return say_all("The installation had not begun to count. Its files "
                       "are gone, your settings were never changed."
                       + left_over(tid, moved))
    runs, state = wingman_runs(), klipper_state()
    if state is None:
        raise Stop("Moonraker does not answer")
    if state not in ('ready', 'error', 'shutdown'):
        raise Stop("Klipper is still starting. Wait until it has started or "
                   "shows an error, then run groundcrew.py status")
    changed = changed_words(tid, man)
    if state == 'ready' and not is_whole():
        raise Stop("your settings files cannot be read or are not complete. "
                   "The Wingman files stay. Do not restart. Changed since "
                   "the way back: %s. Put back what was not you, then type "
                   "RETURN_TO_BASE in the console again" % changed)
    if state == 'ready' and runs is None:
        raise Stop("Klipper runs, but it does not say whether Wingman is "
                   "still loaded. The Wingman files stay until it does. " + (
                       "Do not restart yet. Changed since the way back: %s. "
                       "Look at that first. Then type RETURN_TO_BASE in the "
                       "console again" % changed if changed else
                       "Your old settings files are in place, byte for byte. "
                       "Wait a minute, then type RETURN_TO_BASE in the "
                       "console again. The same words again? When the "
                       "printer is idle and cold, restart Klipper in "
                       "Mainsail, then type it once more"))
    if runs:                            # it still has Wingman loaded
        why = not_at_rest(man)
        if why:
            raise Stop("your old printer.cfg is in place, but Klipper runs "
                       "with Wingman until it restarts, and it cannot "
                       "restart now: %s. Then type RETURN_TO_BASE in the "
                       "console again" % why)
        journal('returning', tid, **{k: step[k] for k in (
            'folder', 'root', 'files') if k in step})
        start_helper(fd, tid)
        return say("Your old printer.cfg is in place. Klipper restarts now, "
                   "then the Wingman files are taken away.")
    say_all("%s own settings files are in place%s.%s%s" % (
                "Wingman is not loaded, and your" if state == 'ready' else
                "Your", ". Changed since the way back, and left as they are: "
                + changed if changed else ", byte for byte as before",
                clean_up(tid, man, step), down_words(man)))


def ordinary_return(fd, tid, man):
    why = not_at_rest()
    if why:
        raise Stop(why)
    if wingman_runs() is None:
        raise Stop("Klipper runs, but it does not say whether Wingman is "
                   "loaded. Nothing was changed. Wait a minute, then type "
                   "RETURN_TO_BASE in the console again")
    # ---- the installed tree: exactly the includes of its set-up
    raw = open_checked(ROOT_CFG, MAX_FILE)
    text = raw.decode('utf-8', 'replace')
    extra = check_installed_tree(man, text)
    if extra:
        raise Stop(extra)
    # ---- the old tree must still fit
    name, data = verified_bytes(tid, man)
    if data is None:
        a = assess()
        a['problems'] = ['copies']
        for line in advice(a):
            say(line)
        raise Stop("nothing was changed. Wingman goes on working")
    old = data.decode('utf-8')
    strange = chain(old)[1]
    if strange:
        raise Stop("your old printer.cfg includes a file that Ground Crew "
                   "does not know: [include %s]" % strange[0])
    differs = drift(man, old)
    if differs:
        raise Stop("your old settings do not fit this software any more: %s. "
                   "Nothing was changed, Wingman goes on working.%s"
                   % (differs, before_words(tid, man) or ' ' + HELP))
    # ---- copies of everything that is yours now
    stamp = fresh_stamp('return-%s')
    folder = own_folder('return-' + stamp)
    mine = {'printer.cfg': (ROOT_CFG, raw)}
    for n in sorted(man['installed']):
        if hash_of(place(n)) not in (None, man['installed'][n]):
            mine[n] = (place(n), open_checked(place(n), MAX_FILE))
    if os.path.lexists(STATE_FILE):
        mine['sv08max_state.json'] = (STATE_FILE, open_checked(STATE_FILE,
                                                               MAX_FILE))
    for n, (path, content) in sorted(mine.items()):
        write_new(folder + '/' + n, content)
        if hash_of(folder + '/' + n) != sha256(content):
            raise Stop("the copy of %s could not be read back" % n)
    record = {'folder': 'return-' + stamp, 'root': sha256(raw),
              'files': {n: sha256(c) for n, (p, c) in mine.items()}}
    try:
        beside(data, man['old_mode'])
        # ---- once more, now that it counts
        why = not_at_rest(man)
        if why:
            raise Undone(why + ". Nothing was changed")
        for n, (path, content) in mine.items():
            if n != 'printer.cfg' and hash_of(path) != sha256(content):
                raise Undone("%s was changed in this moment" % n)
        if hash_of(ROOT_CFG) != sha256(raw) or check_installed_tree(man, text):
            raise Undone("printer.cfg was changed in this moment. Nothing "
                         "else was changed")
        if drift(man, old) or chain(old)[1] \
                or hash_of(BESIDE_CFG) != man['old']:
            raise Undone("a file was changed in this moment. Nothing else "
                         "was changed")
        swap_root()
        if hash_of(BESIDE_CFG) not in (None, sha256(raw)) \
                and hash_of(ROOT_CFG) == man['old']:
            swap_root()                 # somebody saved it in that moment
            raise Undone("printer.cfg was saved by somebody in this very "
                         "moment. Nothing was changed")
    except (Stop, NotOpened, OSError):
        if hash_of(BESIDE_CFG) == man['old']:       # not switched, or back
            drop_file(BESIDE_CFG)
        raise
    journal('returning', tid, **record)
    try:
        start_helper(fd, tid)
    except OSError:
        raise Stop("your old printer.cfg is in place, but the helper that "
                   "watches the restart could not be started. Type "
                   "RETURN_TO_BASE in the console again")
    say("Copies of your present settings are in groundcrew/return-%s."
        % stamp)
    say("Your old printer.cfg is back. Klipper restarts now, then the Wingman "
        "files are taken away. The result: groundcrew/last-result.txt")


def check_installed_tree(man, text):
    """The include list must be the one of the set-up. Words, or None."""
    have, want = sorted(includes(text)), man['includes']
    for n in have:
        if n not in want:
            return ("printer.cfg has an include line that was added later: "
                    "[include %s]. It would be lost. Put a # in front of it "
                    "and %s" % (n, again('ready')))
    for n in want:
        if have.count(n) != want.count(n):
            return "the line [include %s] is %s in printer.cfg. %s and %s" % (
                ((n, "there twice", "Delete one") if have.count(n) else
                 (n, "missing", "Put it back at the top"))
                + (again('ready'),))
    for n in want:
        if n not in KNOWN and n not in RELEASE:
            return "an include line is not known: %s" % n
        t = bytes_of(n)
        if t is None:
            return "%s cannot be read" % n
        if includes(t.decode('utf-8', 'replace')):
            return "%s has an include line of its own" % n
    return None


def finish_return(tid, man, step):
    """The helper's part, after the exchange back to the old settings. If
    they do not start, it stops there: they are byte for byte what ran before
    Wingman, so the cause is elsewhere."""
    bad = restart_checked(man, *old_tree(man), problem=started_as_before)
    report(not_done(tid, bad) if bad else
           "Your old settings are back and Klipper runs."
           + clean_up(tid, man, step))


def clean_up(tid, man, step):
    """Klipper runs without Wingman: only now its files go. Ours if they are
    unchanged, the owner's if they were copied. Returns words for the end."""
    copied = step.get('files') or {}
    saved = OUT + '/' + str(step.get('folder') or '-')
    take_state(saved if step.get('folder') else folder_of(tid))
    for n, h in sorted(copied.items()):
        path = place(n) if n in RELEASE else None
        if path and hash_of(path) == h and hash_of(saved + '/' + n) == h:
            drop_file(path)
    if step.get('root') and hash_of(BESIDE_CFG) == step['root'] \
            and hash_of(saved + '/printer.cfg') == step['root']:
        drop_file(BESIDE_CFG)
    moved = tidy(tid, man)
    journal('returned', tid)
    return "\nThe Wingman files are gone.%s%s" % (
        " Copies of your Wingman settings: groundcrew/" + step['folder']
        if step.get('folder') else '', left_over(tid, moved))


def show_status():
    say("Ground Crew %s, Sovol software %s" % (
        TOOL_VERSION, sovol_version()['version'] or 'not readable'))
    say("Klipper: %s" % (klipper_state() or 'Moonraker does not answer'))
    a = assess()
    if a['step'] and a['step']['step'] in DONE and a['problems'] != [
            'manifest']:
        return say("Nothing of Ground Crew is in use. Your own settings are.")
    if a['man'] and a['problems'] != ['manifest'] \
            and not a['broken'] and old_in_place(a['man'], a['step']):
        for name, good in a['copies']:
            say("  %s: %s" % (name, "intact" if good else "DAMAGED"))
        changed = changed_words(a['step']['id'], a['man'])
        if changed:
            say("The way back is made, but this was changed since: %s." %
                changed)
            say("If that was not you, put it back as it was. Do not restart "
                "before you looked at it.")
        else:
            say("Your old settings files are in place, so there is nothing "
                "to restore.")
        return say("The last step was not finished. "
                   + finish_words(a['state'], changed))
    if a['copy'] and not a['broken'] and not_read_yet(a['step']):
        for name, good in a['copies']:
            say("  %s: %s" % (name, "intact" if good else "DAMAGED"))
        return say("Klipper still runs on your old settings, it has not read "
                   "the new printer.cfg. Do not restart the printer. Type "
                   "RETURN_TO_BASE in the console: it puts your old "
                   "printer.cfg back, without a restart.")
    for line in advice(a):
        say(line)
