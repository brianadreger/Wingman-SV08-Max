# sv08max_chamber.py | SV08 Max chamber heater control | 0.9.0
#
# What this file does
#   Klipper itself runs the heater element: [heater_generic chamber_outlet]
#   holds the OUTLET air (the bead just past the fins) at a target with its own
#   PID, max_temp shutdown and verify_heater check. This module decides what
#   that outlet target should be, runs the two duct fans, and enforces the
#   safety rules. It runs on a 0.5 s reactor timer, so it keeps working while
#   G-code is blocked in a heat wait.
#
# How the chamber is held (the "outer loop")
#   - Heat-up: the outlet target is outlet_target (80 C) and the duct fans run
#     at heatup_fan_speed until chamber air first reaches goal - band.
#   - Hold, hold_mode: steady (default, new in P2.7.0): a slow PI controller
#     trims the outlet target between goal + hold_min_offset and outlet_target
#     so the heater runs continuously at a low level. It starts from
#     goal + hold_start_offset. If chamber air rises to goal + band (a hot bed
#     can do that) the heat goes off until the air is back at the goal.
#     Why: on/off holding blows 80 C bursts past the toolhead every ~3 minutes,
#     and the Dec 20 test showed the eddy probe reading swinging with every
#     burst. Steady heat keeps the toolhead, the probe and the part steady.
#   - Hold, hold_mode: onoff (the P2.6.0 behaviour, kept as a fallback):
#     outlet target switches between a heat level and 0 with a band below the
#     goal (Rat Rig's outer loop). The heat level eases from outlet_target down
#     to goal + hold_offset as the air nears the goal.
#
# Safety rules (unchanged since P2.2.0)
#   - Heat is only requested while both duct fans read at least min_rpm. A low
#     fan cuts the heat at the next check; if it stays low for stall_time the
#     session ends.
#   - Chamber air at air_cutoff with any outlet target shuts Klipper down.
#   - Outlet heat this module did not request shuts Klipper down, except for an
#     outlet PID_CALIBRATE that CHAMBER_FANS_READY authorised just before.
#     During that tune, the first low fan reading shuts Klipper down.
#   - A session ends when its print ends, when a manual session reaches
#     manual_hours, or when a wait times out. Only the 30-minute pause
#     heat-off (CHAMBER_SET S=0 SAVE=1) keeps a goal for CHAMBER_RESUME.
#
# Toolhead board protection (P2.8.0, driven by sv08max_print.py)
#   sv08max_print.py watches the toolhead board. When it is too hot during a
#   print it sets a cap here: a lower goal, or 0 (chamber heat off). The cap
#   holds for the rest of that print: CHAMBER_SET, M141/M191 and
#   CHAMBER_RESUME can lower the goal further but never raise it above the
#   cap, and with a cap of 0 they cannot restart chamber heat. Refusals are
#   console messages, never errors, so a print is not stopped by them. The
#   cap ends when the print ends (or when the next file is loaded).
#   Loading or clearing a file also ends the last file's chamber heat and its
#   saved RESUME goal at once (file_reset); a manual pre-heat goes on.
#   New chamber heat (CHAMBER_SET from off, CHAMBER_RESUME) is refused while
#   the board is at its heat-off level or has no valid reading. Outlet
#   tuning is idle-only, refused in the same cases, and a running tune that
#   protection has to stop shuts Klipper down: the native tuner sets its own
#   target again, so zeroing the target would not stop it (Astra, P2.8.0).
#
# Reporting
#   A manual session (CHAMBER_HEATER_ON / M141 outside a print) prints one
#   heat-up line per minute until the goal is reached. During a print,
#   sv08max_print.py prints a combined bed/chamber/hotend line instead.
#
# Heat soak, which used to live here, moved to sv08max_print.py in P2.7.0
# because it now runs for every print, not only chamber prints.
#
# It uses public heater, sensor and fan methods only, and never replaces the
# heater's control object.
#
# Install: copy to ~/klipper/klippy/extras/sv08max_chamber.py
# Settings: [sv08max_chamber] in SV08Max_Chamber.cfg (every option documented
# there).
#
# Credits: the outer-loop idea and the heat-up/hold temperatures follow RatOS
# (Rat Rig). This file may be distributed under the terms of the GNU GPLv3
# license.
import logging

VERSION = '0.9.0'
PRINT_STATES = ('printing', 'paused')
TICK = 0.5            # seconds between checks
TUNE_WINDOW = 5.      # seconds a FANS_READY authorises an outlet PID_CALIBRATE
STARTUP_DELAY = 10.              # s after ready: Mainsail listens again by then
NO_GUARD = ("SV08Max_Print.cfg is not loaded, so nothing checks the toolhead "
            "board. At the top of printer.cfg, add [include SV08Max_Print.cfg] "
            "and restart Klipper.")
