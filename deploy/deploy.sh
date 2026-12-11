#!/usr/bin/env bash
# Pubblica HEAD sulla VM in modo sicuro (nota: «a && b &» manda in sottofondo anche a; tar deve restare in primo piano).
# La versione nuova si prepara e si prova in ~/budget-next: il sito acceso non vede file nuovi finché i test non passano.
#  - test in locale prima di tutto;
#  - sulla VM i test girano staccati dalla connessione (nohup), a priorità bassa (nice) e uno alla volta (flock):
#    se la sessione dal Mac cade, non restano processi doppi che rallentano il sito;
#  - il sito si riavvia solo se i test sulla VM passano. Uso: deploy/deploy.sh [--init]
set -euo pipefail
cd "$(dirname "$0")/.."
G=~/google-cloud-sdk/bin/gcloud
PID=$(cat secrets/gcp_project_id)
INIT=""; [ "${1:-}" = "--init" ] && INIT=".venv/bin/budget init &&"
ssh_vm() { perl -e 'alarm 120; exec @ARGV' "$G" compute ssh budget-vm --zone us-central1-a --project "$PID" \
  --tunnel-through-iap --quiet --command "$1" 2>&1 | grep -v -i 'numpy\|tcp_upload\|^WARNING\|^$\|private SSH key' || true; }

# GitHub: qualcun altro (o un altro agente) può aver lavorato lì. Se GitHub ha commit che qui mancano non si pubblica:
# prima vanno integrati (git pull --rebase), altrimenti il server perderebbe quelle modifiche.
if git remote get-url origin > /dev/null 2>&1; then
  git fetch --quiet origin || { echo "GitHub non raggiungibile: non pubblico senza aver controllato"; exit 1; }
  BEHIND=$(git rev-list --count HEAD..origin/main); AHEAD=$(git rev-list --count origin/main..HEAD)
  [ "$BEHIND" = "0" ] || { echo "Su GitHub ci sono $BEHIND commit che qui mancano (qui $AHEAD in più): integrali prima di pubblicare"; exit 1; }
  echo "GitHub: nessuna modifica da integrare (qui $AHEAD commit da inviare)"
fi
[ -z "$(git status --porcelain)" ] || echo "ATTENZIONE: ci sono modifiche non salvate in un commit: NON verranno pubblicate"

.venv/bin/python -m pytest -q > /tmp/pytest-local.log 2>&1 || { tail -5 /tmp/pytest-local.log; echo "TEST LOCALI FALLITI"; exit 1; }
echo "locale: $(tail -1 /tmp/pytest-local.log)"
REV=$(git rev-parse --short HEAD)

busy=$(ssh_vm 'pgrep -fc "[.]venv/bin/pytest" || true')
[ "${busy//[^0-9]/}" = "0" ] || { echo "sulla VM c'è già un giro di test in corso: non ne avvio un altro"; exit 1; }

git archive --format=tar HEAD | "$G" compute ssh budget-vm --zone us-central1-a \
  --project "$PID" --tunnel-through-iap --quiet --command "rm -rf ~/budget-next && mkdir -p ~/budget-next && tar -x -C ~/budget-next || exit 1; echo $REV > ~/budget-next/VERSION; echo $REV > /tmp/deploy.rev; rm -f /tmp/deploy.state; \
  nohup flock -n /tmp/deploy.lock sh -c 'cd \$HOME/budget-next && PYTHONPATH=\$HOME/budget-next/src nice -n 19 \$HOME/budget/.venv/bin/pytest -q -p no:cacheprovider > /tmp/pt.log 2>&1 && cp -a \$HOME/budget-next/. \$HOME/budget/ && cd \$HOME/budget && $INIT systemctl --user restart budget-web.service && echo OK > /tmp/deploy.state || echo FAIL > /tmp/deploy.state' > /dev/null 2>&1 &
  echo caricato" 2>&1 | tee /tmp/deploy-upload.log | grep -v -i 'numpy\|tcp_upload\|^WARNING\|^$\|private SSH key'  || true

grep -q "tar:" /tmp/deploy-upload.log && { echo "CARICAMENTO FALLITO: sito non toccato"; exit 1; }
for i in $(seq 1 40); do   # fino a ~10 minuti
  sleep 15
  st=$(ssh_vm 'cat /tmp/deploy.state 2>/dev/null; true')
  case "$st" in
    *OK*)   sleep 4; ssh_vm 'echo "VM: $(tail -1 /tmp/pt.log)"; echo "web: $(systemctl --user is-active budget-web.service)"; curl -s -o /dev/null -w "risposta %{http_code} in %{time_total}s\n" http://127.0.0.1:8766/healthz'
            if git remote get-url origin > /dev/null 2>&1; then   # server aggiornato: allinea anche GitHub
              git push --quiet origin main && echo "GitHub: aggiornato ($(git rev-parse --short HEAD))" || echo "ATTENZIONE: invio a GitHub NON riuscito"
            fi
            exit 0 ;;
    *FAIL*) ssh_vm 'tail -5 /tmp/pt.log'; echo "TEST FALLITI SULLA VM: sito NON riavviato"; exit 1 ;;
  esac
done
echo "test sulla VM ancora in corso dopo 10 minuti: ricontrolla con  cat /tmp/deploy.state  (nessun processo doppio)"; exit 1
