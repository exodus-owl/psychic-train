"""Shape tests: the FRED API key is stored once as a DPAPI blob and loaded by start-api.ps1 only.

Text-level, like test_deploy_lse_key_shape.py: no PowerShell in CI, so the proof that the scripts run is the PC run.
"""

import re
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[3] / "deploy"


def _read(name: str) -> str:
    return (DEPLOY / name).read_text(encoding="utf-8")


def _function_body(text: str, name: str) -> str:
    start = text.index(f"function {name}")
    nxt = text.find("\nfunction ", start + 1)
    return text[start:] if nxt == -1 else text[start:nxt]


def test_a_wrong_key_is_refused_and_not_shown():
    text = _read("set-fred-key.ps1")
    assert "$keyShape = '^[a-z0-9]{32}$'" in text and "ConvertFrom-SecureString" in text and "-Key " not in text
    refused = text[text.index("$plain -cnotmatch $keyShape") : text.index("New-Item")]
    assert "exit 1" in refused and "Set-Content" not in refused


def test_the_key_is_never_printed_or_written_in_plain():
    for name in ("set-fred-key.ps1", "start-api.ps1", "_common.ps1"):
        for line in _read(name).splitlines():
            if re.search(r"Write-(Host|Output|MySiteLog|Verbose|Warning)|Out-File|Set-Content|Add-Content", line):
                assert "$plain" not in line and "FRED_API_KEY" not in line, f"{name}: {line.strip()}"


def test_the_api_loads_it_from_outside_the_repo_and_a_dry_run_does_not_decrypt():
    common, api = _read("_common.ps1"), _read("start-api.ps1")
    assert "$script:FredKeyPath = Join-Path $script:MySiteHome 'fred-api-key.dat'" in common
    assert "RepoRoot" not in _function_body(common, "Import-FredApiKey") + _read("set-fred-key.ps1")
    assert "ConvertTo-SecureString" not in _function_body(common, "Get-FredKeySource")
    dry = api[api.index("if ($DryRun) {\n    Write-Host") :]
    dry = dry[: dry.index("exit 0")]
    assert "Get-FredKeySource" in dry and "Import-FredApiKey" not in dry
    assert api.index("exit 0") < api.index("Import-FredApiKey") < api.index("& $config.UvPath @apiArgs")
    for name in ("start-web.ps1", "start-collector.ps1"):
        assert "FredApiKey" not in _read(name)


def test_the_files_are_ascii():
    for name in ("set-fred-key.ps1", "start-api.ps1", "_common.ps1"):
        assert _read(name).isascii(), name
