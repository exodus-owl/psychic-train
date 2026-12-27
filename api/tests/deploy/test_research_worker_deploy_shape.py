"""Shape tests: the research worker starts at low priority, with the site's own data roots and without any key."""

from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[3] / "deploy"


def _read(name: str) -> str:
    return (DEPLOY / name).read_text(encoding="utf-8")


def test_the_launcher_uses_the_same_roots_low_priority_and_no_key():
    text = _read("start-research-worker.ps1")
    run = text.index("& $config.UvPath @workerArgs")
    assert "'-m', 'api.scripts.research_worker', 'run'" in text and "'--frozen'" in text
    assert text.index("PriorityClass = 'BelowNormal'") < run
    for name in ("$env:SCREENER_DATA_ROOT =", "$env:SCREENER_CACHE_ROOT ="):
        assert text.index(name) < run
    dry = text[text.index("if ($DryRun) {"):]
    assert "exit 0" in dry[:dry.index("PriorityClass")]
    for word in ("Import-TelegramConfig", "Import-LlmKeys", "Import-LseApiKey", "Import-FredApiKey", "Import-StreamKeys", ".dat"):
        assert word not in text, word


def test_the_task_starts_at_logon_without_elevation():
    text = _read("register-research-worker-task.ps1")
    for token in ("'mysite-research-worker'", "-AtLogOn", "-LogonType Interactive", "-RunLevel Limited", "-RestartCount 3",
                  "-ExecutionTimeLimit ([TimeSpan]::Zero)", "-MultipleInstances IgnoreNew", "run-hidden.vbs",
                  "start-research-worker.ps1", "[switch]$Unregister", "[switch]$DryRun", "-Force"):
        assert token in text, token
    assert "Highest" not in text and "SYSTEM" not in text
    assert text.index("if ($DryRun)") < text.index("Register-ScheduledTask")


def test_the_linux_unit_is_nice_and_has_a_memory_limit():
    raw = (DEPLOY / "systemd" / "mysite-research-worker.service").read_bytes()
    text = raw.decode("ascii")
    assert b"\r\n" not in raw
    for line in ("Nice=10", "MemoryMax=3G", "Environment=SCREENER_DATA_ROOT=/var/lib/my_site",
                 "EnvironmentFile=-/etc/my_site/research-worker.env"):
        assert f"\n{line}\n" in text, line
    assert "api.scripts.research_worker run" in text and "api.env" not in text


def test_the_files_are_ascii():
    for name in ("start-research-worker.ps1", "register-research-worker-task.ps1"):
        assert _read(name).isascii(), name
