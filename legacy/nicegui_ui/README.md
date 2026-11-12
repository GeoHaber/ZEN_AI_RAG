# Retired: NiceGUI UI (2026-11-12)

The NiceGUI web UI (`zena.py`, its `ui/` modules, the `ui_components` facade,
`zena_mode/tutorial.py` and the tests that drove it) was retired on 2026-11-12.

**Why.** The live UI is the Flet app (`app.py` + `ui_flet/`): `Run_Me.bat` runs the
`zena_flet.py` shim that forwards to it, and `zena_mode/server.py` launches it.
`zena.py` was only a fallback when `app.py` was missing, and it had rotted: its
  page decorator sat on the wrong function, it read config fields `AppConfig` no
  longer has, it imported modules from paths that no longer exist, and importing it
  started a real backend server.

**What is kept here.** The files as they were, with history (`git log --follow`),
for reference. Nothing in the live tree imports them; pytest (`testpaths = tests`)
and X-Ray (`.xrayignore`) do not scan them.

**Still live in `ui/`.** The modules other code uses: `ui.i18n` and `ui.locales`
(Flet UI, batch engine), `ui.registry`, `ui.styles`, `ui.icons`,
`ui.formatters`, `ui.theme`, `ui.modern_theme`, `ui.loading_messages`.

**To bring it back.** Move the files back to their old paths (`git mv`), restore the
`zena.py` fallback in `zena_mode/server.py`, and re-add the preference sections to
`config_system.AppConfig` from commit `c39b36e8`.
