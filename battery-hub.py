#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Battery Hub - Fedora / XFCE
---------------------------

Programma che gira in background e mostra nella barra delle applicazioni (panel
di XFCE, tramite AppIndicator / StatusNotifierItem) la percentuale di batteria
dei dispositivi wireless connessi (Bluetooth e ricevitori USB wireless).

Posizionamento:
  L'indicatore viene inserito automaticamente nell'area di notifica del pannello
  (system tray). Per averlo esattamente affianco all'orario:
  1. Apri "Preferenze pannello" -> "Elementi".
  2. Assicurati che il plugin "Area di notifica" (Status Notifier) sia presente.
  3. Sposta l'elemento "Orologio" e l'elemento "Area di notifica" uno accanto
     all'altro nell'ordine desiderato. L'indicatore apparirà all'interno
     dell'area di notifica con le stesse dimensioni degli altri elementi.

Dipendenze (Fedora):
  sudo dnf install python3-gobject python3-dbus gir1.2-ayatanaappindicator3-0.1 \
                   bluez upower

Esecuzione:
  python3 battery-hub.py            # primo avvio (test)
  ./install.sh                      # installa e abilita l'avvio automatico

Autore: Battery Hub per XFCE
"""

import argparse
import os
import re
import signal
import subprocess
import sys
import time

import gi

# ---------------------------------------------------------------------------
# GTK / AppIndicator
# ---------------------------------------------------------------------------
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib  # noqa: E402

# Cerca di caricare AppIndicator (Ayatana prima, poi classic), altrimenti
# nessuna barra (modalità solo console / debug).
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

# ---------------------------------------------------------------------------
# D-Bus (opzionale, usato per Bluetooth Battery1 se disponibile)
# ---------------------------------------------------------------------------
try:
    import dbus  # type: ignore

    DBUS_AVAILABLE = True
except Exception:  # pragma: no cover
    DBUS_AVAILABLE = False

APP_ID = "battery-hub"
INDICATOR_ICON = "battery-full-charged-symbolic"
REFRESH_SECONDS = 30

# Icone per tipo di dispositivo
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
# Utilità
# ---------------------------------------------------------------------------


def _run(cmd, timeout=8):
    """Esegue un comando e restituisce (returncode, stdout, stderr)."""
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except FileNotFoundError:
        return 127, "", "comando non trovato: " + cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as exc:  # pragma: no cover
        return 1, "", str(exc)


def _icon_for(kind):
    return ICON_BY_TYPE.get(kind, ICON_BY_TYPE["default"])


def _battery_icon(percentage):
    """Ritorna il nome di un'icona simbolica in base alla percentuale."""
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

    def __repr__(self):  # pragma: no cover
        return f"Device({self.name!r}, {self.percentage}%, {self.source})"


def _parse_bluetooth_battery_line(info_text):
    """Estrae la percentuale da `bluetoothctl info <mac>`."""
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
    """Usa org.bluez tramite D-Bus (moderno, affidabile)."""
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
        if not dev:
            continue
        if not bool(dev.get("Connected", False)):
            continue
        name = str(
            dev.get("Name") or dev.get("Alias") or dev.get("Address") or "Dispositivo Bluetooth"
        )
        mac = str(dev.get("Address", ""))
        kind = "bluetooth"

        # Cerca interfaccia Battery1 (può essere sul device o su un child)
        pct = None
        batt_iface = interfaces.get("org.bluez.Battery1")
        if batt_iface and "Percentage" in batt_iface:
            try:
                pct = int(batt_iface["Percentage"])
            except (ValueError, TypeError):
                pct = None
        # Fallback: controlla tutti gli interfacci del path per Battery1
        if pct is None:
            for iface_name, iface_props in interfaces.items():
                if "Battery1" in iface_name and "Percentage" in iface_props:
                    try:
                        pct = int(iface_props["Percentage"])
                    except (ValueError, TypeError):
                        pass
                    break

        devices.append(
            Device(
                uid=f"bluez:{mac or path}",
                name=name,
                kind=kind,
                percentage=pct,
                source="bluez",
                mac=mac,
            )
        )
    return devices


def discover_bluetoothctl():
    """Fallback usando `bluetoothctl` CLI."""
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
        mac = parts[1]
        name = parts[2]
        _, info, _ = _run(["bluetoothctl", "info", mac], timeout=10)
        pct = _parse_bluetooth_battery_line(info)
        devices.append(
            Device(
                uid=f"btcli:{mac}",
                name=name,
                kind="bluetooth",
                percentage=pct,
                source="bluetoothctl",
                mac=mac,
            )
        )
    return devices


