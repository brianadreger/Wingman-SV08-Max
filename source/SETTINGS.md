# SV08 Max chamber + print assistant | Settings reference | 0.9.0

Generated from the comment blocks in the config files. Every setting
is shown with the value shipped in this release.

## [sv08max_chamber] in SV08Max_Chamber.cfg

Chamber heater control. Only used by prints that set a chamber temperature.

**config_version** = `0.9.0`  
Release of this file.  
Must match sv08max_chamber.py. CHAMBER_STATUS shows both.  

**heater** = `chamber_outlet`  
The Klipper heater that warms the chamber air.  
Do not change.  

**air_sensor** = `chamber_air`  
The sensor the chamber goal is measured on.  
Do not change.  

**fans** = `chamber_in, chamber_out`  
The two duct fans, run only by this module.  
Do not change.  

### Settings most people touch

**fan_speed** = `0.35`  
Duct fan speed while holding and printing, and for cooldown.  
Units: 0-1 (0.35 = 35%) | Default: 0.35 | Range: 0.1-1  
Higher moves more air (a more even chamber, slightly more cooling on the  
part); lower is quieter. Re-tune the outlet PID if you change it a lot.  

**heatup_fan_speed** = `0.50`  
Duct fan speed during heat-up only.  
Units: 0-1 | Default: same as fan_speed | Range: 0.1-1  
Runs from the start of a session until chamber air first reaches  
goal - band, then drops to fan_speed for good. 0.50 heated a 23 C chamber  
to 59 C in 11.6 min on Dec 20. Equal to fan_speed = no heat-up boost.  

**max_goal** = `60`  
Highest chamber air goal accepted.  
Units: C | Default: none (required) | Range: above 0  
Sovol's limit for this heater. Higher goals are capped to this.  

**hold_mode** = `steady`  
How the chamber is held once it reaches the goal.  
Values: steady or onoff | Default: steady  
steady: the outlet runs continuously at a low level, trimmed by a slow PI  
controller (settings below). Keeps the chamber, toolhead and probe steady.  
onoff: heat switched on below the goal and off at it. A fallback, only  
if steady ever misbehaves.  

**cooldown_temp** = `35`  
After heating, the duct fans run until the outlet is below this.  
Units: C | Default: 35 | Range: above 0  

**manual_hours** = `2`  
A chamber session started outside a print ends after this.  
Units: hours | Default: 2 | Range: above 0  
When it ends, all heaters turn off.  

### Heat-up

