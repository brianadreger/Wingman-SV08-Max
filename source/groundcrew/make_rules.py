#!/usr/bin/env python3
"""Writes rules.json: one row for every setting of Sovol's printer.cfg, and what
Ground Crew does when the owner's value is another one. The file is generated so
that no setting can be forgotten; it is committed so that it can be read."""
import configparser, json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
B = os.path.join(HERE, 'baseline')
HEADER = '#*# <---------------------- SAVE_CONFIG ---------------------->'


def parse(text):
    fc = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(';', '#'))
    fc.read_string('\n'.join(l.split('#', 1)[0] for l in text.split('\n')))
    return {s: dict(fc.items(s)) for s in fc.sections() if not s.startswith('include ')}


raw = open(os.path.join(B, 'printer.cfg'), encoding='utf-8').read()
stock = parse(raw.split(HEADER)[0])

# Wingman's value; None: the line goes away. strict: the direction in which an owner's
# value is stricter than ours. Then it is never overwritten: it is kept (Brian, 24 Dec),
# or, where KEEP has nothing for it, Ground Crew stops
WINGMAN = {
    'printer': {'max_velocity': '300', 'max_accel': '3000', 'minimum_cruise_ratio': '0.5', 'max_z_velocity': '15'},
    'tmc5160 stepper_x': dict({'interpolate': 'true', 'run_current': '1.8'}, **{o: None for o in stock['tmc5160 stepper_x'] if o.startswith('driver_')}),
    'tmc5160 stepper_y': dict({'interpolate': 'true', 'run_current': '1.8'}, **{o: None for o in stock['tmc5160 stepper_y'] if o.startswith('driver_')}),
    'tmc2209 stepper_z': {'stealthchop_threshold': '0'}, 'tmc2209 stepper_z1': {'stealthchop_threshold': '0'},
    'tmc2209 stepper_z2': {'stealthchop_threshold': '0'}, 'tmc2209 stepper_z3': {'stealthchop_threshold': '0'},
    'stepper_x': {'homing_speed': '50'}, 'stepper_y': {'homing_speed': '50'},
    'quad_gantry_level': {'speed': '200', 'retry_tolerance': '0.0075', 'retries': '10', 'max_adjust': '10'},
    'bed_mesh': {'speed': '300', 'probe_count': '49,49', 'fade_start': '0.6', 'split_delta_z': '0.01', 'move_check_distance': '3'},
    'resonance_tester': {'min_freq': None, 'max_freq': None},
    'input_shaper': {'damping_ratio_x': None, 'damping_ratio_y': None},
    # Sovol's 0.3 A goes: standing still the motor keeps its 0.8 A. That warms the print head before the zero (Brian, 30 Dec)
    'tmc2209 extruder': {'hold_current': None},
    'heater_bed': {'max_power': '0.8'}, 'idle_timeout': {'timeout': '7200'}}
STRICT = {('tmc5160 stepper_x', 'run_current'): 'lower', ('tmc5160 stepper_y', 'run_current'): 'lower', ('heater_bed', 'max_power'): 'lower',
          ('tmc2209 extruder', 'hold_current'): 'lower'}

# Kept as it is: any value, or down to this one. Not here: motor currents (too low loses steps)
KEEP = {('extruder', 'max_extrude_only_distance'): '50', ('extruder', 'max_extrude_cross_section'): '0.6',    # Wingman: loading 50 mm, the prime's wipe line 0.2 mm2
        ('extruder', 'max_temp'): '210'}      # the nozzle is cleaned at 200 C, and a heater goes a little above its target

# What Klipper uses if the line is missing, where that is stricter than Sovol's line (its
# extruder.py, heaters.py, verify_heater.py). To put Sovol's line back would loosen a limit: stop
MISSING = {('extruder', 'min_extrude_temp'): '170', ('extruder', 'max_extrude_only_distance'): '50', ('extruder', 'max_extrude_cross_section'): '0.64',
           ('verify_heater extruder', 'check_gain_time'): '20', ('verify_heater extruder', 'hysteresis'): '5',
           ('verify_heater heater_bed', 'check_gain_time'): '60', ('verify_heater heater_bed', 'hysteresis'): '5', ('verify_heater heater_bed', 'heating_gain'): '2'}

