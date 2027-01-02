#!/usr/bin/env python3
"""Bundle tools/rp_web/ into a single self-contained rp_web_bundle.py for Termux."""

from __future__ import annotations

import base64
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
OUT_FILE = ROOT.parent / "rp_web_bundle.py"

INCLUDE_PATTERNS = [
    "__init__.py",
    "contracts.py",
    "storage.py",
    "prompt_builder.py",
    "proxy_client.py",
    "server.py",
    "static/index.html",
    "static/css/*.css",
    "static/js/*.js",
    "assets/*.jpg",
]


def build_bundle(out_path: Path = OUT_FILE) -> Path:
    buf = io.BytesIO()
    files: list[Path] = []
    seen: set[Path] = set()
    for pattern in INCLUDE_PATTERNS:
        for path in sorted(ROOT.glob(pattern)):
            if path.is_file() and path not in seen:
                seen.add(path)
                files.append(path)

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in files:
            rel = path.relative_to(ROOT).as_posix()
            zf.write(path, arcname=f"rp_web/{rel}")

    payload_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    wrapped_lines = [payload_b64[i : i + 100] for i in range(0, len(payload_b64), 100)]
    b64_block = "\n".join(wrapped_lines)

    runner = f'''#!/usr/bin/env python3
"""Self-contained Floor of Art — Netzach RP Web Server for Termux (Zero Dependencies).

Usage in Termux:
    python rp_web.py
Then open in your phone browser:
    http://127.0.0.1:5000
"""

from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import sys
import types
import zipfile

_BUNDLE_ZIP_B64 = """
{b64_block}
"""


def _load_embedded_package() -> types.ModuleType:
    raw_zip = base64.b64decode("".join(_BUNDLE_ZIP_B64.split()))
    zf = zipfile.ZipFile(io.BytesIO(raw_zip), "r")

    pkg = types.ModuleType("rp_web")
    pkg.__path__ = []
    pkg.__package__ = "rp_web"
    sys.modules["rp_web"] = pkg

    embedded_files: dict[str, bytes] = {{}}
    for name in zf.namelist():
        if name.startswith("rp_web/") and not name.endswith(".py"):
            rel = name[len("rp_web/"):]
            embedded_files[rel] = zf.read(name)
            embedded_files["/" + rel] = embedded_files[rel]

    module_order = ["contracts", "storage", "prompt_builder", "proxy_client", "server"]
    loaded: dict[str, types.ModuleType] = {{}}
    for mod_name in module_order:
        src = zf.read(f"rp_web/{{mod_name}}.py").decode("utf-8")
        full_name = f"rp_web.{{mod_name}}"
        mod = types.ModuleType(full_name)
        mod.__file__ = f"<bundle>/rp_web/{{mod_name}}.py"
        mod.__package__ = "rp_web"
        sys.modules[full_name] = mod
        sys.modules[mod_name] = mod
        setattr(pkg, mod_name, mod)
        exec(compile(src, mod.__file__, "exec"), mod.__dict__)
        loaded[mod_name] = mod

    server_mod = loaded["server"]
    if hasattr(server_mod, "EMBEDDED_FILES") and isinstance(server_mod.EMBEDDED_FILES, dict):
        server_mod.EMBEDDED_FILES.update(embedded_files)
    else:
        setattr(server_mod, "EMBEDDED_FILES", embedded_files)
    return server_mod


def main() -> int:
    server_mod = _load_embedded_package()
    return int(server_mod.main() or 0)


if __name__ == "__main__":
    sys.exit(main())
'''

    out_path.write_text(runner, encoding="utf-8")
    out_path.chmod(0o755)
    print(f"Bundled {len(files)} files into {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    return out_path


if __name__ == "__main__":
    build_bundle()
