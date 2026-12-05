"""The packages a project says it always needs, as the names code imports them by.

Only unconditional requirements count. An optional extra, or a requirement
with an environment marker (`tomli; python_version < "3.11"`), may really be
missing at runtime, so a try/except ImportError around it is fair.
"""

from __future__ import annotations

import re
import tomllib
from functools import lru_cache
from importlib import metadata
from pathlib import Path

# Distributions whose import name isn't their own name, normalized. Used when
# the package isn't installed where straightface runs (CI usually doesn't install
# the project).
KNOWN_IMPORTS = {
    "pyyaml": {"yaml"},
    "beautifulsoup4": {"bs4"},
    "pillow": {"PIL"},
    "scikit_learn": {"sklearn"},
    "scikit_image": {"skimage"},
    "python_dateutil": {"dateutil"},
    "opencv_python": {"cv2"},
    "opencv_python_headless": {"cv2"},
    "protobuf": {"google.protobuf"},
    "attrs": {"attr", "attrs"},
    "pyjwt": {"jwt"},
    "python_dotenv": {"dotenv"},
    "psycopg2_binary": {"psycopg2"},
    "psycopg_binary": {"psycopg"},
    "pymupdf": {"fitz"},
    "pyzmq": {"zmq"},
    "pyserial": {"serial"},
    "msgpack_python": {"msgpack"},
    "google_cloud_storage": {"google.cloud.storage"},
    "typing_extensions": {"typing_extensions"},
}

_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _requirement(spec: str) -> str | None:
    """The distribution name of an unconditional requirement, else None."""
    spec = spec.split("#", 1)[0].strip()
    if not spec or spec.startswith("-") or ";" in spec or "://" in spec:
        return None
    m = _NAME.match(spec)
    return normalize(m.group(1)) if m else None


def _from_pyproject(path: Path) -> tuple[set[str], str | None]:
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    project = data.get("project", {})
    names = {n for spec in project.get("dependencies", []) if (n := _requirement(spec))}
    poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
    for name, value in poetry.items():
        if name.lower() == "python":
            continue
        if isinstance(value, dict) and (value.get("optional") or "markers" in value or "python" in value):
            continue
        if isinstance(value, list):  # several specs for different platforms
            continue
        names.add(normalize(name))
    own = project.get("name") or data.get("tool", {}).get("poetry", {}).get("name")
    return names, normalize(own) if own else None


def _from_requirements(path: Path) -> set[str]:
    return {n for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
            if (n := _requirement(line))}


@lru_cache(maxsize=1)
def _installed() -> dict[str, set[str]]:
    """Distribution -> top-level import names, for what's installed here."""
    out: dict[str, set[str]] = {}
    try:
        for top, dists in metadata.packages_distributions().items():
            for dist in dists:
                out.setdefault(normalize(dist), set()).add(top)
    except Exception:  # straightface: ignore[SF301] broken metadata just means no extra names
        pass
    return out


def import_names(dist: str) -> set[str]:
    names = KNOWN_IMPORTS.get(dist) or _installed().get(dist)
    if names:
        return set(names)
    names = {dist}
    if dist.startswith("python_"):
        names.add(dist.removeprefix("python_"))
    return names


@lru_cache(maxsize=8)
def required_imports(root: Path) -> dict[str, str]:
    """Import name -> the file that declares it, for every unconditional requirement."""
    found: dict[str, str] = {}
    own: str | None = None
    sources: list[tuple[str, set[str]]] = []
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            names, own = _from_pyproject(pyproject)
            sources.append(("pyproject.toml", names))
        except (OSError, tomllib.TOMLDecodeError):
            pass
    for name in ("requirements.txt", "requirements.in"):
        path = root / name
        if path.is_file():
            try:
                sources.append((name, _from_requirements(path)))
            except OSError:
                pass
    for where, dists in sources:
        for dist in dists:
            if dist == own:
                continue
            for module in import_names(dist):
                found.setdefault(module, where)
    return found
