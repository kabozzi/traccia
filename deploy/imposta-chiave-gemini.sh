#!/bin/bash
# Scrive BUDGET_GEMINI_API_KEY nel .env di produzione SENZA mostrarla: la incolli tu, con input nascosto.
# Si esegue SULLA VM, in un terminale tuo (non da Claude):   bash ~/imposta-chiave-gemini.sh
# La chiave non viene stampata, non passa da argomenti di comando (non compare in `ps`), non finisce in Git
# né nella cronologia della shell. Il .env resta con permessi 600.
set -euo pipefail
umask 077
ENV_FILE="${BUDGET_ENV_FILE:-$HOME/budget/.env}"
[ -f "$ENV_FILE" ] || { echo "Non trovo $ENV_FILE"; exit 1; }

printf 'Incolla la chiave Gemini e premi Invio (non verrà mostrata): '
IFS= read -rs KEY
printf '\n'
KEY="${KEY//$'\e[200~'/}"; KEY="${KEY//$'\e[201~'/}"   # via i segni invisibili che alcuni terminali aggiungono all'incolla
KEY="${KEY//[$'\r\n\t ']/}"                      # via spazi e a capo incollati per sbaglio
if [ -z "$KEY" ]; then echo "Nessuna chiave inserita: non ho cambiato nulla."; exit 1; fi
# ammessi: lettere, cifre e . _ - ~ + / = (i formati delle chiavi Google); niente virgolette, spazi, $ o altro
case "$KEY" in *[!A-Za-z0-9._~+/=-]*)
  REST="${KEY//[A-Za-z0-9._~+\/=-]/}"             # solo i caratteri non ammessi, mai la chiave
  echo "La chiave contiene ${#REST} caratteri non ammessi (non lettere, cifre o . _ - ~ + / =): non ho cambiato nulla."
  echo "Di solito succede se negli appunti c'è altro testo oltre alla chiave: ricopiala con il pulsante Copy."
  exit 1;; esac
if [ "${#KEY}" -lt 20 ]; then echo "La chiave sembra troppo corta: non ho cambiato nulla."; exit 1; fi

TMP="$(mktemp "$ENV_FILE.XXXXXX")"               # stesso disco del .env, già con permessi 600 (umask 077)
trap 'rm -f "$TMP"' EXIT
grep -v '^BUDGET_GEMINI_API_KEY=' "$ENV_FILE" > "$TMP" || true
[ -z "$(tail -c1 "$TMP")" ] || printf '\n' >> "$TMP"
printf 'BUDGET_GEMINI_API_KEY=%s\n' "$KEY" >> "$TMP"      # printf è un comando interno di bash: niente processi esterni
chmod 600 "$TMP"
mv "$TMP" "$ENV_FILE"
trap - EXIT
unset KEY
echo "Chiave salvata in $ENV_FILE (permessi $(stat -c %a "$ENV_FILE" 2>/dev/null || stat -f %Lp "$ENV_FILE"))."
echo "Righe BUDGET_GEMINI_API_KEY nel file: $(grep -c '^BUDGET_GEMINI_API_KEY=' "$ENV_FILE")"