def _upower_is_system_battery(fields, model):
    """Restituisce True se questo dispositivo è la batteria interna del portatile."""
    devtype = fields.get("type", "").lower()
    # Se UPower lo classifica come 'battery' e non c'è un pattern specifico di
    # periferica esterna (Logitech Unifying, iBasso, ecc.) -> è il sistema.
    if devtype != "battery":
        return False
    model_low = model.lower()
    if any(p in model_low for p in ("unifying", "hidpp", "ibasso", "logitech")):
        return False
    return True


def discover_upower():
    """Usa `upower` per periferiche wireless (ricevitori USB, ecc.)."""
    devices = []
    rc, out, _ = _run(["upower", "-e"], timeout=10)
    if rc != 0:
        return devices

    paths = [l.strip() for l in out.splitlines() if l.strip().startswith("/org/freedesktop/UPower/devices/")]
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

        # Solo dispositivi wireless noti: mouse, keyboard, headset, gamepad...
        if "mouse" in devtype:
            kind = "mouse"
        elif "keyboard" in devtype:
            kind = "keyboard"
        elif "headset" in devtype or "headphone" in devtype:
            kind = "headset"
        elif "gamepad" in devtype or "joystick" in devtype:
            kind = "gamepad"

        if kind is None:
            # Alcuni ricevitori wireless (es. Logitech Unifying) possono apparire
            # con type "battery" ma con modello che rivela il tipo.
            model_low = model.lower()
            if devtype == "battery" and any(
                p in model_low for p in ("unifying", "hidpp", "ibasso", "logitech")
            ):
                kind = "usb"
            else:
                continue  # non è una periferica wireless

        devices.append(
            Device(
                uid=f"upower:{path}",
                name=model,
                kind=kind,
                percentage=pct,
                source="upower",
            )
        )
    return devices


