"""Exercise the public installer and installed commands in a fresh user directory."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def smoke_install():
    with tempfile.TemporaryDirectory(prefix="moodle killer release ") as temp:
        root = Path(temp)
        user = root / "new user"
        user.mkdir()
        data = user / ".moodle-killer"
        checkout = root / "Moodle-killer"
        shutil.copytree(ROOT / "moodle-killer", checkout / "moodle-killer",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "config.yaml",
                                                      "courses.json", "state", "out", "user_requirements.md"))
        for filename in ("install.sh", "install.ps1", "requirements.txt"):
            shutil.copy2(ROOT / filename, checkout / filename)

        env = dict(os.environ, HOME=str(user), USERPROFILE=str(user),
                   MOODLE_KILLER_HOME=str(data), MOODLE_KILLER_SANDBOX="1",
                   MOODLE_KILLER_PLATFORM="", MOODLE_KILLER_CHANNEL="",
                   MOODLE_KILLER_DELIVERED_BY_AGENT="", MOODLE_URL="", MOODLE_USER="", MOODLE_PASS="")
        windows = os.name == "nt"
        if windows:
            install = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                       "-File", str(checkout / "install.ps1"), "-CliOnly", "-Python", sys.executable]
            mk = ["cmd.exe", "/d", "/c", str(data / "bin" / "mk.cmd")]
        else:
            install = ["bash", str(checkout / "install.sh"), "--cli-only", "--python", sys.executable]
            mk = [str(user / ".local" / "bin" / "mk")]

        subprocess.run(install, cwd=checkout, env=env, check=True, timeout=300)
        checkout.rename(root / "moved checkout")
        del env["MOODLE_KILLER_HOME"]

        def run(*arguments):
            result = subprocess.run([*mk, *arguments], cwd=root, env=env, check=True,
                                    stdout=subprocess.PIPE, encoding="utf-8", timeout=45)
            return json.loads(result.stdout)

        status = run("status", "--json")
        assert Path(status["install"]["app"]) == data.resolve() / "app", status
        assert not status["install"]["dirs"], status
        doctor = run("doctor", "--json")
        checks = {check["name"]: check["level"] for check in doctor["checks"]}
        assert checks["依赖 requests"] == checks["依赖 yaml"] == "ok", doctor

        source = root / "OneDrive" / "Course"
        folder = source / "Slides"
        folder.mkdir(parents=True)
        slide = folder / "Week 1.txt"
        slide.write_text("example course material", encoding="utf-8")
        target = root / "Classes" / "Course"
        (data / "teams_sources.json").write_text(json.dumps({
            "demo": {"name": "Example Course", "source": str(source), "path": str(target),
                     "folders": {"Slides": "Slides"}},
        }), encoding="utf-8")

        preview = run("test", "--json")
        assert preview["status"] == "ok" and preview["dry_run"], preview
        assert not target.exists()
        assert not (data / "out" / "last_run.json").exists()
        scan = run("fresh", "--report-only")
        assert scan["status"] == "ok" and "Week 1" in scan["notification"], scan
        assert (target / "Slides" / slide.name).read_bytes() == slide.read_bytes()
        assert not (data / "out" / "sent.log").exists()
        assert run("status", "--json")["last_run"]["status"] == "ok"
        print("Installed CLI, preview, and notification work without the checkout.")


if __name__ == "__main__":
    smoke_install()