NUM, SHAPER = 'number', 'mzv zv ei 2hump_ei 3hump_ei smooth_mzv smooth_zv smooth_ei zvd'
MEASURED = {
    'extruder': {'rotation_distance': [NUM, 5.5, 7.5], 'control': ['word', 'pid'], 'pid_kp': [NUM, 1, 500], 'pid_ki': [NUM, .05, 100], 'pid_kd': [NUM, 1, 3000],
                 'pressure_advance': [NUM, 0, .2], 'pressure_advance_smooth_time': [NUM, .005, .2]},
    'heater_bed': {'control': ['word', 'pid'], 'pid_kp': [NUM, 1, 500], 'pid_ki': [NUM, .05, 100], 'pid_kd': [NUM, 1, 5000]},
    'input_shaper': {'shaper_type_x': ['word', SHAPER], 'shaper_type_y': ['word', SHAPER], 'shaper_type': ['word', SHAPER],
                     'shaper_freq_x': [NUM, 15, 150], 'shaper_freq_y': [NUM, 15, 150]},
    'probe_eddy_current eddy': {'z_offset': [NUM, .5, 6], 'reg_drive_current': [NUM, 8, 31], 'calibrate': ['table']}}
# Directions of the limits: 'lower' means that a lower value is the stricter one
SAFETY = {
    'temperature_sensor mcu_temp': {'max_temp': 'lower', 'min_temp': 'higher'}, 'temperature_sensor Host_temp': {'max_temp': 'lower', 'min_temp': 'higher'},
    'extruder': {'min_temp': 'higher', 'max_temp': 'lower', 'max_power': 'lower', 'min_extrude_temp': 'higher', 'max_extrude_only_distance': 'lower',
                 'max_extrude_cross_section': 'lower'},
    'heater_bed': {'min_temp': 'higher', 'max_temp': 'lower'},
    'verify_heater extruder': {'max_error': 'lower', 'check_gain_time': 'lower', 'hysteresis': 'lower', 'heating_gain': 'higher'},
    'verify_heater heater_bed': {'max_error': 'lower', 'check_gain_time': 'lower', 'hysteresis': 'lower', 'heating_gain': 'higher'},
    'heater_fan hotend_fan': {'max_power': 'higher', 'heater_temp': 'lower'}, 'heater_fan bed_fan': {'max_power': 'higher', 'heater_temp': 'lower'}}
for s in ('tmc2209 stepper_z', 'tmc2209 stepper_z1', 'tmc2209 stepper_z2', 'tmc2209 stepper_z3', 'tmc2209 extruder'):
    SAFETY[s] = {'run_current': 'lower'}
PLAIN = {
    'printer': 'max_z_accel square_corner_velocity', 'resonance_tester': 'accel_per_hz max_smoothing hz_per_sec probe_points',
    'probe_eddy_current eddy': 'vir_contact_speed', 'bed_mesh': 'horizontal_move_z algorithm mesh_min mesh_max fade_end scan_overshoot',
    'z_offset_calibration': 'z_hop z_hop_speed', 'quad_gantry_level': 'horizontal_move_z', 'homing_override': '',
    'stepper_x': 'homing_retract_dist homing_retract_speed', 'stepper_y': 'homing_retract_dist homing_retract_speed',
    'stepper_z': 'homing_speed homing_retract_dist homing_retract_speed second_homing_speed',
    'fan_generic fan0': 'max_power', 'fan_generic fan1': 'max_power', 'fan_generic fan2': 'max_power', 'fan_generic fan3': 'max_power',
    'output_pin main_led': 'value', 'heater_fan hotend_fan': 'kick_start_time', 'heater_fan bed_fan': 'kick_start_time', 'gcode_arcs': 'resolution',
    'idle_timeout': 'gcode', 'tmc5160 stepper_x': 'stealthchop_threshold', 'tmc5160 stepper_y': 'stealthchop_threshold', 'tmc2209 extruder': 'interpolate',
    'tmc2209 stepper_z': 'interpolate', 'tmc2209 stepper_z1': 'interpolate', 'tmc2209 stepper_z2': 'interpolate', 'tmc2209 stepper_z3': 'interpolate'}

