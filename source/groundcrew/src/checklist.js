// The personal checklist: the steps that no program can do.
// **Bold** and `code` as in Markdown.
// A line that starts with "> " is a command for Mainsail's console. The page shows it in a box with a Copy button.
// "Guide, 1.2" is a section of the Wingman guide. guide_sections.json says which ones exist, and a test compares.
// hottest, coldest: the owner's own limits for the hotend, if they were kept
'use strict';
function CHECKLIST(buffer, heater, hottest, coldest) {
  const out = [], mine = [], skip = (t) => 'SKIP THIS STEP: ' + t + ' Your own limit for the hotend is ' + hottest + ' °C.';
  const BADGE = 'Look at the top of Mainsail, next to your printer\'s name: there is a badge with Wingman\'s version. Not there? Reload the page. It is only a sign, the next line is what counts. Guide, 6.2.';
  if (hottest < 300) mine.push('The hotend stays at ' + hottest + ' °C or below. Filaments that need more cannot be printed. Steps below that need more say so.');
  // Bypassed: 220 °C, or what the nozzle has already; it feeds from 3 °C below. Connected: up to Sovol's 250 °C, by the state of the print.
  const panel = 'Move the filament with Mainsail\'s Extruder panel instead.', from = coldest + 3;
  if (buffer === 'bypassed' && (coldest > 217 || hottest < 220)) mine.push('`LOAD_FILAMENT` and `UNLOAD_FILAMENT` heat a cold nozzle to 220 °C, which your limits do not allow. ' + (from <= hottest ? 'Heat the nozzle yourself first, to between ' + from + ' and ' + hottest + ' °C.' : panel) + ' Guide, 6.6.');
  if (buffer !== 'bypassed' && (coldest > 217 || hottest < 255)) mine.push('With the buffer connected, `LOAD_FILAMENT` and `UNLOAD_FILAMENT` can ask for a temperature outside your limits: they heat to as much as 250 °C. Klipper then stops the command. ' + panel + ' Guide, 6.6.');
  if (mine.length) out.push(['Your own limits were kept', mine]);
  out.push(['The printer itself. Do this first', [
    hottest < 255 ? skip('tightening the nozzle needs 250 °C.') : 'Nozzle: heat it to 250 °C, loosen it 1/8 turn, then tighten it firmly, without force. Careful, it is hot. Heat off, and let everything cool down. Guide, 1.1.',
    'Every screw tight: frame, gantry, motion parts, toolhead. Snug is enough. Too much force strips threads and cracks parts. Guide, 1.1.',
    'The eight screws of the bed plate, under the removable steel sheet: four near the corners, four around the middle. Only when the bed is cold, and only snug. Factory threadlocker doesn\'t mean a screw is tight. If one turns, take it out, clean it and refit it with fresh blue threadlocker. Snug only, don\'t crank it down. Check them again from time to time. Guide, 1.1.',
    'Belts: both the same, about 93 Hz. Stock is about 77 Hz. Guide, 1.2.',
    buffer === 'bypassed' ? 'Buffer bypassed: PTFE tube shortened, filament fed from the top, a piece of filament left in the buffer. Guide, 1.1.' : 'Buffer connected: these macros have been simulated only. Stay with your first prints. We recommend bypassing it. Guide, 1.1.']]);
  if (heater) out.push(['The chamber heater. It runs on mains power', [
    'Protective earth: highly recommended, but the heater works without one. The steps, with photos, are in the guide. If mains wiring is not your thing, let an electrician do it. Guide, 2.3.',
    'Outlet thermistor (100K 3950) in the hot air just past the fins, touching no metal, connected to TBOX2. Guide, 2.2.',
    'Both duct fans connected, FAN2 blows through the heater, FAN3 returns the air. Guide, 2.4.', 'Recirculation pipe fitted, printed in ABS, ASA or PC-CF. It takes 8 screws M4×45 and 4 screws M4×50. The vent on top of it closed with aluminum foil HVAC tape. All enclosure panels on, the top too. Guide, 2.1 and 1.1.',
    'The rocker switch of the module is within reach. Guide, 2.5.']]);
  out.push(['Right after GROUND_CREW_INSTALL', heater ? [
    BADGE, 'Type this in the console. All versions it lists are the same. Guide, 3.5.\n> CHAMBER_STATUS',
    'Try the heater, and stay with it. Both duct fans start, then the outlet and the chamber air get warmer. The second line stops it. Guide, 3.5.\n> CHAMBER_HEATER_ON CHAMBER_TEMP=40\n> CHAMBER_HEATER_OFF',
    '**PID-tune the chamber heater once.** That teaches Klipper to hold the air at the heater\'s outlet steady, where you fitted the thermistor. It takes 5 to 10 minutes, plus a short warm-up. Before the restart that follows, wait until both duct fans have stopped. What to do before and after it is in the guide. Guide, 3.7.'] : [BADGE, 'Type this in the console. It lists the settings and the version. Guide, Appendix D.\n> SVMAX_SETTINGS']]);
  // Brian looked for it twice, so it has a heading of its own
  out.push(['Mainsail\'s macro buttons (optional, one minute)', [
    '**Tidy panels instead of one long list of macros:** Chamber, Filament, Machine and Calibration. The file for it is `SV08Max_Mainsail_Macro_Groups.json`, in the folder Mainsail of the ZIP that you unpacked. Guide, 6.8.',
    'In Mainsail click the gears at the top right, then **General**. **Backup** first: tick Macros and save the file. That is your way back. Guide, 6.8.',
    '**Restore:** pick `SV08Max_Mainsail_Macro_Groups.json`, tick Macros, and confirm. It replaces button groups of your own, if you have made any. Guide, 6.8.']]);
  out.push(['Your own values. Every printer is a little different, so measure yours', [
    hottest < 240 ? skip('the hotend PID is measured at 220 °C and goes a little above it.') : 'Hotend PID, after a nozzle change. Wait for the first to finish. Guide, 1.3.\n> PID_CALIBRATE HEATER=extruder TARGET=220\n> SAVE_CONFIG',
    '**Extruder, already calibrated?** Keep your `rotation_distance`. Ground Crew kept it too, so leave out the next two lines. Guide, 1.3.',
    '**Extruder, the quick way:** still Sovol\'s 6.5? Put our `rotation_distance: 6.695` under `[extruder]` in printer.cfg, Save & Restart, and leave out the next line for now. Guide, 1.3.',
    '**Extruder, the best way:** measure your own, with a ruler, as Ellis\' Print Tuning Guide shows it: https://ellis3dp.com/Print-Tuning-Guide/articles/extruder_calibration.html In short: nozzle at print temperature, mark the filament 120 mm above the extruder, type the two lines, and measure what is left. Pushed = 120 minus the rest. New `rotation_distance` = old value × pushed ÷ 100. Guide, 1.3.\n> M83\n> G1 E100 F60',
    'Belts and input shaper: bed clear, nozzle cold, one line after the other. The pictures are in Machine, folder input_shaper. Put type and frequency under `[input_shaper]`. Guide, 1.5.\n> G28\n> GENERATE_BELT_TENSION_GRAPH\n> GENERATE_SHAPER_GRAPHS',
    hottest < 255 ? skip('`NOZZLE_GROWTH_CALIBRATE` heats the nozzle to 250 °C. Without it Wingman sets the first-layer height the old way, and the console says so in red at every start. The first layer may be a little high. Guide, Part 5.') : 'Nozzle growth: filament out, tip clean, everything cold. Guide, Part 5.\n> G28\n> NOZZLE_GROWTH_CALIBRATE']]);
  const own = 'PrusaSlicer, only if you keep your own profiles: untick "Emit temperature commands automatically" and take over ';
  out.push(['Your slicer: PrusaSlicer or OrcaSlicer', heater ? [
    '**PrusaSlicer:** File > Import > Import Config Bundle: SV08Max_PrusaSlicer.ini. Pick the printer Sovol_SV08MAX_PLA or Sovol_SV08MAX_ASA, and a print and filament profile that go with it. Nothing else to set. Guide, 6.5.',
    '**OrcaSlicer:** there is no profile to import yet. Set it up once by hand. The guide takes you through it step by step, with the start line to copy. We have not tested it ourselves. Guide, 6.5 and Appendix E.',
    own + 'the start and end G-code. A filament that wants a warm chamber gets its chamber temperature, 60 for ASA, and the end G-code from ASA_Filament_End.txt for the slow cool-down. All others: chamber temperature 0. Guide, 6.5 and 3.4.'] : [
    '**PrusaSlicer:** File > Import > Import Config Bundle: SV08Max_PrusaSlicer.ini. Pick the printer Sovol_SV08MAX_PLA, and a print and filament profile for PLA. Nothing else to set. Guide, 6.5.',
    '**OrcaSlicer:** there is no profile to import yet. Set it up once by hand. The guide takes you through it step by step, with the start line to copy. We have not tested it ourselves. Guide, 6.5 and Appendix E.',
    own + 'the start and end G-code. Chamber temperature 0 in every filament. Guide, 6.5.']]);
  out.push(['The first print', ['A small PLA part. Load the filament, clean the nozzle tip, clear the bed, and press print. Stay near the printer.' + (heater ? ' Then one with a warm chamber.' : '') + ' Guide, Part 4.',
    '**The start takes a while, on purpose.** From cold about 40 to 50 minutes with a 65 °C bed' + (heater ? ', and 70 to 80 with a 105 °C bed and a 60 °C chamber' : '') + '. That is the time the printer needs to hold still. The line under the file name shows where it is. Heat soaking: the percentage is about movement, not time. Touch check: the nozzle touches the sheet, waits 5 minutes, and touches it again. Then it levels, measures the bed, sets the height and prints. Guide, 4.1.',
    '**It should need no babystep.** Do you prefer a different squish in the first layer? Then, while it prints, click the Z offset arrows in Mainsail, 0.01 mm at a time: up for less squish, down for more. Type this in the console, and every later print uses it. Guide, 4.5.\n> Z_OFFSET_SAVE',
    heater ? 'After a print with a hot chamber comes the Descent: bed and chamber cool down slowly, in about 40 minutes. Leave the door closed until Mainsail shows the print as finished. Guide, 3.4.' : null,
    'After the print take the blob and the short line off the front right corner. Look at the sheet where the nozzle touched: no marks. Guide, 4.6.',
    'Then pressure advance, for each filament. In PrusaSlicer: right-click the plate, Add Shape, Box, 50 × 50 × 100 mm, 2 perimeters, no top layers, 5% infill. Start the print and type this while it warms up. The height with the best corners, in mm, × 0.001 is your number: 35 mm is 0.035. Guide, 1.6.\n> INITIALIZE_PA_TUNING'].filter((x) => x)]);
  out.push(['If something goes wrong', [
    'A message on the screen that you do not know? The guide has a table: you see this, do that. Guide, 6.7.',
    'To go back, with the printer idle and cold, type this in the console.\n> RETURN_TO_BASE',
    'Klipper does not start? Then the console takes no commands. Type this by SSH. It says what is possible now, and why. An intact copy alone does not mean that you may put it back.\n> python3 -I ~/printer_data/config/groundcrew.py status',
    'If it says that your old printer.cfg is in place: nothing has to be restored. If it then names `groundcrew.py return`, the same command with `return` in place of `status` takes the unused Wingman files away. Does Klipper run again by then? Ask `status` once more first.',
    'If it says RESTORE ALLOWED: the same with `return` in place of `status`. It puts your old files back and does not restart. Look at what Klipper reports, wait until the printer is cold, then restart it yourself.',
    'By hand only if that does not work, only if `status` has just said RESTORE ALLOWED, only with the file that it names, and only when the printer stands still and is cold: copy that file over `printer.cfg`, then restart.',
    'In every other case change nothing, do not restart, and ask for help with the file blackbox-help-….json.']]);
  return out;
}
if (typeof module !== 'undefined') module.exports = CHECKLIST;
