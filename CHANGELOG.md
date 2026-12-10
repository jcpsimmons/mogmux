# Changelog

All notable changes to mogmux. Versions follow [SemVer](https://semver.org); tags are `vX.Y.Z`.

## [0.5.0] - 2026-12-10

### Added
- Waves 3-5 since 0.4.0: `mog blast`, `relay`, `queue`, `diff`, `context`, `template`, `save`/`restore`, `redact`, Atari Sound-On mode (`mog sound`), mouse `zoom-at`/`clone-at`, multi-session `mog --new`.
- Universal harness registry (`mog harnesses`), race arena (`mog race`), onboarding (`mog onboard`), terminal setup (`mog setup-terminal`), web cockpit (`mog serve`), agent context (`mog help --agent`, `mog context-inject`).
- CyberPet 2.0: cursor physics, toys, skins, Missile Command, marquee bubbles and 572 Atari quips (`mog fun pet`).
- `mog fun`: one home for the toys (`pet`, `vibe`, `scores`, `konami`, `cart`). Each still works as `mog <toy>`.
- The ponysay splash is bundled: pure-Python renderer plus the pony art (GPL-3.0, under `src/mogmux/ponysay/assets/`). No external `ponysay-rust` install needed.
- GitHub Actions CI: pytest and pyflakes-level lint on Ubuntu and macOS, Python 3.11 and 3.13.
- "First 5 Minutes" section in the README.

### Changed
- Agent hooks are about 2.5x faster (~80ms to ~30ms per event): `mog hook`, `_worker`, `_flash` and `_watch` dispatch from a slim `mogmux.entry` module without loading the full CLI.
- `cli.py` split: the argument parser lives in `mogmux.cli_parser`, and command modules load on first use instead of at startup.
- `mog --help` hides internal (`_pane`, `_worker`, ...) and toy commands, showing `<command>` instead of a 60-name list.

### Fixed
- Pressing `i` (inbox) in `mog top` crashed with `NameError: cfg`.
- Tests now always import the checkout under test (`tests/conftest.py`), not an editable install from another worktree.

## [0.4.0] - 2026-12-09

UX mega-PR: attention cues, floating mission control, worktree flow, Wispr Flow auto-Enter, presets and doctor.
