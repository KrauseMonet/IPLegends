"""[A367] Vercel installs from requirements.txt, not uv.lock, so every package
there must be pinned to exactly the version uv.lock holds. An open range let a
FastAPI release the suite had never run against reach production and fail
every request."""

import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _locked():
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    return {p["name"]: p["version"] for p in lock["package"] if "version" in p}


def _required():
    out = {}
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9_.-]+)(\[[^\]]*\])?\s*(\S.*)?", line)
        assert m, line
        out[m.group(1).lower().replace("_", "-")] = (m.group(3) or "").strip()
    return out


def test_every_deployed_package_is_pinned_to_the_lock():
    locked = _locked()
    required = _required()
    assert required, "requirements.txt lists nothing"
    for name, spec in required.items():
        assert spec.startswith("=="), f"{name} is not pinned: {spec or 'no version'}"
        assert name in locked, f"{name} is not in uv.lock"
        assert spec[2:] == locked[name], f"{name} {spec} but uv.lock has {locked[name]}"


def test_the_web_frameworks_own_dependencies_are_pinned_too():
    # FastAPI's range on Starlette, and pydantic's on pydantic-core, are wide
    # enough to move under a pinned FastAPI or pydantic.
    required = _required()
    for name in ("fastapi", "starlette", "pydantic", "pydantic-core"):
        assert name in required, f"{name} is not pinned in requirements.txt"
