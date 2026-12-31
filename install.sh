#!/usr/bin/env bash
# ==============================================================================
# Battery Hub — installazione e configurazione automatica (Fedora / XFCE)
# ==============================================================================
# Questo script installa:
#   1. Il programma battery-hub.py in ~/.local/bin/
#   2. Un file .desktop in ~/.config/autostart/ per l'avvio automatico all'accesso
#   3. Un collegamento simbolico in /usr/local/bin/ (opzionale, per chiamate da terminale)
#   4. Un servizio systemd --user opzionale
#
# Eseguire come utente normale o root (consigliato con sudo).
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$HOME/.config/autostart"
LINK_DEST="/usr/local/bin/battery-hub"

APP_SCRIPT="$SCRIPT_DIR/battery-hub.py"
APP_ID="battery-hub"

echo "=== Battery Hub — installazione automatica ==="

# --- 1. Verifica dipendenze ---
echo "\n[1/5] Verifico dipendenze..."
for pkg in python3 python3-gobject python3-dbus gir1.2-ayatanaappindicator3-0.1 bluez upower; do
    if ! rpm -q "$pkg" --quiet 2>/dev/null; then
        echo "  -> Installazione richiesta: $pkg"
        sudo dnf install -y "$pkg" 2>/dev/null || {
            echo "  ATTENZIONE: impossibile installare $pkg con dnf. Installalo manualmente."
        }
    else
        echo "  -> $pkg: già installato"
    fi
done

# --- 2. Crea directory necessarie ---
echo "\n[2/5] Creo directory di installazione..."
mkdir -p "$BIN_DIR"
mkdir -p "$DESKTOP_DIR"

# --- 3. Copia / sposta il programma ---
echo "\n[3/5] Installa battery-hub.py..."
if [ -f "$APP_SCRIPT" ]; then
    cp "$APP_SCRIPT" "$BIN_DIR/battery-hub.py"
    chmod +x "$BIN_DIR/battery-hub.py"
    echo "  -> Installato in $BIN_DIR/battery-hub.py"
else
    echo "  ERRORE: file sorgente $APP_SCRIPT non trovato!"
    exit 1
fi

# --- 4. Crea collegamento simbolico (facoltativo) ---
echo "\n[4/5] Crea collegamento simbolico..."
if [ ! -L "$LINK_DEST" ]; then
    ln -s "$BIN_DIR/battery-hub.py" "$LINK_DEST"
    echo "  -> Collegamento $LINK_DEST -> $BIN_DIR/battery-hub.py"
else
    echo "  -> Collegamento già esistente"
fi

# --- 5. Crea file .desktop per avvio automatico ---
echo "\n[5/5] Crea collegamento all'avvio automatico..."
DESKTOP_FILE="$DESKTOP_DIR/battery-hub.desktop"
cat > "$DESKTOP_FILE" <<DESKTOP_EOF
[Desktop Entry]
Type=Application
Name=Battery Hub
Comment=Mostra la percentuale di batteria dei dispositivi wireless connessi
Exec=$BIN_DIR/battery-hub.py
Terminal=false
X-GNOME-Autostart-enabled=true
X-KDE-autostart-after=plasma-desktop
OnlyShowIn=XFCE;GNOME;KDE;
StartupNotify=false
DESKTOP_EOF
chmod +x "$DESKTOP_FILE"
echo "  -> Installato $DESKTOP_FILE"

echo "\n=== Installazione completata! ==="
echo ""
echo "Per avviare subito (senza riavviare):"
echo "  $BIN_DIR/battery-hub.py"
echo ""
echo "L'indicatore apparirà nella barra di sistema (system tray) del pannello XFCE."
echo ""
echo "Per posizionarlo esattamente affianco all'orario:"
echo "  1. Clicca col tasto destro sul pannello XFCE e scegli 'Impostazioni pannello'."
echo "  2. Attiva/disattiva il plugin 'Area di notifica' (Status Notifier)."
echo "  3. Trascina l'elemento 'Orologio' e l'elemento 'Area di notifica' uno accanto all'altro"
echo "     finché non hai l'aspetto desiderato. L'indicatore 'Battery Hub' sarà inserito"
echo "     automaticamente nell'area di notifica con le stesse dimensioni degli altri elementi."
echo ""
echo "Per modificare le opzioni di avvio:"
echo "  edita il file: $DESKTOP_FILE"