rows = {}
for sec, opts in stock.items():
    rows[sec] = {}
    for o, v in opts.items():
        if o in WINGMAN.get(sec, {}):
            r = {'kind': 'wingman', 'value': WINGMAN[sec][o]}
            if (sec, o) in STRICT: r['strict'] = STRICT[sec, o]
            if (sec, o) == ('heater_bed', 'max_power'): r['keep'] = 'any'
        elif o == 'canbus_uuid': r = {'kind': 'id'}
        elif o == 'nozzle_diameter': r = {'kind': 'nozzle'}
        elif o in MEASURED.get(sec, {}): r = {'kind': 'measured', 'range': MEASURED[sec][o]}
        elif o in SAFETY.get(sec, {}): r = dict({'kind': 'safety', 'strict': SAFETY[sec][o]}, **({} if o.endswith('_current') else {'keep': KEEP.get((sec, o), 'any')}), **({'missing': MISSING[sec, o]} if (sec, o) in MISSING else {}))
        elif o in PLAIN.get(sec, '').split(): r = {'kind': 'plain'}
        else: r = {'kind': 'hardware'}
        rows[sec][o] = dict(r, stock=None if o == 'canbus_uuid' else v)
# Settings that Sovol's printer.cfg does not have, but that may be there
for sec, opts in WINGMAN.items():
    for o, v in opts.items(): rows[sec].setdefault(o, {'kind': 'wingman', 'value': v, 'stock': None})
for sec, opts in MEASURED.items():
    for o, v in opts.items(): rows[sec].setdefault(o, {'kind': 'measured', 'range': v, 'stock': None})
rules = {
    'about': 'One row for every setting of Sovol\'s printer.cfg 2.1.9. Written by make_rules.py',
    'rows': rows,
    'toolhead_sensor': {'section': 'temperature_sensor Toolhead_Temp', 'options': {'sensor_type': 'temperature_mcu', 'sensor_mcu': 'extra_mcu',
                        'min_temp': '0', 'max_temp': '100'}, 'lowest_max_temp': 70},
    # Added sections of these types are switched off and listed. Any other type stops
    'may_be_switched_off': ['gcode_macro', 'gcode_shell_command', 'temperature_sensor', 'respond', 'firmware_retraction', 'display_status', 'gcode_button',
                            'menu', 'neopixel', 'led', 'exclude_object', 'pause_resume', 'save_variables'],
    # An unknown option in these can be there to protect something: it stops
    'guarded_sections': ['verify_heater', 'heater_fan', 'idle_timeout', 'heater_bed', 'extruder', 'homing_override'],
    'harmless_options': ['instantaneous_corner_velocity', 'smooth_time', 'pwm_cycle_time', 'max_extrude_only_velocity', 'max_extrude_only_accel'],
}
cmds = set()
K = os.environ.get('GC_KLIPPY') or os.path.expanduser('~/klipper/klippy')          # Sovol's Klipper 2.1.9
if not os.path.isdir(K): sys.exit('Set GC_KLIPPY to the folder klippy of Sovol\'s Klipper 2.1.9')
for base, _, names in os.walk(K):
    for n in names:
        if n.endswith('.py'):
            t = open(os.path.join(base, n), encoding='utf-8', errors='replace').read()
            cmds |= set(re.findall(r"""register_(?:mux_)?command\(\s*['"]([A-Z0-9_.]+)['"]""", t)) | set(re.findall(r'def cmd_([A-Z][A-Z0-9_]*)\(', t))
            for m in re.findall(r'(?:handlers|commands|_cmds|cmds)\s*=\s*\[([^\]]+)\]', t): cmds |= set(re.findall(r"""['"]([A-Z][A-Z0-9_]+)['"]""", m))
macros = set()
for n in ('Macro.cfg', 'buffer_stepper.cfg', 'plr.cfg', 'chamber_hot.cfg', 'mainsail.cfg', 'timelapse.cfg', 'moonraker_obico_macros.cfg'):
    macros |= {m.upper() for m in re.findall(r'(?m)^\[gcode_macro ([^\]]+)\]', open(os.path.join(B, n), encoding='utf-8').read())}
from gcbuild import W
for n in sorted(os.listdir(W)):
    if n.endswith('.cfg') and n.startswith('SV08Max_'): macros |= {m.upper() for m in re.findall(r'(?m)^\[gcode_macro ([^\]]+)\]', open(os.path.join(W, n), encoding='utf-8').read())}
rules['commands'] = sorted(cmds | macros)
json.dump(rules, open(os.path.join(HERE, 'rules.json'), 'w'), indent=1, sort_keys=True)
count = {}
for s in rows.values():
    for r in s.values(): count[r['kind']] = count.get(r['kind'], 0) + 1
print(sum(count.values()), 'rows', count, len(rules['commands']), 'commands')
for s, o in rows.items(): print(s, '|', ', '.join('%s:%s' % (k, v['kind'][0]) for k, v in o.items()))
