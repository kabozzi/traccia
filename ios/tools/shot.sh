#!/bin/bash
# Avvia l'app nel simulatore contro il server di prova (ios/tools/fake_server.py) e salva una schermata.
# uso: shot.sh <file.png> <chiaro|scuro> <sezione|none> [TRACCIA_DEBUG_X=valore ...]
#   sezioni della Panoramica: chart, categories, donut, bottom. Variabili: TRACCIA_DEBUG_TAB=0..4, _TX=<id>,
#   _SHEET=settings|forecast, _PAGE=bank, _SELECT=1, _EXPAND=1. WAIT=<secondi> prima della schermata (13).
OUT=$1; MODE=$2; SCROLL=$3; shift 3; [ "$SCROLL" = none ] && SCROLL=""
DEV="${DEV:-iPhone 17e}"
J=$(curl -s -m 5 http://127.0.0.1:8799/__code) || { echo "server di prova non attivo"; exit 1; }
CODE=$(echo "$J" | python3 -c "import sys,json;print(json.load(sys.stdin)['code'])")
PW=$(echo "$J" | python3 -c "import sys,json;print(json.load(sys.stdin)['password'])")
xcrun simctl ui "$DEV" appearance $([ "$MODE" = scuro ] && echo dark || echo light) >/dev/null 2>&1
xcrun simctl terminate "$DEV" it.kabozzi.traccia >/dev/null 2>&1
export SIMCTL_CHILD_TRACCIA_DEBUG_SERVER=http://127.0.0.1:8799 SIMCTL_CHILD_TRACCIA_DEBUG_PASSWORD="$PW" \
       SIMCTL_CHILD_TRACCIA_DEBUG_TOTP="$CODE" SIMCTL_CHILD_TRACCIA_DEBUG_SCROLL="$SCROLL"
for kv in "$@"; do export "SIMCTL_CHILD_$kv"; done
xcrun simctl launch "$DEV" it.kabozzi.traccia >/dev/null 2>&1
perl -e "select(undef,undef,undef,${WAIT:-13})"
xcrun simctl io "$DEV" screenshot "$OUT" >/dev/null 2>&1 && sips -Z 1100 "$OUT" >/dev/null 2>&1
echo "$(basename "$OUT") ok"
