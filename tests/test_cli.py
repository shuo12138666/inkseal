import json
import os
import subprocess
import sys
from pathlib import Path


def test_module_cli_from_other_directory(config, tmp_path):
    def run(*argv):
        env = dict(
            os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"), PYTHONUTF8="1"
        )
        return subprocess.run(
            [sys.executable, "-m", "inkseal", *map(str, argv)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout

    assert "0.1.0" in run("--version")
    assert "PASS" in run("build", config)
    assert "合计" in run("stats", config)
    assert json.loads(run("stats", config, "--json"))["total"]["effective"] == 244
    assert "SHA-256" in run("attest", config, "--pages", 1, "--chars-per-page", 12)
    epub = config.parent / "dist/tide-post.epub"
    assert "PASS · 0 issue(s)" in run("audit", epub, "--punctuation")
    assert "PASS · 0 issue(s)" in run("verify", config.parent / "dist")
    assert "PASS · 0 issue(s)" in run("release", config, "--punctuation", "--pages", 1, "--chars-per-page", 12)
    assert not (tmp_path / "dist").exists()
