# ----------------------------------------------------------------------
# Black Box as one file. BlackBox.txt holds this program. Klipper starts it
# once after the restart; it collects, takes its line out and says so
# ----------------------------------------------------------------------
SELF = 'BlackBox.txt'
HOST = 'printer.cfg'                    # the owner puts the line in here
SECTIONS = ('gcode_shell_command black_box', 'delayed_gcode black_box')
WAIT = float(os.environ.get('GROUNDCREW_WAIT', '60'))
# The line as Klipper reads it, only at the start of a line. Its line end
# goes too, but only if nothing else stands behind it
LINE = re.compile(rb'(?m)^\[include[ ][ \t]*BlackBox\.txt[ \t]*\]'
                  rb'(?:[ \t]*(?:\r?\n|\Z))?')
EMPTY = (b"# Black Box has run. This file does nothing any more.\n"
         b"# Leave it here: Klipper does not start if a line includes a file\n"
         b"# that is gone. To run it again: upload BlackBox.txt and add the line\n"
         b"# [include BlackBox.txt] at the top of printer.cfg again.\n")
BY_HAND = "[include %s]" % SELF


def wait_ready():
    """Moonraker needs a moment after a start of Klipper."""
    end = time.monotonic() + WAIT
    while time.monotonic() < end:
        why = printing()
        if why is None or 'running or paused' in why:
            return
        time.sleep(.5)


def show(path):
    """Moonraker tells Mainsail of a new file only when somebody who could
    write to it closes it. A file that got its name in one step would stay
    invisible until the owner refreshes the list."""
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW))
    except OSError:
        pass                            # the refresh icon is still there


def words(e):
    if isinstance(e, Stop):
        return str(e).rstrip('.')
    if isinstance(e, NotOpened):
        return "a file %s" % e
    if isinstance(e, OSError):
        return "%s: %s" % (rel(str(e.filename or 'a file')),
                           e.strerror or e)
    return "Black Box has a fault of its own (%s)" % type(e).__name__


def swap_in(path, data, old):
    """New content for one file in one step. old is what stands in it. If it
    is something else in that very moment, that goes back and nothing was
    changed."""
    with open_regular(path) as f:
        mode = stat.S_IMODE(os.fstat(f.fileno()).st_mode)
    tmp = '%s.%s.part' % (path, secrets.token_hex(4))
    write_new(tmp, data, mode)
    exchange(tmp, path)
    flush_folder(os.path.dirname(path))
    good = open_checked(tmp, MAX_FILE) == old
    if not good:
        exchange(tmp, path)
        flush_folder(os.path.dirname(path))
    if open_checked(tmp, MAX_FILE) not in (old, data):
        raise Stop("%s was changed in this moment, that version is in %s"
                   % (rel(path), rel(tmp)))
    os.unlink(tmp)
    if not good:
        raise Stop("%s was changed in this moment" % rel(path))
    if open_checked(path, MAX_FILE) != data:
        raise Stop("%s was changed again or not written correctly"
                   % rel(path))


def claim(mine):
    """One upload, one run. From here on the file holds nothing that could
    start again, whatever happens. mine: the bytes that this program came out
    of. Only they are used up, never an upload that is newer. Returns 'ours',
    'used' if another run has it already, or 'newer'."""
    path = CONFIG + '/' + SELF
    try:
        if open_checked(path, MAX_FILE) == mine:
            swap_in(path, EMPTY, mine)
            return 'ours'
    except Stop:
        if open_checked(path, MAX_FILE) == mine:
            raise                       # still there, and still full
    return 'used' if open_checked(path, MAX_FILE) == EMPTY else 'newer'


def take_line_out():
    """How many lines of ours were in printer.cfg. Now there are none."""
    data = settings_file(HOST)
    new, count = LINE.subn(b'', data)
    if count:
        swap_in(place_of(HOST), new, data)
    return count


def named_in():
    """The settings files that still name BlackBox.txt."""
    out = []
    for n in KNOWN:
        if os.path.lexists(os.path.join(CONFIG, n)):
            try:
                text = settings_file(n).decode('utf-8', 'replace')
            except NotOpened:
                continue
            if SELF in includes(text):
                out.append(n)
    return out