HOLD_TIME = 30.       # seconds FANS_READY keeps the fans running
HOLD_MODES = {'steady': 'steady', 'onoff': 'onoff'}
REPORT_EVERY = 60.    # seconds between manual heat-up lines
PROTECT_END = 'toolhead board protection'   # message of a protection heat-off


class ChamberSupervisor:
    cmd_CHAMBER_SET_help = (
        "Set the chamber air goal in C. S=0 turns chamber heat off. "
        "LOWER_ONLY=1 only lowers an active goal.")
    cmd_CHAMBER_WAIT_help = (
        "Wait for chamber air to reach the goal with both duct fans running. "
        "Ends chamber heat and fails after TIMEOUT minutes.")
    cmd_CHAMBER_RESUME_help = (
        "Restore the chamber goal saved by the pause heat-off into the paused "
        "print, and wait. CLEAR=1 discards it.")
    cmd_CHAMBER_FANS_READY_help = (
        "Start both duct fans, wait until both reach min_rpm, and authorize "
        "an outlet PID_CALIBRATE.")

    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        self.heater_name = config.get('heater')
        self.sensor_name = config.get('air_sensor')
        self.fan_names = config.getlist('fans')
        self.fan_speed = config.getfloat('fan_speed', minval=0.1, maxval=1.)
        self.heatup_fan_speed = config.getfloat(
            'heatup_fan_speed', self.fan_speed, minval=0.1, maxval=1.)
        self.outlet_target = config.getfloat('outlet_target', above=0.)
        self.max_goal = config.getfloat('max_goal', above=0.)
        self.band = config.getfloat('band', 1., minval=0.)
        self.hold_offset = config.getfloat('hold_offset', 15., minval=0.)
        self.hold_window = config.getfloat('hold_window', 3., above=0.)
        self.air_cutoff = config.getfloat('air_cutoff', self.max_goal + 3.,
                                          above=self.max_goal)
        self.min_rpm = config.getfloat('min_rpm', above=0.)
        self.spinup_time = config.getfloat('spinup_time', 10., minval=3.)
        self.stall_time = config.getfloat('stall_time', 8., minval=3.)
        self.cooldown_temp = config.getfloat('cooldown_temp', 35., above=0.)
        self.manual_hours = config.getfloat('manual_hours', 2., above=0.)
        self.wait_minutes = config.getfloat('wait_minutes', 60., above=0.)
        self.config_version = config.get('config_version', 'none')
        # Steady hold (hold_mode: steady). See SV08Max_Chamber.cfg for each.
        self.hold_mode = config.getchoice('hold_mode', HOLD_MODES, 'steady')
        self.hold_start_offset = config.getfloat('hold_start_offset', 12.,
                                                 minval=0.)
        self.hold_min_offset = config.getfloat('hold_min_offset', 2.,
                                               minval=0.)
        self.hold_kp = config.getfloat('hold_kp', 5., minval=0.)
        self.hold_ti = config.getfloat('hold_ti_minutes', 20., above=0.) * 60.
        self.hold_update = config.getfloat('hold_update_seconds', 10.,
                                           minval=1., maxval=60.)
        if self.hold_min_offset > self.hold_start_offset:
            raise config.error("sv08max_chamber: hold_min_offset must not "
                               "exceed hold_start_offset")
        # Steady-hold state
        self.reached = False      # chamber air has reached goal - band
        self.hold_i = 0.          # integral term, C of outlet target
        self.hold_out = 0.        # last steady outlet target, C
        self.hold_next = 0.       # next steady update time
        self.hold_off = False     # off because chamber air >= goal + band
        self.hold_last = 0.       # time of the last steady update
        self.waiting = False      # a CHAMBER_WAIT is reporting
        self.next_report = 0.
        self.started = 0.
        self.goal = 0.
        self.mode = 'off'
        self.last_set = 0.
        self.expires = 0.
        self.message = ''
        self.resume_goal = 0.
        self.fans_on = False
        self.fans_on_since = 0.
        self.low_since = {}
        self.heated = False
        self.heatup = False
        self.paused_for_fans = False
        self.hold_until = 0.
        self.tune_until = 0.
        self.tuning = False
        self.stopped = False
        self.cap = None           # toolhead protection: goal ceiling, 0 = off
        self.guard = None         # set by sv08max_print; none = no heat (P2.15.2)
        self.heater = self.sensor = self.print_stats = None
        self.fans = []
        printer.register_event_handler('klippy:connect', self._connect)
        printer.register_event_handler('klippy:ready', self._ready)
        printer.register_event_handler('klippy:shutdown', self._stop)
        printer.register_event_handler('gcode:request_restart',
                                       self._request_restart)
        for name in ('CHAMBER_SET', 'CHAMBER_WAIT', 'CHAMBER_RESUME',
                     'CHAMBER_FANS_READY'):
            self.gcode.register_command(
                name, getattr(self, 'cmd_' + name),
                desc=getattr(self, 'cmd_%s_help' % name))

    # Startup and shutdown
    def _connect(self):
        lookup = self.printer.lookup_object
        self.heater = lookup('heaters').lookup_heater(self.heater_name)
        self.sensor = lookup('temperature_sensor ' + self.sensor_name)
        self.fans = [(n, lookup('fan_generic ' + n)) for n in self.fan_names]
        self.print_stats = lookup('print_stats', None)
        max_temp = getattr(self.heater, 'max_temp', None)
        if max_temp is not None and self.outlet_target >= max_temp:
            raise self.printer.config_error(
                "sv08max_chamber: outlet_target %.0f must be below "
                "%s max_temp %.0f" % (self.outlet_target, self.heater_name,
                                      max_temp))

    def _ready(self):
        logging.info("sv08max_chamber %s, SV08Max_Chamber.cfg %s",
                     VERSION, self.config_version)
        now = self.reactor.monotonic()
        self.reactor.register_timer(self._tick, now + TICK)
        self.reactor.register_timer(self._startup_notes, now + STARTUP_DELAY)

    def _startup_notes(self, eventtime):
        # Not at ready: Mainsail does not listen yet then (P2.15.4)
        if self.config_version != VERSION:
            self.gcode.respond_raw(
                "!! sv08max_chamber.py is %s but SV08Max_Chamber.cfg is %s. "
                "Copy both from the same release."
                % (VERSION, self.config_version))
        if self.guard is None:
            self.gcode.respond_raw("!! Chamber heat is refused: " + NO_GUARD)
        return self.reactor.NEVER

    def _stop(self):
        self.stopped = True
        self.heatup = False
        self.reached = False
        self.goal = 0.
        self.mode = 'off'
        self.resume_goal = 0.
        self.cap = None

    def _request_restart(self, print_time):
        # Klipper's heaters module also turns every heater off here.
        self._stop()

    # Helpers
    def _printing(self, eventtime):
        if self.print_stats is None:
            return False
        state = self.print_stats.get_status(eventtime).get('state')
        return state in PRINT_STATES

    def _air(self, eventtime):
        return self.sensor.get_temp(eventtime)[0]

    def _rpms(self, eventtime):
        rpms = {}
        for name, obj in self.fans:
            rpm = obj.get_status(eventtime).get('rpm')
            rpms[name] = rpm if rpm is not None else 0.
        return rpms

    def _autotune_active(self):
        # PID_CALIBRATE swaps the heater's controller for ControlAutoTune
        # for the whole tune (Sovol pid_calibrate.py, set_control).
        control = getattr(self.heater, 'control', None)
        return type(control).__name__ == 'ControlAutoTune'

    def _heat_level(self, air):
        # Outlet target while heating: outlet_target far from the goal,
        # easing to goal + hold_offset at the goal. Whole degrees.
        top = self.outlet_target
        if self.hold_offset <= 0.:
            return top
        hold = min(top, self.goal + self.hold_offset)
        frac = min(1., max(0., (self.goal - air) / self.hold_window))
        return float(round(hold + (top - hold) * frac))

    def _hold_reset(self, now):
        # Start (or restart after a goal change) the steady hold from
        # goal + hold_start_offset with no integral history.
        self.hold_i = 0.
        self.hold_out = self.goal + self.hold_start_offset
        self.hold_next = now
        self.hold_last = 0.
        self.hold_off = False

    def _steady(self, now, air):
        # Steady hold: PI on chamber air, output = outlet target.
        # Off at goal + band (a hot bed can push the air up), back on once
        # the air is down at the goal. Updated every hold_update seconds and
        # rounded to 0.5 C so Klipper's outlet PID sees calm targets.
        goal = self.goal
        if air >= goal + self.band:
            self.hold_off = True
        elif self.hold_off and air <= goal:
            self.hold_off = False
            self.hold_next = now
            self.hold_last = 0.
        if self.hold_off:
            return 0.
        if now < self.hold_next:
            return self.hold_out
        dt = now - self.hold_last if self.hold_last else 0.
        self.hold_last = now
        self.hold_next = now + self.hold_update
        err = goal - air
        lo = goal + self.hold_min_offset
        hi = self.outlet_target
        base = goal + self.hold_start_offset
        i_new = self.hold_i + self.hold_kp / self.hold_ti * err * dt
        u = base + self.hold_kp * err + i_new
        # Anti-windup: drop this step's integration if it would push the
        # output further past a limit.
        if (u > hi and err > 0.) or (u < lo and err < 0.):
            i_new = self.hold_i
            u = base + self.hold_kp * err + i_new
        self.hold_i = i_new
        self.hold_out = round(min(hi, max(lo, u)) * 2.) / 2.
        return self.hold_out

    def _low_fans(self, rpms):
        return sorted(n for n, rpm in rpms.items() if rpm < self.min_rpm)

    def _fan_text(self, rpms):
        return ", ".join("%s %.0f RPM" % (n, r) for n, r in sorted(rpms.items()))

    def _run_speed(self):
        return self.heatup_fan_speed if self.heatup else self.fan_speed

    def _set_fans(self, on, eventtime):
        if on and not self.fans_on:
            self.fans_on_since = eventtime
        if not on:
            self.low_since.clear()
        self.fans_on = on
        speed = self._run_speed() if on else 0.
        for name, obj in self.fans:
            if obj.get_status(eventtime).get('speed') != speed:
                obj.fan.set_speed(speed)

    def _apply(self, target):
        self.heater.set_temp(target)
        self.last_set = target
        if target > 0.:
            self.heated = True

    def _end(self, message, keep_resume=False):
        self._apply(0.)
        self.heatup = False
        self.reached = False
        self.goal = 0.
        self.mode = 'off'
        self.message = message
        self.paused_for_fans = False
        if not keep_resume:
            self.resume_goal = 0.

    def _shutdown(self, reason):
        self.message = reason
        self._stop()
        logging.error("sv08max_chamber: %s", reason)
        self.printer.invoke_shutdown(
            "Chamber: %s. Klipper shut down to stop the heater." % (reason,))

    def _start(self, goal, now, heatup=True):
        # Heat-up fan speed only for a session that starts from off, and
        # never for a resume. A goal change inside a session keeps the
        # current phase.
        air = self._air(now)
        if self.goal <= 0.:
            self.heatup = heatup and air < goal - self.band
            self.started = now
            self.next_report = now + REPORT_EVERY
        if goal != self.goal:
            # New or changed goal: restart the hold. The same goal set again
            # (START_PRINT after a manual pre-heat) keeps the hold running.
            self.goal = goal
            self.reached = air >= goal - self.band
            self._hold_reset(now)
        self.message = ''
        self.resume_goal = 0.
        if self._printing(now):
            self.mode = 'print'
        else:
            self.mode = 'manual'
            self.expires = now + self.manual_hours * 3600.
        self._set_fans(True, now)
        if self._air(now) >= goal:
            self._apply(0.)

    # Timer
    def _tick(self, eventtime):
        if self.stopped or self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            self._check(eventtime)
        except Exception:
            logging.exception("sv08max_chamber failed")
            self._shutdown("sv08max_chamber error, see klippy.log")
            return self.reactor.NEVER
        if self.stopped:
            return self.reactor.NEVER
        return eventtime + TICK

    def _check(self, now):
        temp, target = self.heater.get_temp(now)
        air = self._air(now)
        rpms = self._rpms(now)
        low = self._low_fans(rpms)
        # 0. A native outlet tune while a chamber goal is live is never
        #    allowed, whatever the target (the PID_CALIBRATE macro refuses
        #    it; only a renamed base command can get here). Checked before
        #    the ownership test below, which would otherwise treat a tune
        #    target equal to our last request as ours (Astra, P2.2.0).
        autotune = self._autotune_active()
        if autotune and self.goal > 0.:
            self._shutdown("outlet PID tune started during a chamber session")
            return
        if autotune and self._printing(now):
            self._shutdown("outlet PID tune running during a print")
            return
        # 1. Any outlet target: decide who owns it, then act on faults.
        if target > 0.:
            self.heated = True
            owned = self.goal > 0. and target == self.last_set
            if owned or not autotune:
                self.tuning = False
            elif self.tuning or now < self.tune_until:
                self.tuning = True
                self.tune_until = 0.
            if air >= self.air_cutoff:
                self._shutdown("chamber air %.1f C reached the %.0f C cutoff"
                               % (air, self.air_cutoff))
                return
            if owned:
                if low:
                    # Cut our own heat now. The session ends below if the
                    # fan stays low for stall_time.
                    self._apply(0.)
                    target = 0.
                    if not self.paused_for_fans:
                        self.paused_for_fans = True
                        self.gcode.respond_raw(
                            "!! Chamber heat paused: %s below %.0f RPM"
                            % (", ".join(low), self.min_rpm))
            elif self.tuning:
                if low:
                    self._shutdown("%s below %.0f RPM during outlet tuning"
                                   % (", ".join(low), self.min_rpm))
                    return
            else:
                self._shutdown("outlet target %.0f C was set outside chamber "
                               "control" % (target,))
                return
        else:
            if self.tuning:
                self.tuning = False
                self.tune_until = 0.
                self.hold_until = 0.
            if self.goal and target != self.last_set:
                # An outside command zeroed the outlet.
                self._end("outlet turned off by another command")
                self.gcode.respond_info("Chamber control stopped: outlet "
                                        "turned off by another command")
        if self.paused_for_fans and not low:
            self.paused_for_fans = False
        # 2. Fan health for ending an unpowered session. Spin-up grace only
        #    delays this decision; it never allows heat.
        if self.fans_on and now - self.fans_on_since >= self.spinup_time:
            for name, rpm in rpms.items():
                if rpm < self.min_rpm:
                    self.low_since.setdefault(name, now)
                else:
                    self.low_since.pop(name, None)
            stalled = [n for n, t in self.low_since.items()
                       if now - t >= self.stall_time]
            if stalled and self.resume_goal:
                self.resume_goal = 0.
                self.gcode.respond_raw(
                    "!! Chamber resume cancelled: %s below %.0f RPM"
                    % (", ".join(sorted(stalled)), self.min_rpm))
            if stalled and self.goal:
                reason = ("%s below %.0f RPM for %.0f s"
                          % (", ".join(sorted(stalled)), self.min_rpm,
                             self.stall_time))
                self._end(reason)
                self.gcode.respond_raw("!! Chamber heat off: %s" % (reason,))
        # 3. Session ownership follows the print state. A saved resume goal
        #    and a toolhead protection cap only live while their print is
        #    printing or paused.
        if self.resume_goal and not self._printing(now):
            self.resume_goal = 0.
        if self.cap is not None and not self._printing(now):
            self.cap = None
        if self.goal:
            if self._printing(now):
                self.mode = 'print'
            elif self.mode == 'print':
                self._end("print ended")
                self.gcode.respond_info("Print ended. Chamber heat off.")
            elif now >= self.expires:
                self._end("manual session ended after %.1f h"
                          % (self.manual_hours,))
                self.printer.lookup_object('heaters').turn_off_all_heaters()
                self.gcode.respond_info(
                    "Manual chamber session reached %.1f h. All heaters off."
                    % (self.manual_hours,))
        # 4. Fans: on for a session, while the heater has a target, during a
        #    tune hold, and after any heating until a valid outlet reading is
        #    below cooldown_temp.
        _, target = self.heater.get_temp(now)
        if self.heatup and (not self.goal or air >= self.goal - self.band):
            self.heatup = False
        if self.heated and target <= 0. and 0. < temp < self.cooldown_temp:
            self.heated = False
        want_fans = (self.goal > 0. or target > 0. or now < self.hold_until
                     or self.heated)
        self._set_fans(want_fans, now)
        # 5. Hold chamber air at the goal. Heat only with both fans up.
        if not self.goal:
            return
        if not self.reached and air >= self.goal - self.band:
            self.reached = True
            self._hold_reset(now)
            if self.mode == 'manual' and not self.waiting:
                self.gcode.respond_info(
                    "Chamber goal reached in %.1f min: air %.1f C, goal %.0f C"
                    % ((now - self.started) / 60., air, self.goal))
        if self.hold_mode == 'steady' and self.reached:
            want = self._steady(now, air)
        else:
            level = (self.outlet_target if self.hold_mode == 'steady'
                     else self._heat_level(air))
            want = self.last_set
            if air < self.goal - self.band:
                want = level
            elif air >= self.goal:
                want = 0.
            elif want > 0.:
                want = level
        if want > 0. and low:
            want = 0.
        if want != target:
            self._apply(want)
        # 6. One heat-up line per minute for a manual session.
        if (self.mode == 'manual' and not self.reached and not self.waiting
                and now >= self.next_report):
            self.next_report = now + REPORT_EVERY
            self.gcode.respond_info(
                "Chamber heat-up %.0f min: air %.1f C, goal %.0f C, outlet "
                "%.1f C (target %.0f C), duct fans %.0f%%"
                % ((now - self.started) / 60., air, self.goal, temp, want,
                   self._run_speed() * 100.))

    # G-code commands
    def cmd_CHAMBER_SET(self, gcmd):
        goal = gcmd.get_float('S', minval=0.)
        lower_only = gcmd.get_int('LOWER_ONLY', 0)
        quiet = gcmd.get_int('QUIET', 0)
        save = gcmd.get_int('SAVE', 0)
        now = self.reactor.monotonic()
        if lower_only:
            if self.goal and goal < self.goal:
                if goal <= 0.:
                    self._end('')
                    gcmd.respond_info("Chamber heat off")
                else:
                    self.goal = goal
                    self.reached = self._air(now) >= goal - self.band
                    self._hold_reset(now)
                    gcmd.respond_info("Chamber air goal lowered to %.0f C"
                                      % (goal,))
            else:
                gcmd.respond_info("Chamber goal unchanged (LOWER_ONLY)")
            return
        if goal <= 0.:
            self.tune_until = 0.
            was_on = self.goal > 0.
            saved = self.goal if (save and was_on) else 0.
            self._end('', keep_resume=bool(save))
            if saved:
                self.resume_goal = saved
            if was_on or not quiet:
                gcmd.respond_info(
                    "Chamber heat off%s. Duct fans cool down automatically."
                    % (" (goal %.0f C kept for RESUME)" % (saved,)
                       if saved else ""))
            return
        if goal > self.max_goal:
            gcmd.respond_info("Chamber goal %.0f C capped at %.0f C"
                              % (goal, self.max_goal))
            goal = self.max_goal
        goal = self._capped(gcmd, goal)
        if goal <= 0. or self._refused(gcmd, now):
            return
        self._start(goal, now)
        fans = ("%.0f%%" % (self.fan_speed * 100.,) if not self.heatup else
                "%.0f%% until the goal, then %.0f%%"
                % (self.heatup_fan_speed * 100., self.fan_speed * 100.))
        limit = ("" if self.mode == 'print' else
                 " Manual session ends in %.1f h." % (self.manual_hours,))
        if self.hold_mode == 'steady':
            ease = (" until the goal, then held steady from %.0f C"
                    % (goal + self.hold_start_offset,))
        else:
            hold = min(self.outlet_target, goal + self.hold_offset)
            ease = ("" if hold >= self.outlet_target or self.hold_offset <= 0.
                    else ", easing to %.0f C near the goal" % (hold,))
        gcmd.respond_info(
            "Chamber air goal %.0f C (now %.1f C). Duct fans at %s; heat "
            "starts once both read %.0f RPM, outlet target %.0f C%s.%s"
            % (goal, self._air(now), fans, self.min_rpm,
               self.outlet_target, ease, limit))

    def _wait(self, gcmd, timeout):
        self.waiting = True
        try:
            self._wait_loop(gcmd, timeout)
        finally:
            self.waiting = False

    def _wait_loop(self, gcmd, timeout):
        now = start = next_report = self.reactor.monotonic()
        while True:
            if self.printer.is_shutdown():
                raise gcmd.error("Chamber wait ended by shutdown")
            if not self.goal:
                if (self.cap is not None and self.cap <= 0.
                        and self.message == PROTECT_END
                        and self._printing(now)):
                    # Heat-off by toolhead protection during a print: the
                    # print goes on without chamber heat, the same as for a
                    # new M191 (Astra, P2.8.0). Fan faults, timeouts and
                    # shutdowns still fail the wait.
                    gcmd.respond_raw("!! Chamber wait ended: chamber heat is "
                                     "off for the rest of this print "
                                     "(toolhead board protection). The print "
                                     "goes on.")
                    return
                raise gcmd.error("Chamber wait failed: chamber heat is off%s"
                                 % ((": " + self.message)
                                    if self.message else ""))
            air = self._air(now)
            low = self._low_fans(self._rpms(now))
            if air >= self.goal - self.band and not low:
                if self.heatup:
                    # Drop to fan_speed before G-code moves on to printing.
                    self.heatup = False
                    self._set_fans(True, now)
                gcmd.respond_info("Chamber air %.1f C, goal %.0f C reached"
                                  % (air, self.goal))
                return
            if now - start >= timeout * 60.:
                want = self.goal - self.band
                self._end("wait timed out")
                raise gcmd.error(
                    "Chamber air %.1f C did not reach %.0f C within %.0f min."
                    " Chamber heat off." % (air, want, timeout))
            if now >= next_report:
                gcmd.respond_info("Chamber air %.1f C, waiting for %.0f C"
                                  % (air, self.goal - self.band))
                next_report = now + 60.
            now = self.reactor.pause(now + TICK)

    def cmd_CHAMBER_WAIT(self, gcmd):
        timeout = gcmd.get_float('TIMEOUT', self.wait_minutes, above=0.)
        if not self.goal:
            gcmd.respond_info("No chamber goal set. Not waiting.")
            return
        self._wait(gcmd, timeout)

    def cmd_CHAMBER_RESUME(self, gcmd):
        goal = self.resume_goal
        self.resume_goal = 0.
        if goal <= 0. or gcmd.get_int('CLEAR', 0):
            return
        now = self.reactor.monotonic()
        state = (self.print_stats.get_status(now).get('state')
                 if self.print_stats is not None else None)
        if state != 'paused':
            gcmd.respond_info("Saved chamber goal discarded: no paused print")
            return
        goal = self._capped(gcmd, goal)
        if goal <= 0. or self._refused(gcmd, now):
            return
        self._start(goal, now, heatup=False)
        gcmd.respond_info("Chamber air goal %.0f C restored for resume"
                          % (goal,))
        self._wait(gcmd, self.wait_minutes)

    def _tune_check(self, gcmd, now):
        """Outlet tuning is for an idle printer with a healthy toolhead
        board reading only (Astra, P2.8.0)."""
        why = None
        if self._printing(now):
            why = "a print is running or paused"
        elif self.goal > 0. or self.resume_goal > 0.:
            why = "chamber heat is on (CHAMBER_HEATER_OFF first)"
        elif self.cap is not None:
            why = "chamber heat is limited by toolhead board protection"
        else:
            why = self._guard_text(now)
        if why:
            self.hold_until = 0.
            self.tune_until = 0.
            raise gcmd.error("Outlet tuning refused: %s" % (why,))

    def cmd_CHAMBER_FANS_READY(self, gcmd):
        now = start = self.reactor.monotonic()
        self._tune_check(gcmd, now)
        air = self._air(now)
        if air >= self.air_cutoff:
            raise gcmd.error("Chamber air %.1f C is at or above the %.0f C "
                             "cutoff" % (air, self.air_cutoff))
        self.hold_until = now + HOLD_TIME
        self.tune_until = 0.
        self._set_fans(True, now)
        while True:
            if self.printer.is_shutdown():
                raise gcmd.error("Stopped by shutdown")
            rpms = self._rpms(now)
            air = self._air(now)
            if air >= self.air_cutoff:
                self.hold_until = 0.
                raise gcmd.error("Chamber air %.1f C reached the %.0f C "
                                 "cutoff" % (air, self.air_cutoff))
            self._tune_check(gcmd, now)
            if not self._low_fans(rpms):
                self.tune_until = now + TUNE_WINDOW
                gcmd.respond_info("Duct fans at %.0f%%: %s"
                                  % (self._run_speed() * 100.,
                                     self._fan_text(rpms)))
                return
            if now - start >= self.spinup_time:
                self.hold_until = 0.
                raise gcmd.error("Duct fans did not reach %.0f RPM: %s"
                                 % (self.min_rpm, self._fan_text(rpms)))
            now = self.reactor.pause(now + TICK)

    # API for sv08max_print.py
    def ready(self, eventtime):
        """(ready, chamber air, goal, message). Ready means chamber air is
        at goal - band with both duct fans up, the same test CHAMBER_WAIT
        uses."""
        air = self._air(eventtime)
        if not self.goal:
            return False, air, 0., self.message
        low = self._low_fans(self._rpms(eventtime))
        return (air >= self.goal - self.band and not low), air, self.goal, ''

    def set_guard(self, guard):
        """guard(eventtime) returns why new chamber heat must be refused
        (toolhead board too hot or without a valid reading), or None. Called
        while Klipper connects. Without it all new heat is refused."""
        self.guard = guard

    def _guard_text(self, now):
        if self.guard is None:
            # P2.15.2 (Astra): with the Print file left out nothing checks the
            # toolhead board or the printer, and that counted as a yes.
            return NO_GUARD
        try:
            return self.guard(now)
        except Exception:
            logging.exception("sv08max_chamber: protection check failed")
            return "the toolhead board protection check failed"

    def _refused(self, gcmd, now):
        """True if new chamber heat is refused. Only a session starting from
        off is checked: a running one keeps protection's own rules (a
        dropout has its 10 s allowance). A message, not an error, so a print
        file keeps printing."""
        if self.goal > 0.:
            return False
        why = self._guard_text(now)
        if not why:
            return False
        self.message = "refused: " + why
        gcmd.respond_raw("!! Chamber heat refused: %s" % (why,))
        return True

    def _capped(self, gcmd, goal):
        """A requested goal, limited by the toolhead protection cap of this
        print. 0 means chamber heat stays off. Never an error: a print that
        sends M141/M191 keeps printing."""
        if self.cap is None or goal <= self.cap:
            return goal
        if self.cap <= 0.:
            gcmd.respond_raw("!! Chamber heat stays off for the rest of this "
                             "print (toolhead board protection)")
            return 0.
        gcmd.respond_raw("!! Chamber goal %.0f C held at %.0f C for the rest "
                         "of this print (toolhead board protection)"
                         % (goal, self.cap))
        return self.cap

    def protect_base(self):
        """The goal toolhead protection works from: the active goal, else
        the goal saved for RESUME, never above the cap. 0 = no chamber
        heat to lower."""
        goal = self.goal if self.goal > 0. else self.resume_goal
        if self.cap is not None:
            goal = min(goal, self.cap)
        return max(0., goal)

    def protect_cap(self, goal, reason):
        """Toolhead board protection during a print: cap the chamber goal
        at this value for the rest of the print (0 = chamber heat off). Only
        ever lowers: an existing lower goal or cap is kept, and heat is never
        restarted. Outside a print (a manual session) only goal 0 acts: it
        ends the session. Returns True if anything was lowered or the cap
        was set. A cap set above the goal in use changes no heat, so it is
        left to the caller to report."""
        now = self.reactor.monotonic()
        goal = max(0., goal)
        if goal <= 0. and self._autotune_active():
            # Native outlet tune: it owns the target and would set it again.
            self._shutdown("outlet PID tune stopped by toolhead board "
                           "protection: %s" % (reason,))
            return True
        printing = self._printing(now)
        if not printing and goal > 0.:
            return False
        capped = lowered = False
        if printing and (self.cap is None or goal < self.cap):
            self.cap = goal
            capped = True
        if self.resume_goal > goal:
            self.resume_goal = goal
            lowered = True
        if self.goal > goal:
            lowered = True
            if goal <= 0.:
                self._end(PROTECT_END)
                self.gcode.respond_raw(
                    "!! Chamber heat OFF%s: %s. Duct fans keep running to "
                    "cool down." % (" for the rest of this print" if printing
                                    else "", reason))
                return True
            self.goal = goal
            self.reached = self._air(now) >= goal - self.band
            self._hold_reset(now)
        if lowered or (capped and goal <= 0.):
            self.gcode.respond_raw(
                "!! Chamber goal lowered to %.0f C for the rest of this print: "
                "%s" % (goal, reason) if goal > 0. else
                "!! Chamber heat stays off for the rest of this print: %s"
                % (reason,))
        return lowered or capped

    def file_reset(self):
        """Sovol's virtual_sdcard loaded or cleared a file (sv08max_print
        passes the event on). Heat a print asked for ends with its file: the
        next file can be printing before this module's timer has seen the
        old one stop (Astra, P2.8.1). A manual session is not the file's and
        goes on, so a pre-heat carries into the first print."""
        if self.mode == 'print':
            was_on = self.goal > 0.
            self._end("the print's file was replaced or cleared")
            if was_on:
                self.gcode.respond_info("Chamber heat off: the print's file "
                                        "was replaced or cleared")
        self.resume_goal = 0.
        self.clear_cap()

    def clear_cap(self):
        """A new print starts without a cap (called by sv08max_print)."""
        self.cap = None

    def get_status(self, eventtime):
        remaining = 0.
        if self.mode == 'manual':
            remaining = max(0., self.expires - eventtime)
        return {'goal': self.goal, 'mode': self.mode, 'band': self.band,
                'outlet_target': self.outlet_target,
                'hold_offset': self.hold_offset,
                'hold_window': self.hold_window,
                'fan_speed': self.fan_speed, 'fans_on': self.fans_on,
                'heatup_fan_speed': self.heatup_fan_speed,
                'heatup': self.heatup,
                'hold_mode': self.hold_mode, 'holding': self.reached,
                'hold_target': self.hold_out if self.reached else 0.,
                'max_goal': self.max_goal, 'min_rpm': self.min_rpm,
                'air_cutoff': self.air_cutoff, 'heated': self.heated,
                'manual_remaining': round(remaining),
                'resume_goal': self.resume_goal,
                'tuning': self.tuning or self._autotune_active(),
                'protect_cap': self.cap,
                'message': self.message,
                'version': VERSION, 'config_version': self.config_version}


def load_config(config):
    # P2.15.0: the files got new names. With the old ones still included, two
    # copies of the same commands would load; say so in plain words.
    for old in ('sv08_print', 'chamber_supervisor'):
        if config.has_section(old):
            raise config.error(
                "Old and new Wingman files are both loaded. At the top of "
                "printer.cfg, remove or put a # in front of the lines "
                "[include SV08_Print.cfg], [include SV08_Chamber.cfg], "
                "[include SV08_Macros.cfg] and [include SV08_Macros_Stock.cfg]"
                ". Keep the ones that start with SV08Max_.")
    return ChamberSupervisor(config)
