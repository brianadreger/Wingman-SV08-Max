# Source

Everything in the download is made from these files. GNU GPLv3, see `LICENSE` and `NOTICE` one folder up.

- The six `SV08Max_*` and `sv08max_*` files are what Ground Crew puts on the printer. `SETTINGS.md` explains every setting.
- `groundcrew/src` is the installer and its page. `python3 groundcrew/build.py` builds them into `groundcrew/dist`.
- `groundcrew/BlackBox.packed` is Black Box in packed form, so that every computer builds the same file. The build checks that it holds this very program.
- `groundcrew/baseline` holds Sovol's settings files of software 2.1.9, to compare yours with. The board IDs in them are made up.

To install Wingman, use the [download](https://github.com/brianadreger/Wingman-SV08-Max/releases/latest) and not these files.