def take_away():
    """Take the line out. The file itself stays, empty: Klipper does not start
    if a line names a file that is gone, and an old editor window can bring
    the line back at any time. Returns words for the owner."""
    count = 0
    try:
        count = take_line_out()
    except Exception as e:
        say("  " + words(e) + ".")
    where = named_in()
    if where or not count:
        return ["Please delete the line %s in %s. Until then nothing happens: "
                "%s is empty now." % (BY_HAND, ' and '.join(where)
                                      or "the file where you put it", SELF)]
    return ["Black Box has taken its line out of %s again. %s stays, empty. "
            "It does nothing any more." % (HOST, SELF)]


def popup(title, lines):
    """A pop-up in Mainsail. Klipper is busy with this program until it ends,
    so a second process sends it afterwards."""
    def command(what):
        return 'RESPOND TYPE=command MSG="action:prompt_%s"' % re.sub(
            r'[^A-Za-z0-9 .,:()/\[\]|=_+-]', '', what)
    script = '\n'.join([command('end'), command('begin ' + title)]
                       + [command('text ' + t) for t in lines]
                       + [command('footer_button OK|RESPOND TYPE=command '
                                  'MSG=action:prompt_end|primary'),
                          command('show')])
    try:
        if os.fork():
            return
    except OSError:
        return                          # the console has said it already
    try:
        os.setsid()
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        time.sleep(1.)
        request = urllib.request.Request(
            MOONRAKER + '/printer/gcode/script', method='POST',
            data=json.dumps({'script': script}).encode('ascii'),
            headers={'Content-Type': 'application/json'})
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            request, timeout=60.).read(100)
    finally:
        os._exit(0)


def missing(box):
    """What Ground Crew would need and this file does not have."""
    l = box['live']
    return [w for w, bad in (
        ("Sovol's version number", box['sovol_version']['version'] is None),
        ("Klipper's own answer", l['state'] != 'ready' or l['config'] is None
         or l['others'] is None or not isinstance(l['save_pending'], bool)),
        ("the board firmware", not l['boards'] or not all(
            b['version'] and b['chip'] for b in l['boards'].values())),
        ("one of Sovol's settings files", any(
            r['name'] in KNOWN for r in box['refused']))) if bad]


def once():
    found, name, lacks = {}, None, []

    def clean(n, data):
        new = LINE.sub(b'', data)
        if new != data:
            found[n] = sha256(data)     # as it was found
        return new
    try:
        whose = claim(globals()['READ'])      # the bytes that were started
        if whose == 'used':
            say("Black Box: nothing to do, %s is empty." % SELF)
            return
        if whose == 'newer':
            return report("Black Box did not run", [
                "A newer %s was uploaded in this very moment. Press Restart, "
                "then that one runs." % SELF])
    except Exception as e:
        return report("Black Box did not run", [
            "%s cannot be emptied, so it could start again and again: %s."
            % (SELF, words(e)), "Please delete the line %s in %s."
            % (BY_HAND, HOST)])
    try:
        wait_ready()
        box = make_box(clean, (SELF,), SECTIONS)
        box['black_box'] = {'line_found_in': found}
        sizes = {f['name']: f['size'] for f in box['files']}
        for o in box['other_files']:    # the list too: without the line
            if o['name'] in found and o['kind'] == 'file':
                o['size'] = sizes[o['name']]
        lacks = missing(box)
        name = 'blackbox-PRIVATE-%s.json' % fresh_stamp(
            'blackbox-PRIVATE-%s.json', folder=CONFIG)
        write_new(os.path.join(CONFIG, name), wrap(box, ABOUT))
        show(os.path.join(CONFIG, name))
        lines = ["Your file: %s" % name,
                 "Open Machine, Root config. Right-click the file, press "
                 "Download. If you do not see it, click the refresh icon above "
                 "the list. Then drop it on the Ground Crew page.",
                 "It holds your settings. Do not post it."]
        if lacks:
            lines[:0] = ["Not everything could be read: %s is missing. Ground "
                         "Crew will tell you what to do." % ', '.join(lacks)]
    except Exception as e:
        name, lines = None, ["No data were saved: %s." % words(e)]
    lines += take_away()
    if name is None:
        lines.append("To try again, upload %s and add the line once more."
                     % SELF)
    report("Black Box is done" if name and not lacks else
           "Black Box is done, but something is missing" if name else
           "Black Box did not work", lines)


def report(title, lines):
    for t in [title + '.'] + lines:
        say(t)
    popup(title, lines)


COMMANDS['once'] = once
