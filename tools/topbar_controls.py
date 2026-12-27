"""Reach the page's controls as a user does: through the top bar. GPL-2.0-or-later.

The faceplate, its variants and the LCD delay are in the Appearance dialog, with
the Large Screen and HP-IL groups; speed,
sound and the state buttons are in Settings; Factory reset is in Reset; KML
Log and About are dialogs of Help's menu.
"""
_DIALOGS = {"appearancedlg": "#b-appearance", "resetdlg": "#b-reset",
            "settings": "#settings-link"}  # Lite
_HELP = ("kmllog", "about")


def _open(page, selector):
    if page.locator("#tab-settings " + selector).count():
        open_panel(page, "settings")
        return "tab-settings"
    dialog = page.evaluate("s => document.querySelector(s).closest('dialog').id", selector)
    if not page.evaluate("id => document.getElementById(id).open", dialog):
        page.click(_DIALOGS[dialog])
    return dialog


def _close(page, dialog):
    if dialog == "tab-settings":
        if page.is_visible("#tab-settings"):
            page.click("#b-settings")
        return
    page.evaluate("id => document.getElementById(id).close()", dialog)


def select(page, selector, value, **options):
    """Choose in a list of a dialog."""
    if selector == "#skin":       # the web page shows the list as radios: keep its value
        page.evaluate("v => { const list = document.getElementById('skin'); list.value = v; list.onchange(); }", value)
        return
    dialog = _open(page, selector)
    if selector == "#speed":      # the web page shows the list as a slider
        index = page.evaluate("v => [...document.getElementById('speed').options].findIndex(o => o.value === v)", value)
        page.locator("#speed-range").fill(str(index), **options)
    else:
        page.select_option(selector, value, **options)
    _close(page, dialog)


def click(page, selector, **options):
    """Press a button of a dialog."""
    dialog = _open(page, selector)
    page.click(selector, **options)
    _close(page, dialog)


def check_box(page, selector, on=True):
    dialog = _open(page, selector)
    page.set_checked(selector, on)
    _close(page, dialog)


def open_panel(page, tab):
    """Show a panel; its button is left alone if the panel already shows.
    KML log, About, the Large Screen and HP-IL open in dialogs instead."""
    if tab in ("largescreen", "hpil"):
        if not page.evaluate("document.getElementById('appearancedlg').open"):
            page.click("#b-appearance")
    elif tab in _HELP:
        if not page.evaluate("t => document.getElementById(t + 'dlg').open", tab):
            page.click("#b-help")
            page.click(f'[data-dialog="{tab}"]')
    elif page.evaluate("t => !window.__emuwebPane.open().includes(t)", tab):
        page.click(f'[data-tab="{tab}"]')
