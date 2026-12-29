#!/usr/bin/env python3
"""Run emu-web's checks through one entry point and print a table: PASS, FAIL or SKIPPED.

    python3 tools/run_checks.py [--tier static|smoke|browser|release|lite|all] [--only NAME...]
                                [--port 8421] [--package DIR|ZIP] [--jobs N] [--list] [--dry-run]
                                [--life-dir DIR] [--reversi FILE] [--allow-skip NAME...]

Tiers (docs/TESTING.md):
  static   no build, no browser, no ROM: copy guards, vendored sources,
           Node unit tests, shim unit tests (needs a host C compiler).
  smoke    needs Emscripten: builds the Emu42 Node target, boots it.
  browser  needs `make all`, web/bundled-roms (see docs/BUNDLED-ROMS.md)
           and Playwright browsers. Starts tools/serve.py on --port once
           and passes the same base URL to every suite.
  release  needs --package: a packaged release (the .zip, or the folder it
           unpacks to) and Playwright Chromium. Serves that folder with the
           release's own serve.py on --port (--port + 1 when the browser
           tier runs too), as users run it, and checks
           what only shows in the package (switching between every family,
           the Large Screen zoom, the HP-71B Ports dialog).
           "all" includes it, and is NOT COMPLETE without --package.
  lite     needs --lite-package and Chromium. Runs the standalone HTML pages offline.
           "all" includes it, and is NOT COMPLETE without --lite-package.

The static and smoke checks run one at a time; the browser and release
suites run --jobs at a time (default 4), each in its own browser, longest
first.

Suites that need extra inputs (the hosting matrix, the update, stress runs)
are listed with --list but run by hand.

A check that could not test something it is there for ends with exit code 77 and
a line "SKIPPED what: why" for each such thing. It has not passed: the table
says SKIPPED, the run ends with NOT COMPLETE, and the exit status is 77 (1 if
another check failed). --allow-skip NAME accepts it for the checks it names,
for example apache-headers on a computer without Apache; they stay in the list.

Two checks need files that are not in the repository: LIFELEX.dat and
LIFEVID.dat (--life-dir) and reversi.b71 (--reversi), see docs/TESTING.md.
Exit status is 0 only if every selected check passed. GPL-2.0-or-later.
"""
import argparse
import concurrent.futures
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
BASE = "{base}"
SKIPPED = 77     # exit code of a check that could not test something

# Chromium types on one model of each keyboard map family (the 17B and 17BII share an alphabet; the 28S and
# 28C one map; the 39G, 39G+, 39gs, 40G and 40gs one 39/40 map, the 38G its own; the 48 and 49 series each
# one): tools/test_keyboard_maps.py checks the typed keys of every other model's map without a browser.
KEYBOARD_CHROMIUM = (("business", "28s 17bii"), ("scientific", "20s 21s"), ("graphing", "38g 39g"), ("48", "48gx"), ("49", "49gplus"))
KEYBOARD_FIREFOX = (("business", "17bii"), ("graphing", "39g"), ("48", "48gx"), ("49", "49gplus"))
FIREFOX_REGISTRATION = [arg for model in ("17bii", "28s", "39g", "48gx", "49g", "71b") for arg in ("--model", model)]
FIREFOX_LAYOUTS = [arg for model in ("17BII", "28S", "39G", "48GX", "49G", "71B") for arg in ("--model", model)]