**outlet_target** = `80`  
Outlet air temperature while heating up (Rat Rig's preheat).  
Units: C | Default: none (required) | Range: below the outlet max_temp (110)  
Also the upper limit for the steady hold. 80 reached the outlet in 2 min  
and the chamber in 11.6 min from cold on Dec 20.  

**band** = `1`  
Heat-up ends at goal - band; the onoff hold restarts heat this far below the goal.  
Units: C | Default: 1 | Range: 0 or more  
In steady mode it is also how far above the goal the air may go before  
the heat switches off (a hot bed can push the chamber up).  

**wait_minutes** = `60`  
M191 and CHAMBER_WAIT fail after this many minutes.  
Units: minutes | Default: 60 | Range: above 0  
START_PRINT has its own limit, heat_wait_minutes in SV08Max_Print.cfg.  

### Steady hold (hold_mode: steady)

**hold_start_offset** = `12`  
The hold starts with the outlet this far above the goal.  
Units: C | Default: 12 | Range: 0 or more, not below hold_min_offset  
From the Dec 20 data: holding 60 C needed the outlet about 12 C above the  
chamber early in the hold and about 9.5 C above it once the machine was  
warm. The controller trims from here on its own.  

**hold_min_offset** = `2`  
The steady hold never sets the outlet lower than goal + this.  
Units: C | Default: 2 | Range: 0 or more  

**hold_kp** = `5`  
Outlet change per degree the chamber is off its goal.  
Units: C of outlet per C of chamber error | Default: 5 | Range: 0 or more  
Higher reacts faster but can swing. 0 holds a fixed outlet at  
goal + hold_start_offset.  

**hold_ti_minutes** = `20`  
How slowly the hold learns the outlet level it needs.  
Units: minutes | Default: 20 | Range: above 0  
Shorter corrects lasting errors faster but can overshoot.  

**hold_update_seconds** = `10`  
How often the steady hold changes the outlet target.  
Units: seconds | Default: 10 | Range: 1-60  

### On/off hold (hold_mode: onoff)

**hold_offset** = `20`  
Near the goal the heat level eases down to goal + this.  
Units: C | Default: 15 | Range: 0 or more (0 = always outlet_target)  
20 gives 80 C at a 60 C goal. Much less can stop just short of the goal.  

**hold_window** = `3`  
The easing starts this far below the goal.  
Units: C | Default: 3 | Range: above 0  

### Fan and safety checks

**min_rpm** = `900`  
Both duct fans must read at least this before any heat.  
Units: RPM | Default: none (required) | Range: above 0  
About half the 1754 / 1799 RPM measured at 35%.  

**spinup_time** = `10`  
Seconds the fans get to spin up before RPM is enforced.  
Units: s | Default: 10 | Range: 3 or more  

**stall_time** = `8`  
Seconds under min_rpm before chamber heat ends.  
Units: s | Default: 8 | Range: 3 or more  

**air_cutoff** = `63 (commented out, default applies)`  
Chamber air at this with any outlet target shuts Klipper down.  
Units: C | Default: max_goal + 3 | Range: above max_goal  

## [sv08max_print] in SV08Max_Print.cfg

Every print: start sequence, heat soak, Z accuracy, prime, toolhead board protection, graphs, logs.

**config_version** = `0.9.0`  
Release of this file.  
Must match sv08max_print.py. CHAMBER_STATUS and SVMAX_SETTINGS show both.  

### Print start

**prewarm_temp** = `150`  
Hotend temperature during heat-up and soak.  
Units: C | Default: 150 | Range: 0-200  
Warms the toolhead and probe early (RatOS uses 150) without oozing.  
Never above the print temperature.  

**heat_wait_minutes** = `60`  
START_PRINT stops if heat-up takes longer than this.  
Units: minutes | Default: 60 | Range: above 0  
Covers bed, chamber and hotend pre-warm together. If it runs out, the  
print start stops: bed, hotend and chamber heat off.  

**hotend_settle_seconds** = `0`  
Wait after the hotend reaches print temperature, before the prime.  
Units: s | Default: 0 | Range: 0-600  
RatOS calls this hotend_heat_soak_time (off by default there too). Try  
60-90 if seams on the first few layers show small zits.  

**preflight_checks** = `True`  
Check the setup before the long heat-up starts.  
Values: True/False | Default: True  
Checks the slicer sent temperatures, sensors read, the chamber is ready  
(chamber prints), the probe is present, the first-layer area is inside  
the printer's travel ([stepper_x]/[stepper_y] position_min/max), the  
toolhead board is below its warning level, and (chamber prints) the  
toolhead board sensor gives a valid reading.  

**hotend_fan** = `hotend_fan`  
The hotend fan watched while the print start runs.  
Default: hotend_fan (Sovol's [heater_fan hotend_fan])  
The print start, HEAT_SOAK and NOZZLE_GROWTH_CALIBRATE hold Klipper's  
G-code queue, so the hotend fan check for running prints cannot act then.  
This module checks the fan instead, with the same rule: fan on, nozzle  
above 60 C, under hotend_fan_min_rpm for 6 s. Klipper is then shut down,  
which turns every heater off at once.  

**hotend_fan_min_rpm** = `5000`  
Hotend fan speed limit for that check.  
Units: RPM | Default: 5000 | Range: 0 or more (0 = check off)  
The fan runs at about 17000 RPM.  

### Heat soak (every print; SOAK=0 on START_PRINT skips it)

**soak_mode** = `adaptive`  
How the heat soak decides it is done.  
Values: adaptive, measure or off | Default: adaptive  
adaptive: done once the probe drift holds under the threshold for  
soak_hold_seconds. measure: always runs soak_max_minutes and reports when  
each drift level was reached (for testing). off: no soak.  

**soak_quality** = `3`  
RatOS layer quality: how still the bed must be.  
Values: 1 rough, 2 draft, 3 normal, 4 high, 5 maximum | Default: 3  
Drift limit: 180, 100, 50, 17, 12.5 nm/s (RatOS's model for a 30-minute  
first layer). Per print: HEAT_SOAK QUALITY=4.  

**soak_threshold** = `0`  
Fixed drift limit instead of soak_quality.  
Units: nm/s | Default: 0 (use soak_quality) | Range: 0 or more  

**soak_min_minutes** = `0`  
Adaptive soak never finishes before this.  
Units: minutes | Default: 0 | Range: 0 or more  

**soak_max_minutes** = `45`  
The soak always ends here, done or not.  
Units: minutes | Default: 45 | Range: above 0  
Cold ASA starts here took 38 to 45 minutes. RatOS's default is 90.  
With soak_touch_check on, the touches then decide whether it prints.  

**soak_hold_seconds** = `120`  
The drift must stay under the limit this long.  
Units: s | Default: 120 | Range: 10 or more  

**soak_window_seconds** = `120`  
Seconds of readings in each drift measurement.  
Units: s | Default: 120 | Range: 30 or more  

**soak_xy** = `250, 250`  
Where the eddy probe sits during the pre-warm and soak (bed centre).  
Units: mm, probe position | Default: 250, 250  

**soak_z** = `1.5`  
Probe height during the pre-warm and soak.  
Units: mm | Default: 1.5 | Range: 1-10  
1.5 keeps the probe's reading further from the end of its table on a  
long, hot soak (measured Dec 22).  

**soak_truth_check** = `False`  
Touch the bed with the nozzle at the start and end of the soak.  
Values: True/False | Default: False  
Reports how far the bed really moved against what the probe reported.  
An experiment, not needed for normal printing. Per print: HEAT_SOAK TRUTH=1.  
Not used in a print start while soak_touch_check is on.  

**soak_touch_check** = `True`  
Confirm with the nozzle that the printer is really still before printing.  
Values: True/False | False when this line is missing | Skip for one print: TOUCH_CHECK=0  
Runs at the end of every print's adaptive heat soak, with or without  
chamber heat (not with SOAK=0). Any eddy probe can drift by itself, so a  
still reading does not prove a still printer. One nozzle clean, a set of  
touches on one bed point, a wait, and a second set: when the averages  
agree, the soak is over. When they do not, the soak goes on and the next  
set is compared with the one before. At soak_touch_max_minutes without  
agreement the print start stops, heat off. When the soak's own rule never  
passes (a probe that keeps drifting), the check starts at  
soak_max_minutes and the touches decide; missing or broken probe  
readings stop the start. Touches too scattered to judge (over 60 um,  
twice) give a warning and the print goes on, if the soak's own rule  
passed and no two sets have shown movement. Adds about 7 minutes.  

**soak_touch_count** = `9`  
Touches in a set.  
Default: 9 | Range: 5-15 | The highest and lowest are left out of the average.  

**soak_touch_minutes** = `5`  
Minutes between two sets.  
Units: minutes | Default: 5 | Range: 3-15  
The averages must agree within the soak's own limit over this time: 15 um  
for 5 minutes at quality 3 (3 um per minute). Quality 4 and 5 use the  
same 15 um here: touches cannot show less.  

**soak_touch_max_minutes** = `60`  
Soak and touch check together stop the start after this.  
Units: minutes | Default: 60 | Range: above 0  
At least soak_max_minutes + soak_touch_minutes + 10 is used, so the  
check always has time for two sets.  

### Z accuracy

**touch_spot_radius** = `20`  
Ask the nozzle touch-off for a spot within this distance of Sovol's configured spot.  
Units: mm | Default: 20 | Range: 0-60 (0 = leave the spot to Sovol)  
A different spot each print spreads wear on the PEI (RatOS does the same).  
The centre is endstop_xy_position in [z_offset_calibration] (X250 Y251).  
The Sovol firmware installed on this printer moves its spot by a random  
+-10 mm (in X and Y) at each Klipper start and keeps it until the next  
restart; this setting replaces that per print (0 = keep Sovol's). The  
spot is read back from the touch itself: the console shows "Touch-off  
at X.. Y..".  

**zero_from_contact** = `True`  
Set the print's zero where the nozzle met the sheet.  
Units: True/False | Default: True | Range: True or False  
The probe notices a touch late: on one SV08 Max an estimated 0.08 to 0.09  
mm after the nozzle met the sheet, and not always equally late. Sovol makes  
up for that, and for the longer hot nozzle, with one fixed number: zero is  
0.2 mm above the place where the nozzle stopped. True: Wingman finds the  
moment of contact in the probe's readings and adds the nozzle growth from  
there to the print temperature. In PLA at 220 C the zero came out 0.040 mm  
lower than with the fixed number. Needs a nozzle growth: approved  
(NOZZLE_GROWTH_CALIBRATE), a number in nozzle_growth, or  
nozzle_growth_stock. nozzle_growth: 0 turns the growth off, and this with  
it. Without a growth value, or when the contact cannot be read clearly  
(fewer than 8 of 11 touches), the fixed number is used, and a red line in  
the console says why (it calls this "the old way"). False = always the  
fixed number, without a red line.  

**head_warm** = `True`  
Hold the extruder motor during the heat soak, so the print head is warm at the zero.  
Units: True/False | Default: True | Range: True or False  
Once the extruder motor is on, the head gets about 10 C warmer. In one  
check the gap under the nozzle opened by an estimated 0.03 mm in that time;  
that the warmth is the cause is not proven. So the motor is switched on at  
the start of the print, before the zero is measured: its normal current, it  
does not turn and moves no filament. Only with soak_mode: adaptive.  

**head_warm_max** = `5`  
Longest extra wait after the soak until the print head stops climbing.  
Units: minutes | Default: 5 | Range: 0-30  
The start goes on when the head has climbed less than 0.5 C in 3 minutes,  
or after this time. It never stops a print. After a normal soak there is  
usually nothing left to wait for.  

**zero_check_touches** = `11`  
Nozzle touches after the mesh that set the print's zero height.  
Units: touches | Default: 11 | Range: 0 or 5-30 (0 = no zero check)  
With zero_from_contact the same touches also give the contact itself.  
Sovol sets zero with one touch, then levels the gantry, homes Z and scans  
the mesh with the probe. The probe's reading moves meanwhile: 0.049 mm on  
Dec 22, during the leveling alone. So the nozzle touches the bed again  
when all of that is done, at this print's touch spot, or at the nearest  
point of the mesh if the print is elsewhere. The 2 highest and 2 lowest of  
11 touches are left out, the rest averaged, and the difference corrected  
for this print. Measured with the bed at 105 C: that average is within  
0.009 mm 95% of the time, one touch within 0.023 mm. Adds about 45 s.  
Touches more than 0.045 mm apart, or that walk by 0.040 mm, are all done  
again once; see zero_check_required for a second time. A difference of  
more than 0.15 mm stops the start.  

**zero_check_required** = `True`  
Stop the print start when the zero check gives no good result.  
Values: True/False | Default: True  
True: a check that cannot be done, or touches that are scattered or walk  
twice, stop the start with the heat off: the first layer's height rests on  
them. False: the console warns and the print goes on.  

**mesh_anchor** = `False`  
Zero the bed mesh at the spot the nozzle touched.  
Values: True/False | Default: False  
Leave it off. The zero check above sets the height whichever way this is  
set. Without the zero check, off is better too: the mesh corrects a small  
error of the Z homing, and anchoring throws that away (0.061 mm on Dec 20,  
0.013 mm on Dec 22).  

**mesh_margin** = `30`  
Extra margin around the part for the adaptive mesh.  
Units: mm | Default: 30 | Range: 0-100  
Grows automatically so the mesh covers the slicer's first-layer area.  
30 keeps the mesh of small parts at the size of the test prints.  

**mesh_follow_step** = `0.005`  
Follow the bed mesh more closely within a line.  
Units: mm | Default: 0.005 | Range: 0, or 0.002-0.01  
Within a line Klipper looks at the mesh every 3 mm and corrects the height  
only once it has moved by this much or more. printer.cfg (split_delta_z)  
takes nothing below 0.01, so Wingman sets this limit in memory when Klipper  
starts, for every move with a mesh. Line missing: 0.005. It works together  
with the 49 x 49 points of the mesh (probe_count in printer.cfg). Only with  
Sovol 2.1.9; otherwise the console says so and Klipper's own step stays.  
0 = Klipper's own step. A change counts after a restart of Klipper.  

**discard_probe_recalibration** = `True`  
Do not leave Sovol's per-print probe recalibration pending.  
Values: True/False | Default: True  
Sovol re-calibrates the eddy probe hot on every print. That is only for  
the print, so it is not left waiting for SAVE_CONFIG. The same for the  
bed mesh profile Sovol saves when a print has no object outlines. The  
SAVE CONFIG button then only lights for changes worth saving.  

**babystep_save** = `True`  
Z_OFFSET_SAVE and Mainsail's Save button keep your babystep for every print.  
Values: True/False | Default: True  
Saved in sv08max_state.json next to printer.cfg, not via SAVE_CONFIG.  
Limit 0.30 mm up or down: more is not saved, and not used if it is found  
in the file (the console says so).  
Works during a print started by START_PRINT, or after it ends normally.  
Refused after a cancel (by hand or after a print error), after a print  
start that failed, and before any print since a restart: save during the  
print if you mean to cancel it. False gives Mainsail's Save button back  
to Sovol's probe offset.  

**nozzle_growth** = `auto`  
Nozzle growth correction, mm per 100 C.  
Values: auto, 0, or a number 0-0.3 | Default: auto  
Hotter nozzle = longer nozzle. Sovol's touch-off leaves room for that  
with one fixed number (internal_endstop_offset), which fits a nozzle at  
about nozzle_growth_zero_temp. This corrects the difference: Z a little  
lower for a cooler nozzle, a little higher for a hotter one, at the start  
and on every temperature change in the print. auto uses the value  
NOZZLE_GROWTH_CALIBRATE approved; until then it changes nothing. 0 turns  
the correction off; a number forces that value and ignores measurements.  
Calibrate before you dial in a babystep.  
With auto and no approved value yet, nozzle_growth_stock below is used  
if you set it (off by default).  
The calibration works like RatOS's: touches at 130, 250, 130 and 250 C  
(holds 30 s and 60 s), 5 touches per set and its median; a set that  
spreads more than 0.02 mm (Sovol's own touch-off tolerance) is redone,  
up to 10 times. Pair 1 warms the hotend up and checks pair 2, which is  
the measurement. Approved when the pairs agree within 0.015 mm per  
100 C and no other value is in use, or it matches the one in use. A  
result that differs from the value in use needs a second run that  
agrees with it. Each target is set once and then checked during the  
holds, after the move and before every touch. Unload the filament and  
purge the ooze first (INSTALL.txt).  

**nozzle_growth_zero_temp** = `215`  
Nozzle temperature at which Sovol's own height is taken as right.  
Units: C | Default: 215 | Range: 100-300  
Only matters when the print's zero is set the old way. With  
zero_from_contact it cancels out: the growth is counted from the touch.  
The growth correction is zero here. With 0.0844 mm per 100 C: +0.004 mm  
at 220 C, +0.021 mm at 240 C, +0.038 mm at 260 C. 215 fits three finished  
first layers (PLA Dec 22, ASA twice Dec 20) within about 0.01 mm, once  
the probe's drift in each of them is counted.  

**nozzle_growth_stock** = `0`  
Growth value auto uses until this printer has its own.  
Units: mm per 100 C | Default: 0 (off) | Range: 0, or 0.01-0.3  
Off unless you set it, so an upgrade never adds growth to a printer  
whose saved babystep already makes up for it. 0.0844 was measured on one  
SV08 Max: Sovol's hotend with a 0.4 mm brass nozzle (Dec 20). The hardened  
steel nozzle it ships with may grow differently. To use it: set it here, run  
Z_OFFSET_CLEAR (a babystep dialed in without growth would count it  
twice), FIRMWARE_RESTART, then check the first layer. Your own  
NOZZLE_GROWTH_CALIBRATE run replaces it once approved (the stock value  
does not count as an earlier approval). A number in nozzle_growth above  
wins over both.  

**nozzle_touch_temp** = `130`  
Nozzle temperature during Sovol's touch-off.  
Units: C | Default: 130  
Matches Sovol's Z_OFFSET_CALIBRATION default; do not change.  

### Prime

**prime** = `blob`  
How the nozzle is primed before printing.  
Values: blob or off | Default: blob  
blob: RatOS's prime blob, 2.5 mm in radius and 7 mm tall, always at the  
same spot near the front right corner. The nozzle then goes straight up  
to 10 mm, so that the whole head passes above the blob, and comes down  
54 mm further left for a 20 mm wipe line at Y17. The eddy probe hangs only  
3-4 mm above the nozzle tip; it goes first and never meets the blob.  
Before the print the probe reads the bed at the blob and along the wipe.  
Readings that do not agree are taken again; if they still do not, there  
is no blob.  
Take the blob and the line off the sheet after every print: the next ones  
land there.  
If the first layer comes so close that the print head would reach the  
blob, if the corner of the sheet is not flat, or if the slicer sent no  
first-layer area and there are no object outlines, there is no blob, with  
a warning, and the print goes on. The skirt then primes the nozzle (2  
loops or more). A centered part gets the blob up to 390 x 455 mm, and at  
any width up to 405 mm deep. off: no prime.  

**prime_x** = `495`  
Where the blob goes, X.  
Units: mm | Default: 495 | Range: 0-510  
At 495 the probe is over the bed at X475, the furthest right it can  
measure. There is about 10 mm of sheet to the right of the blob.  

**prime_y** = `1`  
Where the blob goes, Y.  
Units: mm | Default: 1 | Range: -5-510  
There is about 10 mm of sheet in front of it.  

**prime_gap** = `5`  
Room kept between the print head and the blob.  
Units: mm | Default: 5 | Range: 0-50  
On top of the head's own reach: 36 mm to the front, 62 to the back, 40 to  
each side.  

**prime_fan_speed** = `0.4`  
Part fan while the blob lifts off.  
Units: 0-1 | Default: 0.4 (RatOS) | Range: 0-1  

### Toolhead board protection

**toolhead_sensor** = `Toolhead_Temp`  
The toolhead MCU temperature sensor.  
Default: Toolhead_Temp (= [temperature_sensor Toolhead_Temp])  
A short name means temperature_sensor <name>; a full object name also  
works. Its max_temp (100 C) is the limit where Klipper shuts down. If the  
sensor or its max_temp is missing, Klipper says so at startup and prints  
with chamber heat are refused (toolhead_protect: True).  

**toolhead_warn_margin** = `5`  
Warn when the toolhead board is this close to its shutdown limit.  
Units: C | Default: 5 (95 C with the 100 C limit) | Range: 2-30  
In ASA prints here (260 C nozzle, 60 C chamber) it peaked at 91 to  
95.9 C. A print is not started at the warning level (95 C) or above.  
Re-arms 2 C below it.  
Without this line the first step comes at 93 C.  

**toolhead_heat_off_margin** = `4`  
Turn chamber heat off when this close to the limit.  
Units: C | Default: 4 (96 C) | Range: 1-29, below toolhead_warn_margin  
With toolhead_protect: chamber heat off for the rest of the print, with  
an alert. If the board still climbs, Klipper's own shutdown at max_temp  
stops everything.  

**toolhead_protect** = `True`  
Let the warning lower the chamber goal during a print.  
Values: True/False | Default: True  
At the warning the chamber goal drops by toolhead_protect_step. 5 minutes  
later it drops again unless the board is below the warning level and at  
least 1 C cooler than at the last step; a rise of 2 C within 2 minutes  
drops it again sooner. Never below toolhead_protect_min_goal. The lower  
goal holds for the rest of the print, through pause and resume; M141,  
M191 and RESUME cannot raise it. The next print starts at its normal  
goal. Also turns chamber heat off at toolhead_heat_off_margin, and when  
the sensor gives no valid reading for 10 s. While the board is that hot or  
has no reading, new chamber heat and outlet tuning are refused, and a  
running outlet tune is stopped by shutting Klipper down. False: warnings  
only.  

**toolhead_protect_step** = `5`  
Chamber goal reduction per step.  
Units: C | Default: 5 | Range: 1-20  

**toolhead_protect_min_goal** = `45`  
Toolhead protection never lowers the chamber goal below this.  
A goal already at or below it when the warning comes is left alone; higher  
goals asked for later in that print are held at this value.  
Units: C | Default: 45 | Range: 20 or more  

### Belt and shaper graphs

**graph_python** = `/usr/bin/python3`  
Python that runs Klipper's graph scripts.  
Default: /usr/bin/python3 (the system Python, which has numpy and  
matplotlib on the SV08 Max; Klipper's own klippy-env has no matplotlib)  

### Session log

**log_session** = `True`  
One CSV per print in Mainsail's logs folder.  
Values: True/False | Default: True  
sv08max_session_<date>_<time>.csv: one row per second from START_PRINT to the  
end of the chamber cooldown (temperatures, heater power, fans, Z offset,  
probe drift during the soak, events). About 1 MB per print.  

**log_keep_days** = `30`  
Session logs older than this are deleted.  
Units: days | Default: 30 | Range: 1 or more  
Only this package's own files (sv08max_session_*.csv and  
chamber_soak_*.csv) are ever deleted.  

