# Bundled ponysay assets

The pony artwork (`ponies/`), pony aliases (`aliases.json`, generated from the
upstream symlinks) and the default `cowsay.say` balloon style (`balloons/`) in
this directory come from **ponysay**, via Josh Simmons's fork
[jcpsimmons/ponysay-rust](https://github.com/jcpsimmons/ponysay-rust).

They are licensed under the **GNU General Public License, version 3 or (at your
option) any later version** (GPL-3.0-or-later). See `COPYING` and `LICENSE` for
the license, and `CREDITS` for the ponysay contributors. Each `.pony` file keeps
its original `$$$` metadata header, including per-image source and `FREE:`
redistribution notes; check `FREE: yes` before any commercial redistribution.

These files are data. They are distributed alongside, and are not linked into,
the MIT-licensed panemog code; the renderer in `panemog/ponysay/render.py` is an
independent panemog implementation of the pony file format that reads them at
runtime.