# name, tier, argv ("{base}" is replaced by the server URL)
CHECKS = [
    ("runner", "static", [PY, "tools/test_run_checks.py"]),
    ("public-copy", "static", [PY, "tools/test_public_copy.py"]),
    ("pioneer-layout", "static", [PY, "tools/pioneer_layout.py", "web/calculators/emu42", "--check"]),
    ("clamshell-layout", "static", [PY, "tools/clamshell_layout.py", "--check"]),
    ("hp48-keys", "static", [PY, "tools/test_48_keys.py"]),
    ("vendored-sources", "static", ["sh", "tools/vendor-sources.sh"]),
    ("cores-lists", "static", [PY, "tools/cores.py", "verify"]),
    ("cores-tool", "static", [PY, "tools/test_cores.py"]),
    ("keyboard-maps", "static", [PY, "tools/test_keyboard_maps.py"]),
    ("node-unit", "static", ["node", "--test", "tools/test_ui_races.cjs", "tools/test_printer82240.cjs"]),
    ("apache-headers", "static", [PY, "tools/test_apache_optional_headers.py"]),
    ("iis-mime-types", "static", [PY, "tools/test_iis_mime_types.py"]),
    ("audio-worklet", "static", [PY, "tools/test_audio_worklet.py"]),
    ("audio-queue", "static", [PY, "tools/test_audio_queue.py"]),
    ("audio-thread-owner", "static", [PY, "tools/test_audio_thread_owner.py"]),
    ("timer-oneshot", "static", [PY, "tools/test_timer_oneshot.py"]),
    ("emu71-timer-pace", "static", [PY, "tools/test_emu71_timer_pace.py"]),
    ("key-redraw", "static", [PY, "tools/test_key_redraw.py"]),
    ("file-mapping", "static", [PY, "tools/test_file_mapping.py"]),
    ("lif-flags", "static", [PY, "tools/test_lif_flags.py"]),
    ("lite-package-check", "static", [PY, "tools/test_lite_package_check.py"]),
    ("release-times", "static", [PY, "tools/test_release_times.py"]),
    ("scan-roms", "static", [PY, "tools/test_scan_roms.py"]),
    ("node-smoke", "smoke", ["make", "node-smoke"]),
    ("own-faceplate", "smoke", ["sh", "-c", 'make "$1" && node "$0" "$1"', "tools/test_own_faceplate.cjs", "build/emu48/emu48-node.js"]),
    ("model-urls", "browser", [PY, "tools/test_model_urls.py", BASE]),
    ("shared-rom-sessions", "browser", [PY, "tools/test_shared_rom_sessions.py", BASE]),
    ("audit-regressions", "browser", [PY, "tools/test_audit_regressions.py", BASE]),
    # Every model runs in Chromium; Firefox runs one model of each calculator family and keyboard map (what
    # differs there is the key events, not the models). tools/test_keyboard_maps.py checks the typed keys of
    # every model's map without a browser.
    ("lcd-grid", "browser", [PY, "tools/test_lcd_grid.py", BASE]),
    ("display-registration", "browser", [PY, "tools/test_display_registration.py", BASE, "--browser", "chromium",
                                         "--dpr", "1", "--dpr", "2"]),
    ("display-registration-firefox", "browser", [PY, "tools/test_display_registration.py", BASE, "--browser", "firefox",
                                                 "--dpr", "1", "--dpr", "1.5"] + FIREFOX_REGISTRATION),
    ("compact-annunciators", "browser", [PY, "tools/test_compact_annunciators.py", BASE, "--browser", "chromium"]),
    ("compact-annunciators-firefox", "browser", [PY, "tools/test_compact_annunciators.py", BASE, "--browser", "firefox"]
     + FIREFOX_LAYOUTS),
    ("compact-orientation", "browser", [PY, "tools/test_compact_orientation.py", BASE]),
    ("shifted-key-push", "browser", [PY, "tools/test_shifted_key_push.py", "--base", BASE]),
    *[(f"keyboard-symbols-{group}", "browser",
       [PY, "tools/test_keyboard_symbols.py", BASE, "--browser", "chromium"] + [arg for model in models.split() for arg in ("--model", model)])
      for group, models in KEYBOARD_CHROMIUM],
    *[(f"keyboard-symbols-{group}-firefox", "browser",
       [PY, "tools/test_keyboard_symbols.py", BASE, "--browser", "firefox", "--model", model])
      for group, model in KEYBOARD_FIREFOX],
    ("slow-computer-keys", "browser", [PY, "tools/test_slow_computer_keys.py", BASE]),
    *[(f"slow-computer-keys-{model}", "browser", [PY, "tools/test_slow_computer_keys.py", BASE, "--model", model])
      for model in ("38g", "28c")],
    ("program-reads-keys", "browser", [PY, "tools/test_program_reads_keys.py", BASE]),
    ("annunciator-repaint", "browser", [PY, "tools/test_annunciator_repaint.py", BASE, "--browser", "chromium"]),
    ("annunciator-repaint-firefox", "browser", [PY, "tools/test_annunciator_repaint.py", BASE, "--browser", "firefox"]
     + FIREFOX_LAYOUTS),
    ("page-error-guard", "browser", [PY, "tools/test_page_error_guard.py"]),
    ("start-errors", "browser", [PY, "tools/test_start_errors.py", BASE]),
    ("about", "browser", [PY, "tools/test_about.py", BASE]),
    ("loading", "browser", [PY, "tools/test_loading.py", "--web", "web", "--part", "changes"]),
    ("loading-slow", "browser", [PY, "tools/test_loading.py", "--web", "web", "--part", "slow"]),
    ("loading-files", "browser", [PY, "tools/test_loading.py", "--web", "web", "--part", "files"]),
    ("loading-files-firefox", "browser", [PY, "tools/test_loading.py", "--web", "web", "--part", "files", "--browser", "firefox"]),
    ("loading-failures", "browser", [PY, "tools/test_loading.py", "--web", "web", "--part", "starts"]),
    ("sound-output", "browser", [PY, "tools/test_sound_output.py", BASE]),
    ("pioneer-resize", "browser", [PY, "tools/test_pioneer_resize.py", BASE]),
    ("emu42-statistics", "browser", [PY, "tools/test_emu42_statistics.py", BASE, "--full"]),
    ("emu42-registers", "browser", [PY, "tools/test_emu42_registers.py", "--base", BASE]),
    ("sidepane", "browser", [PY, "tools/test_sidepane.py", "--base", BASE]),
    ("topbar", "browser", [PY, "tools/test_topbar.py", BASE]),
    ("on-top", "browser", [PY, "tools/test_on_top.py", BASE]),
    ("on-top-firefox", "browser", [PY, "tools/test_on_top.py", BASE, "--browser", "firefox"]),
    ("toolbar-focus", "browser", [PY, "tools/test_toolbar_focus.py", BASE]),
    ("settings-layout", "browser", [PY, "tools/test_settings_layout.py", BASE]),
    ("settings-layout-firefox", "browser", [PY, "tools/test_settings_layout.py", BASE, "--browser", "firefox"]),
    ("toolbar-focus-firefox", "browser", [PY, "tools/test_toolbar_focus.py", BASE, "--browser", "firefox"]),
    ("replacement-focus", "browser", [PY, "tools/test_replacement_focus.py", BASE]),
    ("replacement-focus-firefox", "browser", [PY, "tools/test_replacement_focus.py", BASE, "--browser", "firefox"]),
    ("model-list", "browser", [PY, "tools/test_model_list.py", BASE]),
    ("questions", "browser", [PY, "tools/test_questions.py", BASE]),
    ("help-books", "browser", [PY, "tools/test_help_books.py", BASE]),
    ("face-outline", "browser", [PY, "tools/test_face_outline.py", BASE]),
    ("compact-corners", "browser", [PY, "tools/test_compact_corners.py", BASE]),
    ("angle-annunciators", "browser", [PY, "tools/test_angle_annunciators.py", BASE]),
    ("paste-symbols", "browser", [PY, "tools/test_paste_symbols.py", BASE]),
    ("paste-symbols-firefox", "browser", [PY, "tools/test_paste_symbols.py", BASE, "--browser", "firefox"]),
    ("paste-result", "browser", [PY, "tools/test_paste_result.py", BASE]),
    ("paste-result-firefox", "browser", [PY, "tools/test_paste_result.py", BASE, "--browser", "firefox"]),
    ("paste-guard", "browser", [PY, "tools/test_paste_guard.py", BASE, "chromium"]),
    ("paste-guard-firefox", "browser", [PY, "tools/test_paste_guard.py", BASE, "firefox"]),
    ("speed-throttle", "browser", [PY, "tools/test_speed_throttle.py", BASE]),
    ("real-printer", "browser", [PY, "tools/test_real_printer.py", BASE]),
    ("emu48-flash", "browser", [PY, "tools/test_emu48_flash.py", BASE]),
    ("emu48-flash-file", "browser", [PY, "tools/test_emu48_flash_file.py", BASE, "--only", "moved", "other"]),
    ("emu48-flash-file-coop", "browser", [PY, "tools/test_emu48_flash_file.py", BASE, "--build", "coop", "--only", "moved"]),
    ("emu48-first-start", "browser", [PY, "tools/test_emu48_first_start.py", BASE]),
    ("emu48-card-apply", "browser", [PY, "tools/test_emu48_card_apply.py", BASE, "--model", "S"]),
    ("business-sign-key", "browser", [PY, "tools/test_business_sign_key.py", "--base", BASE]),
    ("emu71", "browser", [PY, "tools/test_emu71.py", BASE]),
    ("emu71-bigscreen", "browser", [PY, "tools/test_emu71_bigscreen.py", "--base", BASE]),
    ("emu71-main-ram", "browser", [PY, "tools/test_emu71_main_ram.py", "--base", BASE]),
    ("emu71-beep", "browser", [PY, "tools/test_emu71_beep.py", BASE]),
    ("start-help", "browser", [PY, "tools/test_start_help.py"]),
    ("start-help-firefox", "browser", [PY, "tools/test_start_help.py", "--browser", "firefox"]),
    ("emu71-date", "browser", [PY, "tools/test_emu71_date.py", BASE]),
    ("emu71-wait", "browser", [PY, "tools/test_emu71_wait.py", "--base", BASE, "--build", "threads"]),
    ("emu71-wait-coop", "browser", [PY, "tools/test_emu71_wait.py", "--base", BASE, "--build", "coop"]),
    ("emu71-paste", "browser", [PY, "tools/test_emu71_paste.py", "--base", BASE]),
    ("emu71-paste-coop", "browser", [PY, "tools/test_emu71_paste.py", "--base", BASE, "--build", "coop"]),
    ("emu71-broken-load", "browser", [PY, "tools/test_emu71_broken_load.py", "--base", BASE]),
    ("emu71-broken-load-coop", "browser", [PY, "tools/test_emu71_broken_load.py", "--base", BASE, "--build", "coop"]),
    ("emu71-broken-load-firefox", "browser", [PY, "tools/test_emu71_broken_load.py", "--base", BASE, "--browser", "firefox"]),
    ("emu71-paste-large-screen", "browser", [PY, "tools/test_emu71_paste.py", "--base", BASE, "--large-screen"]),
    ("emu71-drive-write", "browser", [PY, "tools/test_emu71_drive_write.py", "--base", BASE]),
    ("emu71-drive-write-coop", "browser", [PY, "tools/test_emu71_drive_write.py", "--base", BASE, "--build", "coop"]),
    ("emu71-first-disk", "browser", [PY, "tools/test_emu71_first_disk.py", "--base", BASE]),
    ("emu71-missing-image", "browser", [PY, "tools/test_emu71_missing_image.py", "--base", BASE]),
    ("emu71-first-disk-coop", "browser", [PY, "tools/test_emu71_first_disk.py", "--base", BASE, "--build", "coop"]),
    ("emu71-missing-image-coop", "browser", [PY, "tools/test_emu71_missing_image.py", "--base", BASE, "--build", "coop"]),
    ("emu71-drive-swap", "browser", [PY, "tools/test_emu71_drive_swap.py", "--base", BASE]),
    ("emu71-drive-swap-coop", "browser", [PY, "tools/test_emu71_drive_swap.py", "--base", BASE, "--build", "coop"]),
    ("emu71-drive-swap-firefox", "browser", [PY, "tools/test_emu71_drive_swap.py", "--base", BASE, "--browser", "firefox"]),
    ("emu71-drive-close", "browser", [PY, "tools/test_emu71_drive_close.py", "--base", BASE]),
    ("emu71-drive-close-coop", "browser", [PY, "tools/test_emu71_drive_close.py", "--base", BASE, "--build", "coop"]),
    ("emu71-bracket-keys", "browser", [PY, "tools/test_emu71_bracket_rollover.py", BASE]),
    *[(f"keys-after-pause-{model}", "browser", [PY, "tools/test_keys_after_pause.py", BASE, "--model", model])
      for model in ("28c", "42s", "48gx", "71b")],
    ("emu71-first-start", "browser", [PY, "tools/test_emu71_first_start.py", BASE]),
    ("emu71-start-time", "browser", [PY, "tools/test_emu71_start_time.py", BASE]),
    ("reset-memory", "browser", [PY, "tools/test_reset_memory.py", BASE]),
    ("two-tabs", "browser", [PY, "tools/test_two_tabs.py", BASE]),
    ("hidden-while-opening", "browser", [PY, "tools/test_hidden_while_opening.py", BASE]),
    ("regular-save", "browser", [PY, "tools/test_regular_save.py", BASE]),
    ("regular-save-firefox", "browser", [PY, "tools/test_regular_save.py", BASE, "--browser", "firefox"]),
    ("two-tabs-card", "browser", [PY, "tools/test_two_tabs_card.py", BASE]),
    ("two-tabs-card-firefox", "browser", [PY, "tools/test_two_tabs_card.py", BASE, "--browser", "firefox"]),
    ("closing-copy", "browser", [PY, "tools/test_closing_copy.py", BASE]),
    ("closing-copy-firefox", "browser", [PY, "tools/test_closing_copy.py", BASE, "--browser", "firefox"]),
    ("image-storage", "browser", [PY, "tools/test_image_storage.py", BASE]),
    *[(f"media-{cut}{suffix}", "browser",
       [PY, "tools/test_media_saves.py", cut, "--base", BASE, "--browser", browser])
      for cut in ("checkpoint", "move") for browser, suffix in (("chromium", ""), ("firefox", "-firefox"))],
    ("closing-images", "browser", [PY, "tools/test_closing_images.py", BASE]),
    ("closing-images-firefox", "browser", [PY, "tools/test_closing_images.py", BASE, "--browser", "firefox"]),
    ("image-moment", "browser", [PY, "tools/test_image_moment.py", BASE]),
    ("image-moment-firefox", "browser", [PY, "tools/test_image_moment.py", BASE, "--browser", "firefox"]),
    ("two-tabs-disk", "browser", [PY, "tools/test_two_tabs_disk.py", "--base", BASE, "--rounds", "1"]),
    ("two-tabs-disk-firefox", "browser", [PY, "tools/test_two_tabs_disk.py", "--base", BASE, "--rounds", "1", "--browser", "firefox"]),
    ("two-tabs-sd", "browser", [PY, "tools/test_two_tabs_sd.py", BASE]),
    ("two-tabs-sd-firefox", "browser", [PY, "tools/test_two_tabs_sd.py", BASE, "--browser", "firefox"]),
    ("card-quick-copy", "browser", [PY, "tools/test_card_quick_copy.py", "--base", BASE, "--rounds", "5"]),
    ("pending-save", "browser", [PY, "tools/test_pending_save.py", BASE]),
    ("pending-save-firefox", "browser", [PY, "tools/test_pending_save.py", BASE, "--browser", "firefox"]),
    ("closing-save", "browser", [PY, "tools/test_closing_save.py", BASE]),
    ("closing-miss", "browser", [PY, "tools/test_closing_miss.py", BASE]),
    ("closing-miss-firefox", "browser", [PY, "tools/test_closing_miss.py", BASE, "--browser", "firefox"]),
    ("storage-silent", "browser", [PY, "tools/test_storage_silent.py", BASE]),
    ("storage-silent-firefox", "browser", [PY, "tools/test_storage_silent.py", BASE, "--browser", "firefox"]),
    ("closing-save-2mb", "browser", [PY, "tools/test_closing_save.py", BASE, "--card", "2048"]),
    ("closing-save-tabs", "browser", [PY, "tools/test_closing_save.py", BASE, "--tabs", "--card", "128", "--rounds", "5"]),
    ("two-tabs-firefox", "browser", [PY, "tools/test_two_tabs.py", BASE, "--browser", "firefox"]),
    ("open-state", "browser", [PY, "tools/test_open_state.py", BASE]),
    ("state-models", "browser", [PY, "tools/test_state_models.py", BASE]),
    ("open-state-firefox", "browser", [PY, "tools/test_open_state.py", BASE, "--browser", "firefox"]),
    ("28c-memory", "browser", [PY, "tools/test_28c_memory.py", BASE]),
    ("28c-memory-firefox", "browser", [PY, "tools/test_28c_memory.py", BASE, "--browser", "firefox"]),
    ("28c-room", "browser", [PY, "tools/test_28c_room.py", BASE]),
    ("28c-room-firefox", "browser", [PY, "tools/test_28c_room.py", BASE, "--browser", "firefox"]),
    *[(f"typing-order-{model}", "browser", [PY, "tools/test_typing_order.py", BASE, "--repeats", "1", "--only", model.upper()])
      for model in ("17bii", "38g", "48gx")],
    ("make-deps", "browser", [PY, "tools/test_make_deps.py"]),
    # The HP-71B Ports and Large Screen zoom run in the release tier, on the package.
    ("family-switch", "release", [PY, "tools/test_family_switch.py", "--base", BASE]),
    ("large-screen-zoom", "release", [PY, "tools/test_emu71_zoom.py", "--base", BASE]),
    ("ports", "release", [PY, "tools/test_emu71_ports.py", "--base", BASE]),
    ("about-package", "release", [PY, "tools/test_about.py", BASE, "--package"]),
    ("no-selftest", "release", [PY, "tools/test_no_selftest.py", BASE]),
    ("no-selftest-firefox", "release", [PY, "tools/test_no_selftest.py", BASE, "--browser", "firefox"]),
    ("package-notices", "release", [PY, "tools/check_artifact_notices.py", "--hosted", "{package}"]),
    ("package-privacy", "release", [PY, "tools/check_package_privacy.py", "--require-terms", "{package}"]),
    ("lite-sizes", "lite", [PY, "tools/test_lite_sizes.py"]),
    ("lite-pages", "lite", [PY, "tools/check_artifact_notices.py", "--lite", "{lite-package}"]),
    ("lite-notices", "lite", [PY, "lite/test_notices.py", "{lite-package}"]),
    ("lite-running-session", "lite", [PY, "lite/test_running_session.py", "{lite-package}"]),
    ("lite-icons", "lite", [PY, "lite/test_favicon.py", "{lite-package}"]),
    ("lite-loading", "lite", [PY, "tools/test_loading.py", "--lite", "{lite-package}"]),
    ("lite-messages", "lite", [PY, "tools/test_lite_status.py", "{lite-package}"]),
    ("lite-settings-layout", "lite", [PY, "tools/test_settings_layout.py", "--lite", "{lite-package}"]),
    ("lite-settings-layout-firefox", "lite", [PY, "tools/test_settings_layout.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-lcd-grid", "lite", [PY, "tools/test_lcd_grid.py", "--lite", "{lite-package}",
                               "--models", "42s", "48gx", "71b", "32s", "10b"]),
    ("lite-display-timing", "lite", [PY, "tools/test_lite_timing.py", "--lite", "{lite-package}"]),
    ("lite-keys-after-pause", "lite", [PY, "tools/test_keys_after_pause.py", "--lite", "{lite-package}"]),
    ("lite-storage-silent", "lite", [PY, "tools/test_storage_silent.py", "--lite", "{lite-package}"]),
    ("lite-storage-silent-firefox", "lite", [PY, "tools/test_storage_silent.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-two-tabs", "lite", [PY, "tools/test_two_tabs.py", "--lite", "{lite-package}"]),
    ("lite-card-quick-copy", "lite", [PY, "tools/test_card_quick_copy.py", "--lite", "{lite-package}"]),
    ("lite-card-quick-copy-firefox", "lite", [PY, "tools/test_card_quick_copy.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-pending-save", "lite", [PY, "tools/test_pending_save.py", "--lite", "{lite-package}"]),
    ("lite-pending-save-firefox", "lite", [PY, "tools/test_pending_save.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-two-tabs-sd", "lite", [PY, "tools/test_two_tabs_sd.py", "--lite", "{lite-package}"]),
    ("lite-two-tabs-sd-firefox", "lite", [PY, "tools/test_two_tabs_sd.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-image-moment", "lite", [PY, "tools/test_image_moment.py", "--lite", "{lite-package}"]),
    *[(f"lite-media-{cut}{suffix}", "lite",
       [PY, "tools/test_media_saves.py", cut, "--lite", "{lite-package}", "--browser", browser])
      for cut in ("checkpoint", "move") for browser, suffix in (("chromium", ""), ("firefox", "-firefox"))],
    ("lite-two-tabs-disk", "lite", [PY, "tools/test_two_tabs_disk.py", "--lite", "{lite-package}/71b.html", "--rounds", "1"]),
    ("lite-two-tabs-disk-firefox", "lite", [PY, "tools/test_two_tabs_disk.py", "--lite", "{lite-package}/71b.html", "--rounds", "1", "--browser", "firefox"]),
    ("lite-open-state", "lite", [PY, "tools/test_open_state.py", "--lite", "{lite-package}"]),
    ("lite-open-state-firefox", "lite", [PY, "tools/test_open_state.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-28c-memory", "lite", [PY, "tools/test_28c_memory.py", "--lite", "{lite-package}"]),
    ("lite-28c-room", "lite", [PY, "tools/test_28c_room.py", "--lite", "{lite-package}"]),
    ("lite-28c-room-firefox", "lite", [PY, "tools/test_28c_room.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-replacement-focus", "lite", [PY, "tools/test_replacement_focus.py", "--lite", "{lite-package}"]),
    ("lite-replacement-focus-firefox", "lite", [PY, "tools/test_replacement_focus.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-on-top", "lite", [PY, "tools/test_on_top.py", "--lite", "{lite-package}"]),
    ("lite-on-top-firefox", "lite", [PY, "tools/test_on_top.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-toolbar-focus", "lite", [PY, "tools/test_toolbar_focus.py", "--lite", "{lite-package}"]),
    ("lite-toolbar-focus-firefox", "lite", [PY, "tools/test_toolbar_focus.py", "--lite", "{lite-package}", "--browser", "firefox"]),
    ("lite-paste", "lite", [PY, "tools/test_emu71_paste.py", "--lite", "{lite-package}/71b.html"]),
    ("lite-wait", "lite", [PY, "tools/test_emu71_wait.py", "--lite", "{lite-package}"]),
    ("lite-broken-load", "lite", [PY, "tools/test_emu71_broken_load.py", "--lite", "{lite-package}"]),
    ("lite-drive-write", "lite", [PY, "tools/test_emu71_drive_write.py", "--lite", "{lite-package}/71b.html"]),
    ("lite-first-disk", "lite", [PY, "tools/test_emu71_first_disk.py", "--lite", "{lite-package}/71b.html"]),
    ("lite-missing-image", "lite", [PY, "tools/test_emu71_missing_image.py", "--lite", "{lite-package}/71b.html"]),
    ("lite-drive-swap", "lite", [PY, "tools/test_emu71_drive_swap.py", "--lite", "{lite-package}/71b.html"]),
    ("lite-drive-close", "lite", [PY, "tools/test_emu71_drive_close.py", "--lite", "{lite-package}/71b.html"]),
    ("lite-angle-annunciators", "lite", [PY, "tools/test_angle_annunciators.py", "--lite", "{lite-package}"]),
    ("lite-paste-result", "lite", [PY, "tools/test_paste_result.py", "--lite", "{lite-package}"]),
    ("lite-paste-symbols", "lite", [PY, "tools/test_paste_symbols.py", "--lite", "{lite-package}"]),
    ("lite-flash-file", "lite", [PY, "tools/test_emu48_flash_file.py", "--lite", "{lite-package}", "--only", "moved"]),
    ("lite-first-start", "lite", [PY, "tools/test_emu71_first_start.py", "--lite", "{lite-package}"]),
]

# About how long each browser and release suite takes alone, in seconds: the
# longest start first so that the last to finish is a short one.
SECONDS = {"settings-layout": 200, "settings-layout-firefox": 260, "lite-settings-layout": 90, "lite-settings-layout-firefox": 110, "keyboard-symbols-graphing": 870, "keyboard-symbols-49": 275, "keyboard-symbols-48": 250, "display-registration": 565,
           "annunciator-repaint": 545, "compact-annunciators": 400, "keyboard-symbols-graphing-firefox": 535,
           "keyboard-symbols-business": 140, "keyboard-symbols-scientific": 100,
           "keyboard-symbols-49-firefox": 305, "keyboard-symbols-48-firefox": 285,
           "emu42-registers": 185, "pioneer-resize": 180, "replacement-focus": 200, "replacement-focus-firefox": 260, "on-top": 420, "on-top-firefox": 480, "lite-on-top": 120, "lite-on-top-firefox": 140, "toolbar-focus": 90, "toolbar-focus-firefox": 100, "lite-toolbar-focus": 70, "lite-toolbar-focus-firefox": 80, "lite-replacement-focus": 90, "lite-replacement-focus-firefox": 120, "paste-guard": 620, "paste-guard-firefox": 620, "topbar": 1050, "speed-throttle": 180, "face-outline": 165,
           "annunciator-repaint-firefox": 150, "keyboard-symbols-business-firefox": 100, "compact-annunciators-firefox": 110,
           "emu71-bigscreen": 240, "typing-order-17bii": 600, "typing-order-38g": 400, "typing-order-48gx": 450, "emu71-main-ram": 60, "emu71-beep": 60, "emu71-bracket-keys": 60, "emu48-first-start": 85, "audit-regressions": 70, "display-registration-firefox": 70,
           "real-printer": 65, "emu71": 60, "start-errors": 50, "model-urls": 35, "emu48-flash": 25, "emu48-flash-file": 420, "emu48-flash-file-coop": 240, "lite-flash-file": 240, "page-error-guard": 25,
           "sound-output": 20, "shared-rom-sessions": 60, "business-sign-key": 20, "slow-computer-keys": 75, "slow-computer-keys-38g": 60, "slow-computer-keys-28c": 50, "program-reads-keys": 85, "sidepane": 20, "emu48-card-apply": 5,
           "ports": 165, "large-screen-zoom": 95, "family-switch": 35, "lite-notices": 445,
           "loading-files": 510, "loading-files-firefox": 530,
           "closing-copy": 390, "closing-copy-firefox": 390,
           "image-storage": 130, "image-moment": 150, "image-moment-firefox": 150, "lite-image-moment": 150, "closing-images": 180, "closing-images-firefox": 180,
           "two-tabs-disk": 360, "two-tabs-disk-firefox": 360,
           "two-tabs-sd": 120, "two-tabs-sd-firefox": 120,
           "keys-after-pause-71b": 300, "lite-keys-after-pause": 500, "reset-memory": 350,
           "two-tabs": 420, "two-tabs-firefox": 420, "two-tabs-card": 900, "two-tabs-card-firefox": 900, "card-quick-copy": 900, "lite-card-quick-copy": 600, "lite-card-quick-copy-firefox": 700, "closing-save": 400, "closing-miss": 900, "closing-miss-firefox": 1100, "closing-save-2mb": 500, "closing-save-tabs": 300, "regular-save": 2700, "regular-save-firefox": 2700, "lite-two-tabs": 180,
           "open-state": 420, "state-models": 300, "open-state-firefox": 420, "lite-open-state": 200, "lite-open-state-firefox": 200,
           "28c-memory": 480, "28c-memory-firefox": 480, "lite-28c-memory": 360, "paste-result": 600, "paste-result-firefox": 700, "lite-paste-result": 600, "28c-room": 900, "28c-room-firefox": 900, "lite-28c-room": 900, "lite-28c-room-firefox": 900,
           "emu71-broken-load": 1500, "emu71-broken-load-coop": 1500, "emu71-broken-load-firefox": 1500, "lite-broken-load": 1500,
           "emu71-paste": 240, "emu71-paste-large-screen": 300, "emu71-paste-coop": 240, "lite-paste": 240,
           "emu71-drive-write": 180, "emu71-drive-write-coop": 180, "lite-drive-write": 180,
           "emu71-first-disk": 240, "emu71-missing-image": 300, "emu71-missing-image-coop": 300, "lite-missing-image": 240, "emu71-first-disk-coop": 240, "lite-first-disk": 60,
           "emu71-drive-close": 240, "emu71-drive-close-coop": 240, "lite-drive-close": 240, "emu71-drive-swap": 500, "emu71-drive-swap-coop": 500, "emu71-drive-swap-firefox": 700, "lite-drive-swap": 500,
           "emu71-first-start": 480, "emu71-start-time": 240, "lite-first-start": 120}

MANUAL = {
    "test_emu71_cut_disk.py / test_emu71_cut_screen.py / test_emu71_foreign_journal.py / test_nested_objects.py / test_own_rom.py":
        "these repairs are in the emulator cores after those of version 1.1: not run with the cores pinned here",
    "test_emu71_drive_from_1_0.py": "needs the packages of version 1.0 and of this one; a drive image that 1.0 wrote to",
    "test_hosting.py": "needs --package DIR (an unpacked release); each hosting path, Chromium and Firefox",
    "test_update_from_1_0.py": "needs the unpacked packages of version 1.0 and of this one with the dates of their ZIP files, Chromium and Firefox",
    "test_saved_by_1_0.py": "needs the unpacked packages of version 1.0 and of this one, web and Lite, Chromium and Firefox",
    "test_upgrade_pair.py": "needs the hosted URLs of version 1.0 and this one, Chromium and Firefox",
    "test_back_to_1_0.py": "needs the unpacked packages of version 1.0 and of this one, web and Lite, Chromium and Firefox",
    "test_update_cache.py": "stages two releases; the update shows the new faceplate",
    "test_coop_lock.py / test_key_order.py": "stress runs of the single-thread build",
    "test_emu48_sd_card.py": "SD card images on the HP 49g+ and 50g",
    "test_keyboard_tab.py": "the Keyboard tab and the faceplate cursor",
}


# Files of the checks above that another file runs.
HELPERS = {
    "test_keyboard_maps.cjs": "test_keyboard_maps.py",
    "test_audio_queue.c": "test_audio_queue.py",
}


def skipped_parts(code, output):
    """What a check says it did not test; None if it does not say so."""
    lines = output.splitlines()
    # A test framework that skips on its own still ends with 0.
    quiet = [line.strip() for line in lines if re.match(r"OK \(.*skipped=[1-9]|(#|ℹ) skipped [1-9]", line.strip())]
    named = [line.split("SKIPPED", 1)[1].strip(" :") for line in lines if line.startswith("SKIPPED")]
    if code != SKIPPED and not (code == 0 and (named or quiet)):
        return None
    return named + quiet or ["no reason given"]


def time_limit(name):
    """Seconds a check may take: twice what its suite takes alone, and never under ten minutes."""
    return max(600, 2 * SECONDS.get(name, 60))


def run_limited(argv, limit, **options):
    """(exit code, output) of argv; after `limit` seconds it and what it started are killed (code 124)."""
    child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                             start_new_session=True, **options)
    try:
        output = child.communicate(timeout=limit)[0]
        return child.returncode, output
    except subprocess.TimeoutExpired:
        pass
    except BaseException:
        os.killpg(child.pid, signal.SIGKILL)
        raise
    os.killpg(child.pid, signal.SIGKILL)
    return 124, child.communicate()[0] + f"\nTIMEOUT: still running after {limit} s, killed"


def wait_for(url, seconds=15):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2).close()
            return True
        except OSError:
            time.sleep(0.3)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tier", default="static", choices=("static", "smoke", "browser", "release", "lite", "all"))
    ap.add_argument("--only", nargs="+", help="check names (see --list)")
    ap.add_argument("--port", type=int, default=8421)
    ap.add_argument("--package", help="release tier: the release .zip or its unpacked folder")
    ap.add_argument("--lite-package", help="Lite ZIP or page directory to check")
    ap.add_argument("--source-package", help="also check privacy in this source ZIP")
    ap.add_argument("--life-dir", help="folder with LIFELEX.dat and LIFEVID.dat (docs/TESTING.md)")
    ap.add_argument("--reversi", help="the file reversi.b71 (docs/TESTING.md)")
    ap.add_argument("--allow-skip", nargs="+", default=[], metavar="NAME", help="checks that may leave something untested")
    ap.add_argument("--jobs", type=int, default=4, help="browser and release suites run at a time")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="print the commands only")
    args = ap.parse_args()

    if args.list:
        for name, tier, argv in CHECKS:
            print(f"{tier:8} {name}")
        print("\nRun by hand:")
        for suite, why in MANUAL.items():
            print(f"  {suite}: {why}")
        return 0

    if args.tier == "all":
        tiers = {"static", "smoke", "browser"} | ({"release"} if args.package else set())
        if args.lite_package:
            tiers.add("lite")
    else:
        tiers = {args.tier}
    if "release" in tiers and not args.package:
        print("the release tier needs --package (make check TIER=release PACKAGE=...)", file=sys.stderr)
        return 2
    if "lite" in tiers and not args.lite_package:
        print("the lite tier needs --lite-package", file=sys.stderr)
        return 2
    selected = [c for c in CHECKS if c[1] in tiers and (not args.only or c[0] in args.only)]
    invalid = set(args.only or []) - {name for name, _, _ in selected}
    if invalid:
        print(f"Unknown checks or outside tier {args.tier}: {', '.join(sorted(invalid))}", file=sys.stderr)
        return 2
    unknown = set(args.allow_skip) - {name for name, _, _ in CHECKS}
    if unknown:
        print(f"--allow-skip: unknown checks: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    base = f"http://127.0.0.1:{args.port}/"
    # The release folder has its own server: on the next port when the
    # browser tier serves the source tree on --port.
    release_port = args.port + 1 if "browser" in tiers else args.port
    release_base = f"http://127.0.0.1:{release_port}/"
    bases = {"browser": base, "release": release_base}

    def check_args(check):
        name, tier, argv = check
        command = [a.replace(BASE, bases.get(tier, base)).replace("{package}", args.package or "")
                   .replace("{lite-package}", args.lite_package or "")
                   for a in argv]
        if name == "package-notices" and args.lite_package:
            command += ["--lite", args.lite_package]
        # The checks run in the repository's folder: a relative path means the caller's.
        if "broken-load" in name and args.life_dir:
            command += ["--lex", os.path.join(os.path.abspath(args.life_dir), "LIFELEX.dat")]
        if name in ("emu71-bigscreen", "emu71-main-ram") and args.life_dir:
            command += ["--life-dir", os.path.abspath(args.life_dir)]
        if name == "emu71-bigscreen" and args.reversi:
            command += ["--reversi", os.path.abspath(args.reversi)]
        if name == "package-privacy":
            command.extend(path for path in (args.source_package, args.lite_package) if path)
        return command

    printing = threading.Lock()

    def run(check):
        name, tier, _ = check
        argv = check_args(check)
        started = time.time()
        # PYTHONUNBUFFERED: what a check printed before it was killed is still shown
        code, output = run_limited(argv, time_limit(name), cwd=ROOT,
                                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1",
                                            EMU_WEB_PAGE_ERRORS="fail",
                                            PYTHONPATH=os.pathsep.join(filter(None, [str(ROOT / "tools" / "guard"),
                                                                                     os.environ.get("PYTHONPATH")]))))
        lines = output.strip().splitlines()
        skipped = skipped_parts(code, output)
        result = (name, tier, code, time.time() - started, lines[-1:] or [""], skipped)
        with printing:
            print(f"{'SKIPPED' if skipped else 'PASS' if code == 0 else 'FAIL':4} {name} {result[3]:.1f}s", flush=True)
            for part in skipped or ():
                print(f"  {name}: not tested: {part}", flush=True)
            if code != 0 and not skipped:   # at once: a later check may run for a long time
                print("\n".join(f"  {name}| {line}" for line in lines[-60:]), flush=True)
        return result

    serial = [c for c in selected if c[1] not in bases]
    pooled = sorted((c for c in selected if c[1] in bases), key=lambda c: -SECONDS.get(c[0], 60))
    results = []
    if args.dry_run:
        for check in serial + pooled:
            print(" ".join(check_args(check)))
        return 0

    needed = {tier for _, tier, _ in pooled}
    if "browser" in needed and not (ROOT / "web/bundled-roms").is_dir():
        print("web/bundled-roms is missing: see docs/BUNDLED-ROMS.md", file=sys.stderr)
        return 2
    with ExitStack() as resources:
        def start_server(cwd, argv, url):
            # Anything already answering there would be tested in this tree's place.
            try:
                urllib.request.urlopen(url, timeout=2).close()
                busy = True
            except urllib.error.HTTPError:
                busy = True
            except OSError:
                busy = False
            if busy:
                raise SystemExit(f"{url} is already in use: choose another --port")
            server = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            # Callbacks run in reverse order, including on setup errors.
            resources.callback(server.wait)
            resources.callback(server.terminate)
            return wait_for(url)

        if "release" in needed:
            package = Path(args.package).resolve()
            if package.is_file():
                root = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="emu-web-release-")))
                with zipfile.ZipFile(package) as z:
                    z.extractall(root)
                folders = [p for p in root.iterdir() if p.is_dir()]
                package = folders[0] if len(folders) == 1 else root
            if not (package / "serve.py").is_file() or not (package / "index.html").is_file():
                print(f"{package} is not a release folder (no serve.py or index.html)", file=sys.stderr)
                return 2
            if not start_server(package, [PY, "serve.py", str(release_port), "--no-browser"], release_base):
                print(f"the release serve.py did not answer on {release_base}", file=sys.stderr)
                return 2
        if "browser" in needed and not start_server(ROOT, [PY, "tools/serve.py", str(args.port)], base):
            print(f"tools/serve.py did not answer on {base}", file=sys.stderr)
            return 2

        results += [run(c) for c in serial]
        with concurrent.futures.ThreadPoolExecutor(max(1, args.jobs)) as pool:
            results += pool.map(run, pooled)
    order = [c[0] for c in CHECKS]
    results.sort(key=lambda r: order.index(r[0]))

    width = max(len(r[0]) for r in results) if results else 4
    for name, tier, code, seconds, last, skipped in results:
        status = "SKIPPED" if skipped else "PASS" if code == 0 else f"FAIL ({code})"
        print(f"{status:9} {tier:8} {name:{width}} {seconds:6.1f}s  {(skipped or last)[0][:100]}")
    incomplete = [r for r in results if r[5]]
    failed = [r for r in results if r[2] != 0 and not r[5]]
    print(f"\n{len(results) - len(failed) - len(incomplete)} passed, {len(failed)} failed, {len(incomplete)} skipped")
    for name, *_, skipped in incomplete:
        for part in skipped:
            print(f"  not tested{' (allowed)' if name in args.allow_skip else ''}: {name}: {part}")
    missing = [r[0] for r in incomplete if r[0] not in args.allow_skip]
    if args.tier == "all" and not args.only:   # "all" asks for everything
        for tier, option in (("release", "--package"), ("lite", "--lite-package")):
            if tier not in tiers:
                print(f"  not tested: the {tier} tier: needs {option}")
                missing.append(f"{tier} tier")
    allowed = "; ".join(f"{r[0]} ({', '.join(r[5])})" for r in incomplete if r[0] in args.allow_skip)
    if missing:
        print("NOT COMPLETE: " + ", ".join(missing))
    elif allowed and not failed:
        print("PASSED, allowed to skip: " + allowed)
    return 1 if failed else SKIPPED if missing else 0


if __name__ == "__main__":
    sys.exit(main())
