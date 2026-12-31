#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Battery Hub - Fedora / XFCE
---------------------------

Mostra nella barra delle applicazioni (AppIndicator / StatusNotifierItem)
la percentuale di batteria dei dispositivi wireless connessi (Bluetooth e
ricevitori USB wireless).

Interfaccia in stile moderno ("Battery Hub" per Windows): popup arrotondato,
card per ogni dispositivo, percentuale colorata e barra a pillola.
"""

import argparse
import re
import signal
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib, Gdk  # noqa: E402

# Carica AppIndicator (Ayatana prima, classic poi)
AppIndicator = None  # type: ignore
for _mod_name, _mod_ver in (
    ("AyatanaAppIndicator3", "0.1"),
    ("AppIndicator3", "0.1"),
):
    try:
        gi.require_version(_mod_name, _mod_ver)
        break
    except Exception:
        continue

if AppIndicator is None:
    try:
        from gi.repository import AyatanaAppIndicator3 as AppIndicator  # type: ignore
    except Exception:
        try:
            from gi.repository import AppIndicator3 as AppIndicator  # type: ignore
        except Exception:
            AppIndicator = None

try:
    import dbus  # type: ignore

    DBUS_AVAILABLE = True
except Exception:
    DBUS_AVAILABLE = False

APP_ID = "battery-hub"
INDICATOR_ICON = "battery-full-charged-symbolic"
REFRESH_SECONDS = 30

ICON_BY_TYPE = {
    "mouse": "input-mouse-symbolic",
    "keyboard": "input-keyboard-symbolic",
    "headset": "audio-headset-symbolic",
    "headphones": "audio-headphones-symbolic",
    "gamepad": "input-gaming-symbolic",
    "touchpad": "input-touchpad-symbolic",
    "touchscreen": "input-touchscreen-symbolic",
    "tablet": "input-tablet-symbolic",
    "pen": "input-tablet-symbolic",
    "remote": "input-remote-symbolic",
    "bluetooth": "network-wireless-symbolic",
    "usb": "input-mouse-usb-symbolic",
    "default": "computer-symbolic",
}

# ---------------------------------------------------------------------------
# CSS moderno
# ---------------------------------------------------------------------------

CSS = b"""
#hub-window {
    background-color: rgba(24, 24, 32, 0.98);
    border-radius: 16px;
    border: 1px solid rgba(255, 255, 255, 0.08);
    padding: 4px;
}
#hub-title {
    color: #ffffff;
    font-weight: 700;
    font-size: 15px;
}
#hub-subtitle {
    color: #9a9aab;
    font-size: 11px;
}
.card {
    background-color: rgba(255, 255, 255, 0.06);
    border-radius: 12px;
    padding: 12px;
}
.card-name {
    color: #ffffff;
    font-weight: 600;
}
.card-kind {
    color: #9a9aab;
    font-size: 11px;
}
.card-pct {
    font-weight: 800;
    font-size: 20px;
}
.pct-high { color: #3ddc84; }
.pct-mid  { color: #ffb020; }
.pct-low  { color: #ff5c5c; }
progressbar.battery-bar trough {
    background-color: rgba(255, 255, 255, 0.10);
    border-radius: 6px;
    min-height: 8px;
}
progressbar.battery-bar progress {
    border-radius: 6px;
    min-height: 8px;
}
progressbar.battery-bar.high progress { background-color: #3ddc84; }
progressbar.battery-bar.mid  progress { background-color: #ffb020; }
progressbar.battery-bar.low  progress { background-color: #ff5c5c; }
#empty-label { color: #9a9aab; }
button.hub-btn {
    background: rgba(255,255,255,0.06);
    border: none;
    color: #d0d0dd;
    border-radius: 8px;
    padding: 4px 10px;
}
button.hub-btn:hover { background: rgba(255,255,255,0.12); }
"""


def _run(cmd, timeout=8):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except FileNotFoundError:
        return 127, "", "comando non trovato: " + cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as exc:
        return 1, "", str(exc)


def _icon_for(kind):
    return ICON_BY_TYPE.get(kind, ICON_BY_TYPE["default"])


def _battery_icon(percentage):
    if percentage is None:
        return "battery-missing-symbolic"
    if percentage >= 80:
        return "battery-full-charged-symbolic"
    if percentage >= 60:
        return "battery-good-symbolic"
    if percentage >= 40:
        return "battery-medium-symbolic"
    if percentage >= 20:
        return "battery-low-symbolic"
    return "battery-empty-symbolic"


def _level_class(percentage):
    if percentage is None:
        return "mid"
    if percentage >= 50:
        return "high"
    if percentage >= 20:
        return "mid"
    return "low"


# ---------------------------------------------------------------------------
# Rilevazione dispositivi
# ---------------------------------------------------------------------------


class Device:
    __slots__ = ("uid", "name", "kind", "percentage", "source", "mac")

    def __init__(self, uid, name, kind, percentage, source, mac=""):
        self.uid = uid
        self.name = name
        self.kind = kind
        self.percentage = percentage
        self.source = source
        self.mac = mac

    def __repr__(self):
        return f"Device({self.name!r}, {self.percentage}%, {self.source})"


def _parse_bluetooth_battery_line(info_text):
    for line in info_text.splitlines():
        line = line.strip().lower()
        if "battery percentage" in line:
            m = re.search(r"\((\d{1,3})\)", line)
            if m:
                return int(m.group(1))
            m = re.search(r"(\d{1,3})\s*%", line)
            if m:
                return int(m.group(1))
    return None


def discover_bluez_dbus():
    devices = []
    if not DBUS_AVAILABLE:
        return devices
    try:
        bus = dbus.SystemBus()
        obj = bus.get_object("org.bluez", "/")
        mgr = dbus.Interface(obj, "org.freedesktop.DBus.ObjectManager")
        objects = mgr.GetManagedObjects()
    except Exception:
        return devices

    for path, interfaces in objects.items():
        dev = interfaces.get("org.bluez.Device1")
        if not dev or not bool(dev.get("Connected", False)):
            continue
        name = str(
            dev.get("Name") or dev.get("Alias") or dev.get("Address") or "Dispositivo Bluetooth"
        )
        mac = str(dev.get("Address", ""))
        pct = None
        batt_iface = interfaces.get("org.bluez.Battery1")
        if batt_iface and "Percentage" in batt_iface:
            try:
                pct = int(batt_iface["Percentage"])
            except (ValueError, TypeError):
                pct = None
        if pct is None:
            for iface_name, iface_props in interfaces.items():
                if "Battery1" in iface_name and "Percentage" in iface_props:
                    try:
                        pct = int(iface_props["Percentage"])
                    except (ValueError, TypeError):
                        pass
                    break
        devices.append(
            Device(f"bluez:{mac or path}", name, "bluetooth", pct, "bluez", mac)
        )
    return devices


def discover_bluetoothctl():
    devices = []
    rc, out, _ = _run(["bluetoothctl", "devices", "Connected"], timeout=10)
    if rc != 0 or not out:
        return devices
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("Device"):
            continue
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        mac, name = parts[1], parts[2]
        _, info, _ = _run(["bluetoothctl", "info", mac], timeout=10)
        pct = _parse_bluetooth_battery_line(info)
        devices.append(
            Device(f"btcli:{mac}", name, "bluetooth", pct, "bluetoothctl", mac)
        )
    return devices


def discover_upower():
    devices = []
    rc, out, _ = _run(["upower", "-e"], timeout=10)
    if rc != 0:
        return devices

    paths = [
        l.strip()
        for l in out.splitlines()
        if l.strip().startswith("/org/freedesktop/UPower/devices/")
    ]
    for path in paths:
        _, info, _ = _run(["upower", "-i", path], timeout=10)
        if not info:
            continue
        fields = {}
        for line in info.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                fields[k.strip()] = v.strip()

        model = fields.get("model") or fields.get("native-path") or path
        pct_raw = fields.get("percentage") or fields.get("capacity")
        pct = None
        if pct_raw:
            try:
                pct = int(float(str(pct_raw).replace("%", "")))
            except ValueError:
                pct = None

        devtype = fields.get("type", "").lower()
        kind = None
        if "mouse" in devtype:
            kind = "mouse"
        elif "keyboard" in devtype:
            kind = "keyboard"
        elif "headset" in devtype or "headphone" in devtype:
            kind = "headset"
        elif "gamepad" in devtype or "joystick" in devtype:
            kind = "gamepad"

        if kind is None:
            model_low = model.lower()
            if devtype == "battery" and any(
                p in model_low for p in ("unifying", "hidpp", "ibasso", "logitech")
            ):
                kind = "usb"
            else:
                continue

        devices.append(Device(f"upower:{path}", model, kind, pct, "upower"))
    return devices


def collect_devices():
    found = []
    found.extend(discover_bluez_dbus())
    if not found:
        found.extend(discover_bluetoothctl())
    found.extend(discover_upower())

    best = {}
    for d in found:
        key = d.name.strip().lower()
        if key not in best:
            best[key] = d
        else:
            prev = best[key]
            if d.percentage is not None and (
                prev.percentage is None or d.percentage > prev.percentage
            ):
                best[key] = d
            if not prev.mac and d.mac:
                prev.mac = d.mac
    return list(best.values())


# ---------------------------------------------------------------------------
# Applicazione
# ---------------------------------------------------------------------------


class BatteryHub:
    def __init__(self, debug=False, no_indicator=False):
        self.debug = debug
        self.no_indicator = no_indicator
        self.indicator = None
        self.status_icon = None
        self.menu = None
        self.window = None
        self._install_css()
        self._build_ui()

    def _install_css(self):
        try:
            provider = Gtk.CssProvider()
            provider.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        except Exception:
            pass

    def _set_indicator_icon(self, icon):
        if not self.indicator:
            return
        try:
            self.indicator.set_icon_full(icon, "Battery Hub")
        except Exception:
            try:
                self.indicator.set_icon(icon)
            except Exception:
                pass

    # -- UI -----------------------------------------------------------------
    def _build_ui(self):
        self.menu = Gtk.Menu()

        if AppIndicator and not self.no_indicator:
            self.indicator = AppIndicator.Indicator.new(
                APP_ID,
                INDICATOR_ICON,
                AppIndicator.IndicatorCategory.APPLICATION_STATUS,
            )
            self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            self.indicator.set_title("Battery Hub")
            self.indicator.set_menu(self.menu)
            self._update_indicator_label([])
        elif not self.no_indicator:
            self.status_icon = Gtk.StatusIcon.new_from_icon_name(INDICATOR_ICON)
            self.status_icon.set_title("Battery Hub")
            self.status_icon.connect("popup-menu", self._on_status_icon_popup)
            self.status_icon.connect("activate", self._toggle_window)

        # --- finestra popup moderna ---
        self.window = Gtk.Window.new(Gtk.WindowType.TOPLEVEL)
        self.window.set_name("hub-window")
        self.window.set_title("Battery Hub")
        self.window.set_decorated(False)
        self.window.set_resizable(False)
        self.window.set_keep_above(True)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_default_size(340, -1)
        self.window.connect("destroy", lambda w: w.hide())

        screen = self.window.get_screen()
        try:
            visual = screen.get_rgba_visual()
            if visual is not None:
                self.window.set_visual(visual)
            self.window.set_app_paintable(True)
        except Exception:
            pass

        self.window_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.window_vbox.set_margin_top(14)
        self.window_vbox.set_margin_bottom(14)
        self.window_vbox.set_margin_start(14)
        self.window_vbox.set_margin_end(14)
        self.window.add(self.window_vbox)

        # Header con titolo trascinabile e pulsanti
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        title = Gtk.Label.new("Battery Hub")
        title.set_name("hub-title")
        title.set_xalign(0)
        subtitle = Gtk.Label.new("Dispositivi wireless")
        subtitle.set_name("hub-subtitle")
        subtitle.set_xalign(0)
        title_box.pack_start(title, False, False, 0)
        title_box.pack_start(subtitle, False, False, 0)
        header.pack_start(title_box, True, True, 0)

        btn_refresh = Gtk.Button.new_from_icon_name(
            "view-refresh-symbolic", Gtk.IconSize.BUTTON
        )
        btn_refresh.set_relief(Gtk.ReliefStyle.NONE)
        btn_refresh.get_style_context().add_class("hub-btn")
        btn_refresh.set_tooltip_text("Aggiorna")
        btn_refresh.connect("clicked", lambda b: self._refresh(force_ui=True))
        header.pack_start(btn_refresh, False, False, 0)

        btn_close = Gtk.Button.new_from_icon_name(
            "window-close-symbolic", Gtk.IconSize.BUTTON
        )
        btn_close.set_relief(Gtk.ReliefStyle.NONE)
        btn_close.get_style_context().add_class("hub-btn")
        btn_close.set_tooltip_text("Chiudi")
        btn_close.connect("clicked", lambda b: self.window.hide())
        header.pack_start(btn_close, False, False, 0)

        # Rendere l'header trascinabile
        header.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        header.connect("button-press-event", self._on_header_press)
        self.window_vbox.pack_start(header, False, False, 0)

        # Contenitore card
        self.cards_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.window_vbox.pack_start(self.cards_box, True, True, 0)

        self.window.show_all()
        self.window.hide()

    def _on_header_press(self, widget, event):
        if event.button == 1:
            try:
                self.window.begin_move_drag(
                    event.button, int(event.x_root), int(event.y_root), event.time
                )
            except Exception:
                pass
        return False

    def _clear_menu(self):
        for child in self.menu.get_children():
            self.menu.remove(child)

    def _update_indicator_label(self, devices):
        if self.indicator:
            if devices:
                lowest = min(
                    (d for d in devices if d.percentage is not None),
                    key=lambda d: d.percentage,
                    default=None,
                )
                if lowest is not None:
                    self.indicator.set_label(f"{lowest.percentage}%", lowest.name)
                else:
                    self.indicator.set_label("?", "Battery Hub")
                self._set_indicator_icon(
                    _battery_icon(lowest.percentage if lowest else None)
                )
            else:
                self.indicator.set_label("–", "Battery Hub")
                self._set_indicator_icon(INDICATOR_ICON)

    def _build_menu(self, devices):
        self._clear_menu()

        if not devices:
            item = Gtk.MenuItem.new_with_label("Nessun dispositivo wireless")
            item.set_sensitive(False)
            self.menu.append(item)
        else:
            for d in sorted(
                devices, key=lambda x: (x.percentage is None, x.percentage or 101)
            ):
                pct_text = f"{d.percentage}%" if d.percentage is not None else "–%"
                item = Gtk.MenuItem.new_with_label(f"{d.name}  —  {pct_text}")
                item.connect("activate", self._on_device_clicked, d)
                self.menu.append(item)

        sep = Gtk.SeparatorMenuItem()
        self.menu.append(sep)

        item_open = Gtk.MenuItem.new_with_label("Apri Battery Hub")
        item_open.connect("activate", lambda i: self._toggle_window())
        self.menu.append(item_open)

        item_refresh = Gtk.MenuItem.new_with_label("Aggiorna ora")
        item_refresh.connect("activate", lambda i: self._refresh(force_ui=True))
        self.menu.append(item_refresh)

        item_quit = Gtk.MenuItem.new_with_label("Esci")
        item_quit.connect("activate", lambda i: Gtk.main_quit())
        self.menu.append(item_quit)

        self.menu.show_all()

    def _make_card(self, d):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        icon = Gtk.Image.new_from_icon_name(_icon_for(d.kind), Gtk.IconSize.DIALOG)
        top.pack_start(icon, False, False, 0)

        name_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        name = Gtk.Label.new(d.name)
        name.get_style_context().add_class("card-name")
        name.set_xalign(0)
        name.set_ellipsize(3)  # Pango.EllipsizeMode.END
        kind = Gtk.Label.new(d.kind.capitalize())
        kind.get_style_context().add_class("card-kind")
        kind.set_xalign(0)
        name_box.pack_start(name, False, False, 0)
        name_box.pack_start(kind, False, False, 0)
        top.pack_start(name_box, True, True, 0)

        pct = d.percentage
        pct_text = f"{pct}%" if pct is not None else "–"
        pct_label = Gtk.Label.new(pct_text)
        pct_label.get_style_context().add_class("card-pct")
        pct_label.get_style_context().add_class(f"pct-{_level_class(pct)}")
        pct_label.set_valign(Gtk.Align.CENTER)
        top.pack_start(pct_label, False, False, 0)
        card.pack_start(top, False, False, 0)

        bar = Gtk.ProgressBar()
        bar.get_style_context().add_class("battery-bar")
        bar.get_style_context().add_class(_level_class(pct))
        bar.set_fraction((pct or 0) / 100.0)
        card.pack_start(bar, False, False, 0)

        return card

    def _build_window_list(self, devices):
        for child in self.cards_box.get_children():
            self.cards_box.remove(child)

        if not devices:
            lbl = Gtk.Label.new("Nessun dispositivo con batteria rilevato")
            lbl.set_name("empty-label")
            lbl.set_margin_top(16)
            lbl.set_margin_bottom(16)
            self.cards_box.pack_start(lbl, True, True, 0)
        else:
            for d in sorted(
                devices, key=lambda x: (x.percentage is None, x.percentage or 101)
            ):
                self.cards_box.pack_start(self._make_card(d), False, False, 0)

        self.cards_box.show_all()

    # -- Logica -------------------------------------------------------------
    def _refresh(self, force_ui=False):
        devices = collect_devices()
        if self.debug:
            print(f"[{time.strftime('%H:%M:%S')}] Trovati {len(devices)} dispositivi:")
            for d in devices:
                print(f"  - {d.name} ({d.kind}) {d.percentage}% via {d.source}")
        self._update_indicator_label(devices)
        self._build_menu(devices)
        if force_ui or self.window.get_visible():
            self._build_window_list(devices)
        return False

    def _schedule_refresh(self):
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._on_timeout)

    def _on_timeout(self):
        self._refresh()
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._on_timeout)
        return False

    # -- Callback -----------------------------------------------------------
    def _on_device_clicked(self, item, device):
        self._build_window_list([device])
        self._present_window()

    def _on_status_icon_popup(self, icon, button, time_):
        self.menu.popup(None, None, Gtk.StatusIcon.position_menu, icon, button, time_)

    def _toggle_window(self):
        if self.window.get_visible():
            self.window.hide()
        else:
            self._present_window()

    def _present_window(self):
        self._refresh(force_ui=True)
        self.window.show_all()
        self.window.present()
        # Posiziona in alto a destra, sotto il pannello
        try:
            display = Gdk.Display.get_default()
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            geo = monitor.get_geometry()
            w, h = self.window.get_size()
            self.window.move(geo.x + geo.width - w - 16, geo.y + 48)
        except Exception:
            self.window.move(60, 40)

    def run(self):
        signal.signal(signal.SIGTERM, lambda *a: Gtk.main_quit())
        signal.signal(signal.SIGINT, lambda *a: Gtk.main_quit())
        self._refresh(force_ui=True)
        self._schedule_refresh()
        Gtk.main()


def main():
    parser = argparse.ArgumentParser(
        description="Battery Hub - monitora la batteria dei dispositivi wireless."
    )
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--no-indicator", action="store_true")
    args = parser.parse_args()

    if args.once:
        for d in collect_devices():
            pct = f"{d.percentage}%" if d.percentage is not None else "–"
            print(f"{d.name:30s} {d.kind:10s} {pct:>5s}  [{d.source}]")
        return 0

    BatteryHub(debug=args.debug, no_indicator=args.no_indicator).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
