# SPDX-License-Identifier: GPL-2.0-or-later
"""Fail a browser check on any uncaught page error or unhandled promise rejection.

tools/run_checks.py puts this folder first on PYTHONPATH of every check it runs,
so Python loads this file at start-up. It wraps the Playwright objects that make
browser contexts (Browser.new_context, Browser.new_page, launch_persistent_context),
listens for the contexts' "weberror" event (every uncaught exception and unhandled
rejection of any page in the context, in Chromium and Firefox) and, when the check
ends, prints each error and sets exit status 1. A check that expects an error
sets EMU_WEB_ALLOW_PAGE_ERRORS to a regular expression; matching messages are
ignored. A check that expects errors in one context only, and looks at them itself,
sets expect_page_errors = True on that context. Outside run_checks nothing changes.
"""
import atexit
import os
import re
import sys

if os.environ.get("EMU_WEB_PAGE_ERRORS") == "fail":
    ERRORS = []
    _allow = os.environ.get("EMU_WEB_ALLOW_PAGE_ERRORS")
    _allow = re.compile(_allow) if _allow else None

    def _watch(context):
        if context is None or getattr(context, "_emuweb_watched", False):
            return context
        context._emuweb_watched = True

        def on_error(web_error):
            if getattr(context, "expect_page_errors", False):
                return
            message = str(web_error.error)
            if _allow and _allow.search(message):
                return
            page = web_error.page
            ERRORS.append(f"{page.url if page else '?'}: {message.splitlines()[0][:300] if message else '?'}")
        context.on("weberror", on_error)
        return context

    try:
        from playwright.sync_api import _generated as _g

        _new_context = _g.Browser.new_context
        _new_page = _g.Browser.new_page
        _persistent = _g.BrowserType.launch_persistent_context

        def new_context(self, *a, **k):
            return _watch(_new_context(self, *a, **k))

        def new_page(self, *a, **k):
            page = _new_page(self, *a, **k)
            _watch(page.context)
            return page

        def launch_persistent_context(self, *a, **k):
            return _watch(_persistent(self, *a, **k))

        _g.Browser.new_context = new_context
        _g.Browser.new_page = new_page
        _g.BrowserType.launch_persistent_context = launch_persistent_context
    except Exception as error:  # Playwright not installed: nothing to watch.
        print(f"page-error guard inactive: {error}", file=sys.stderr)

    @atexit.register
    def _report():
        if ERRORS:
            sys.stdout.flush()
            print(f"FAIL page errors ({len(ERRORS)}):", file=sys.stderr)
            for line in dict.fromkeys(ERRORS):
                print("  " + line, file=sys.stderr)
            sys.stderr.flush()
            os._exit(1)
