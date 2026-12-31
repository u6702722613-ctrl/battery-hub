# Battery Hub — Fedora / XFCE

Programma che gira in background e mostra nella barra delle applicazioni (panel
di XFCE) la percentuale di batteria dei dispositivi wireless connessi al PC
(Bluetooth **e** ricevitori USB wireless).

L'indicatore si posiziona nell'**area di notifica del pannello** (system tray).
Tramite le preferenze del pannello XFCE puoi posizionare l'area di notifica
esattamente affianco all'orologio, così l'indicatore avrà le stesse dimensioni
degli altri elementi del pannello.

![Battery Hub](https://img.shields.io/badge/platform-Fedora%20%2F%20XFCE-blue)

---

## Installazione

```bash
# Dall'interno della cartella battery-hub
chmod +x install.sh
./install.sh
```

Lo script:

1. Verifica/installa le dipendenze (via `dnf`)
2. Copia `battery-hub.py` in `~/.local/bin/`
3. Crea un collegamento simbolico in `/usr/local/bin/battery-hub`
4. Crea un file `.desktop` in `~/.config/autostart/` per l'avvio automatico
   all'accesso

### Dipendenze (Fedora)

```bash
sudo dnf install python3-gobject python3-dbus \
                 gir1.2-ayatanaappindicator3-0.1 \
                 bluez upower
```

---

## Utilizzo

### Avvio manuale (test)

```bash
~/.local/bin/battery-hub.py
```

### Rilevazione singola (debug)

```bash
battery-hub --once
```

### Modalità debug (stampa in console)

```bash
battery-hub --debug
```

---

## Posizionamento accanto all'orologio

Per avere l'indicatore **esattamente affianco all'orologio**, con le stesse
dimensioni degli altri elementi del pannello:

1. Clicca col tasto destro sul pannello XFCE → **Impostazioni pannello**
2. Assicurati che il plugin **Area di notifica** sia attivo
3. Nella scheda **Elementi**, trascina:
   - **Orologio**
   - **Area di notifica**
   uno accanto all'altro, nell'ordine che preferisci
4. L'indicatore *Battery Hub* apparirà automaticamente dentro l'area di
   notifica, adattandosi alle dimensioni degli elementi del pannello
   (stessa altezza, spaziatura, margini).

> Nota tecnica: su XFCE il posizionamento degli elementi del pannello è
> gestito da `xfce4-panel`, non dalle applicazioni esterne. Per questo motivo
> l'inserimento nell'area di notifica è il modo nativo per garantire che
> l'indicatore si trovi accanto all'orologio con le stesse dimensioni.

---

## Dispositivi supportati

| Tipo | Sorgente | Rilevamento |
|------|----------|-------------|
| Mouse / tastiere Bluetooth | `org.bluez` (D-Bus) | interfaccia `org.bluez.Battery1` |
| Cuffie / auricolari Bluetooth | `org.bluez` (D-Bus) | interfaccia `org.bluez.Battery1` |
| Ricevitori USB wireless (Logitech Unifying, ecc.) | `upower` | interfaccia `org.freedesktop.UPower.Device` |
| Gamepad / joystick wireless | `upower` | interfaccia `org.freedesktop.UPower.Device` |
| Altri dispositivi HID wireless | `upower` | interfaccia `org.freedesktop.UPower.Device` |

---

## Funzionamento interno

- Ogni 30 secondi il programma interroga:
  - `org.bluez` via D-Bus per i dispositivi Bluetooth connessi
  - `bluetoothctl` come fallback
  - `upower` per le periferiche USB wireless
- I risultati vengono de-duplicati e mostrati nel menu dell'indicatore
  AppIndicator e in una finestra di dettaglio (con barra di avanzamento).
- L'etichetta dell'indicatore mostra la percentuale più bassa tra i dispositivi
  connessi (per sapere subito se qualcosa sta per scaricarsi).

---

## Risoluzione problemi

**L'indicatore non appare nel pannello**
- Verifica che il plugin *Area di notifica* sia presente nel pannello XFCE
- Verifica di avere installato `gir1.2-ayatanaappindicator3-0.1`
- Avvia da terminale con `--debug` per vedere eventuali errori

**La percentuale di un dispositivo Bluetooth non appare**
- Non tutti i dispositivi Bluetooth espongono la batteria; dipende dal
  firmware del dispositivo (es. vecchie cuffie non la riportano)
- Verifica con `bluetoothctl info <MAC>` che compaia la riga
  `Battery Percentage: 0xXX (YY)`

**Dispositivi USB wireless non rilevati**
- Verifica che `upower` lo veda: `upower -e` poi `upower -i <path>`
- Alcuni ricevitori Logitech richiedono `solaar` o `hid-tools` per la batteria

---

## Licenza

MIT — vedi il file LICENSE (se presente) o considera il codice libero d'uso.