def collect_devices():
    """Raccoglie e de-duplica i dispositivi wireless trovati."""
    found = []

    # 1. D-Bus bluez (più affidabile)
    found.extend(discover_bluez_dbus())

    # 2. bluetoothctl come fallback (se D-Bus non ha trovato nulla)
    if not found:
        found.extend(discover_bluetoothctl())

    # 3. UPower per USB wireless e periferiche non-Bluetooth
    found.extend(discover_upower())

    # De-duplica per nome (case-insensitive), tenendo la migliore percentuale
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
            # Unifica la MAC se mancante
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
        self._build_ui()
        self._refresh_scheduled = False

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
            # Fallback: Gtk.StatusIcon (legacy tray)
            self.status_icon = Gtk.StatusIcon.new_from_icon_name(INDICATOR_ICON)
            self.status_icon.set_title("Battery Hub")
            self.status_icon.connect("popup-menu", self._on_status_icon_popup)
            self.status_icon.connect("activate", self._toggle_window)

        # Finestra popup con dettagli (cliccabile dall'indicatore)
        self.window = Gtk.Window.new(Gtk.WindowType.TOPLEVEL)
        self.window.set_title("Battery Hub - Dispositivi wireless")
        self.window.set_resizable(False)
        self.window.set_decorated(True)
        self.window.set_keep_above(True)
        self.window.connect("destroy", lambda w: w.hide())

        self.window_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.window_vbox.set_margin_top(12)
        self.window_vbox.set_margin_bottom(12)
        self.window_vbox.set_margin_start(12)
        self.window_vbox.set_margin_end(12)
        self.window.add(self.window_vbox)

        # Pulsante chiudi / aggiorna
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        btn_refresh = Gtk.Button.new_with_label("Aggiorna")
        btn_refresh.connect("clicked", lambda b: self._refresh(force_ui=True))
        btn_close = Gtk.Button.new_with_label("Chiudi")
        btn_close.connect("clicked", lambda b: self.window.hide())
        btn_box.pack_start(btn_refresh, False, False, 0)
        btn_box.pack_end(btn_close, False, False, 0)
        self.window_vbox.pack_start(btn_box, False, False, 0)

        self.list_box = Gtk.ListBox()
        self.list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.window_vbox.pack_start(self.list_box, True, True, 0)

        self.window.show_all()
        self.window.hide()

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
                icon = _battery_icon(lowest.percentage if lowest else None)
                self.indicator.set_icon(icon)
            else:
                self.indicator.set_label("–", "Battery Hub")
                self.indicator.set_icon(INDICATOR_ICON)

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
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.set_margin_top(2)
                row.set_margin_bottom(2)

                icon = Gtk.Image.new_from_icon_name(
                    _icon_for(d.kind), Gtk.IconSize.SMALL_TOOLBAR
                )
                row.pack_start(icon, False, False, 0)

                label = Gtk.Label.new(d.name)
                label.set_xalign(0)
                label.set_hexpand(True)
                row.pack_start(label, True, True, 0)

                pct_text = f"{d.percentage}%" if d.percentage is not None else "–%"
                pct_label = Gtk.Label.new(pct_text)
                pct_label.set_xalign(1)
                pct_label.set_width_chars(5)
                row.pack_start(pct_label, False, False, 0)

                mi = Gtk.MenuItem()
                mi.add(row)
                mi.connect("activate", self._on_device_clicked, d)
                self.menu.append(mi)

        sep = Gtk.SeparatorMenuItem()
        self.menu.append(sep)

        item_refresh = Gtk.MenuItem.new_with_label("Aggiorna ora")
        item_refresh.connect("activate", lambda i: self._refresh(force_ui=True))
        self.menu.append(item_refresh)

        item_show = Gtk.MenuItem.new_with_label("Mostra dettagli")
        item_show.connect("activate", lambda i: self._toggle_window())
        self.menu.append(item_show)

        item_quit = Gtk.MenuItem.new_with_label("Esci")
        item_quit.connect("activate", lambda i: Gtk.main_quit())
        self.menu.append(item_quit)

        self.menu.show_all()

    def _build_window_list(self, devices):
        for child in self.list_box.get_children():
            self.list_box.remove(child)

        if not devices:
            lbl = Gtk.Label.new("Nessun dispositivo wireless rilevato.")
            lbl.set_xalign(0.5)
            self.list_box.add(lbl)
        else:
            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            h_name = Gtk.Label.new("Dispositivo")
            h_name.set_xalign(0)
            h_name.set_hexpand(True)
            h_pct = Gtk.Label.new("Batteria")
            h_pct.set_xalign(1)
            header.pack_start(h_name, True, True, 0)
            header.pack_start(h_pct, False, False, 0)
            self.list_box.add(header)

            sep = Gtk.Separator()
            self.list_box.add(sep)

            for d in devices:
                row = Gtk.ListBoxRow()
                box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
                box.set_margin_top(8)
                box.set_margin_bottom(8)
                box.set_margin_start(8)
                box.set_margin_end(8)

                icon = Gtk.Image.new_from_icon_name(_icon_for(d.kind), Gtk.IconSize.DIALOG)
                box.pack_start(icon, False, False, 0)

                label = Gtk.Label.new(d.name)
                label.set_xalign(0)
                label.set_hexpand(True)
                box.pack_start(label, True, True, 0)

                pct = d.percentage if d.percentage is not None else 0
                bar = Gtk.ProgressBar()
                bar.set_fraction(pct / 100.0)
                box.pack_start(bar, False, False, 0)

                row.add(box)
                self.list_box.add(row)

        self.list_box.show_all()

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
        return False  # non rieseguire il timeout qui

    def _schedule_refresh(self):
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._on_timeout)

    def _on_timeout(self):
        self._refresh()
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._on_timeout)
        return False

    # -- Callback -----------------------------------------------------------
    def _on_device_clicked(self, item, device):
        # Click su un dispositivo: mostra la finestra dettagli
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
        # Posiziona la finestra vicino al pannello (in alto, a destra) se
        # possibile, altrimenti al centro dello schermo.
        self.window.set_transient_for(None)
        self.window.present()
        self.window.move(60, 40)

    def run(self):
        # Gestione pulita di SIGTERM / SIGINT
        signal.signal(signal.SIGTERM, lambda *a: Gtk.main_quit())
        signal.signal(signal.SIGINT, lambda *a: Gtk.main_quit())

        self._refresh(force_ui=True)
        self._schedule_refresh()
        Gtk.main()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Battery Hub - monitora la batteria dei dispositivi wireless."
    )
    parser.add_argument(
        "--debug", action="store_true", help="Stampa debug dei dispositivi rilevati"
    )
    parser.add_argument(
        "--once", action="store_true", help="Esegue una sola rilevazione ed esce"
    )
    parser.add_argument(
        "--no-indicator",
        action="store_true",
        help="Non usa AppIndicator (solo console / debug)",
    )
    args = parser.parse_args()

    if args.once:
        devices = collect_devices()
        for d in devices:
            pct = (
                f"{d.percentage}%"
                if d.percentage is not None
                else "–"
            )
            print(f"{d.name:30s} {d.kind:10s} {pct:>5s}  [{d.source}]")
        return 0

    app = BatteryHub(debug=args.debug, no_indicator=args.no_indicator)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
