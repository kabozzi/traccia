import json
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from budget.adapters.inbox.folder import FolderInbox
from budget.adapters.notify.email_smtp import EmailNotifier
from budget.adapters.notify.imessage import IMessageError, IMessageNotifier
from budget.adapters.scheduler.launchd import LaunchdScheduler
from budget.core.ports import Message

MSG = Message("test", "Titolo", "Corpo del messaggio", link="http://127.0.0.1:8766/")


def test_imessage_passes_args_safely():
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    n = IMessageNotifier("utente.finto@example.com", runner=fake_run)
    evil = Message("t", 'x" & do shell script "rm -rf ~', "corpo")
    n.send(evil)
    cmd = calls[0]
    assert cmd[0] == "/usr/bin/osascript" and cmd[3] == "utente.finto@example.com"
    assert 'do shell script' not in cmd[2] and 'do shell script' in cmd[4]   # testo solo come argomento
    n.send(MSG)
    assert calls[1][4].endswith("http://127.0.0.1:8766/")


def test_imessage_permission_error_is_explained():
    n = IMessageNotifier("x@example.com", runner=lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, "", "execution error: Not authorized to send Apple events to Messages. (-1743)"))
    with pytest.raises(IMessageError, match="Automazione"):
        n.send(MSG)


def test_email_builds_and_sends():
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port):
            sent["host"] = (host, port)

        def login(self, u, p):
            sent["login"] = (u, p)

        def send_message(self, em):
            sent["msg"] = em

        def quit(self):
            pass
    n = EmailNotifier("smtp.example.com", 465, "io@example.com", "app-password-finta", "io@example.com",
                      smtp_factory=FakeSMTP)
    n.send(MSG)
    em = sent["msg"]
    assert em["Subject"] == "[Budget] Titolo" and "http://127.0.0.1:8766/" in em.get_content()
    with pytest.raises(ValueError):
        EmailNotifier("h", 465, "", "", "")


def test_folder_inbox_moves_files(tmp_path):
    inbox = FolderInbox(tmp_path / "inbox")
    inbox.ensure()
    (inbox.root / "a.json").write_text(json.dumps({"v": 1}))
    (inbox.root / "b.json").write_text("{")
    (inbox.root / ".nascosto.json").write_text("{}")
    (inbox.root / "note.txt").write_text("ignorato")
    items = {i.name: i for i in inbox.pending()}
    assert set(items) == {"a.json", "b.json"}
    inbox.mark_done(items["a.json"])
    inbox.mark_error(items["b.json"], "JSON non valido")
    assert list(inbox.processed.rglob("a.json"))
    assert (inbox.errors / "b.json").exists()
    assert "JSON non valido" in (inbox.errors / "b.json.errore.txt").read_text()
    assert inbox.pending() == []


def test_launchd_plists(tmp_path):
    calls = []
    sch = LaunchdScheduler(Path("/fake/python"), tmp_path / "cfg", tmp_path / "logs", interval_minutes=5,
                           agents_dir=tmp_path / "agents",
                           runner=lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    plists = {k: plistlib.loads(v.encode()) for k, v in sch.render().items()}
    runner = plists["local.budget.runner.plist"]
    assert runner["StartInterval"] == 300 and runner["RunAtLoad"]
    assert runner["ProgramArguments"][-1] == "run-due"
    assert plists["local.budget.web.plist"]["KeepAlive"] is True
    assert "BUDGET_CONFIG_DIR" in runner["EnvironmentVariables"]
    # nessun segreto nei plist
    assert not any("PASSWORD" in k or "SECRET" in k for k in runner["EnvironmentVariables"])
    if sys.platform == "darwin":
        sch.install(dry_run=True)
        assert not (tmp_path / "agents").exists() or not list((tmp_path / "agents").iterdir())
        sch.install()
        assert (tmp_path / "agents" / "local.budget.runner.plist").exists()
        assert any("bootstrap" in c for c in calls)


def test_ntfy_sends_only_minimal_text():
    from budget.adapters.notify.ntfy import NtfyNotifier
    from budget.core.notify import notify
    seen = {}

    class R:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def opener(req, timeout):
        seen["url"], seen["body"], seen["headers"] = req.full_url, req.data.decode(), dict(req.headers)
        return R()
    n = NtfyNotifier("topic_finto_molto_lungo_123456", opener=opener)
    msg = Message("budget", "Budget superato: Bar", "Hai speso 180,72 € su 100,00 €", minimal="Budget Bar superato",
                  link="https://budget.esempio.invalid/budget")
    notify(None, [n], msg)
    assert seen["url"] == "https://ntfy.sh/topic_finto_molto_lungo_123456"
    assert seen["body"] == "Budget Bar superato" and "180" not in seen["body"]
    assert seen["headers"]["Click"] == "https://budget.esempio.invalid/budget"


def test_ntfy_rejects_weak_topic_and_http():
    from budget.adapters.notify.ntfy import NtfyNotifier
    with pytest.raises(ValueError):
        NtfyNotifier("budget")
    with pytest.raises(ValueError):
        NtfyNotifier("topic_finto_molto_lungo_123456", server="http://ntfy.sh")


def test_systemd_units(tmp_path):
    from budget.adapters.scheduler.systemd import SystemdScheduler
    sch = SystemdScheduler(Path("/home/utente/budget/.venv/bin/python"), Path("/home/utente/budget"), 5)
    files = {p.name: p.read_text() for p in sch.write(tmp_path)}
    assert set(files) == {"budget-web.service", "budget-runner.service", "budget-runner.timer"}
    assert "ExecStart=/home/utente/budget/.venv/bin/python -m budget.cli run-due" in files["budget-runner.service"]
    assert "Persistent=true" in files["budget-runner.timer"] and "OnUnitActiveSec=5min" in files["budget-runner.timer"]
    assert "MemoryMax=300M" in files["budget-web.service"]
    assert not any(k in "".join(files.values()) for k in ("PASSWORD", "SECRET", "TOKEN"))
