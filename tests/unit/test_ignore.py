from pathlib import Path
from shutil import copyfile
from subprocess import run


def test_project_ignore_rules(tmp_path):
    root = Path(__file__).resolve().parents[2]
    # Exercise the shipped rules even when extracted without Git metadata.
    run(["git", "init", "-q"], cwd=tmp_path, check=True)
    copyfile(root / ".gitignore", tmp_path / ".gitignore")
    ignored = [
        ".env",
        ".env.production",
        ".venv/Scripts/python.exe",
        "private.key",
        "secrets/key",
        "logs/app.log",
        "pgdata/file",
        "indexes/k.faiss",
        ".pytest_cache/file",
        ".streamlit/secrets.toml",
        "docs/PRIVATE_LIVE_CHECK.json",
        ".cache/minilm/model.safetensors",
        "build/verify/.env",
    ]
    result = run(
        [
            "git",
            "check-ignore",
            "--no-index",
            *ignored,
            ".env.example",
            "README.md",
            "scripts/credentials.py",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == ignored
