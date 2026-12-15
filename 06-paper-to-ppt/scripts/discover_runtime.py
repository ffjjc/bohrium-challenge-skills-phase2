"""Record what the runtime can actually do, separating claims from measurements.

Four classes are kept apart:
  official_declared  - tools named by the organizer (resources.yaml or task.md)
  runtime_measured   - probes executed in this process/container
  local_dev_only     - capabilities that exist only on the dev machine (e.g. COM)
  unverified         - declared but untested here
"""

import argparse
import importlib
import json
import os
import platform
import shutil
import subprocess
import sys


def which(name):
    return shutil.which(name)


def module_version(name):
    try:
        m = importlib.import_module(name)
        return getattr(m, "__version__", "installed")
    except Exception:
        return None


def run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace")[:400]
    except Exception as e:
        return None, str(e)


def read_resources(path):
    """Minimal YAML subset: top-level 'resources:' list with plain keys."""
    if not path or not os.path.isfile(path):
        return None
    items, cur = [], None
    for raw in open(path, encoding="utf-8", errors="replace"):
        line = raw.rstrip("\n")
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.strip() == "resources:":
            continue
        if line.lstrip().startswith("- "):
            if cur:
                items.append(cur)
            cur = {}
            body = line.split("- ", 1)[1]
            if ":" in body:
                k, v = body.split(":", 1)
                cur[k.strip()] = v.strip().strip('"\'')
        elif cur is not None and ":" in line:
            k, v = line.split(":", 1)
            cur[k.strip()] = v.strip().strip('"\'')
    if cur:
        items.append(cur)
    return {"resources": items}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--resources", default=None, help="path to environment/resources.yaml if present")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    tools = {}
    for name in ("pdftotext", "pdftoppm", "pdfinfo", "pdfimages", "soffice", "libreoffice",
                 "tesseract", "fc-list", "python", "python3", "node"):
        path = which(name)
        tools[name] = {"found": bool(path), "path": path}
    if tools["pdftotext"]["found"]:
        rc, out = run(["pdftotext", "-v"])
        tools["pdftotext"]["version_output"] = out.strip().split("\n")[0] if out else ""
    if tools["soffice"]["found"]:
        rc, out = run(["soffice", "--version"])
        tools["soffice"]["version_output"] = out.strip()

    modules = {}
    for mod in ("pptx", "fitz", "PIL", "lxml", "yaml", "numpy", "pandas", "docx"):
        modules[mod] = module_version(mod)

    fonts = []
    if tools["fc-list"]["found"]:
        rc, out = run(["fc-list", ":", "family"])
        fonts = sorted(set(x.strip() for x in out.split("\n") if x.strip()))[:200]
    elif os.path.isdir(r"C:\Windows\Fonts"):
        names = [f for f in os.listdir(r"C:\Windows\Fonts") if f.lower().endswith((".ttf", ".ttc", ".otf"))]
        fonts = sorted(names)[:200]

    com = None
    if sys.platform.startswith("win"):
        ps = ("try { $a = New-Object -ComObject PowerPoint.Application; "
              "$v = $a.Version; $a.Quit(); 'ok:' + $v } catch { 'fail:' + $_.Exception.Message }")
        rc, out = run(["powershell", "-NoProfile", "-Command", ps], timeout=120)
        com = {"available": bool(out.startswith("ok")), "detail": out.strip()[:120]}

    declared = read_resources(args.resources)
    caps = {
        "schema": "paper2deck/capabilities/v1",
        "platform": {"system": platform.system(), "release": platform.release(), "python": sys.version.split()[0]},
        "official_declared": declared if declared else {"status": "resources.yaml not provided"},
        "runtime_measured": {
            "tools": tools,
            "python_modules": modules,
            "font_sample_count": len(fonts),
            "fonts_sample": fonts[:40],
            "windows_powerpoint_com": com,
            "pdf_text_backend": "pdftotext -bbox-layout" if tools["pdftotext"]["found"] else None,
            "pdf_render_backend": "pdftoppm" if tools["pdftoppm"]["found"] else None,
            "office_render_backend": ("soffice" if tools["soffice"]["found"] else
                                      ("powerpoint-com" if (com or {}).get("available") else None)),
            "notes_master_in_template": None,
        },
        "local_dev_only": [k for k in ("windows_powerpoint_com",) if (com or {}).get("available")],
        "unverified": [],
    }
    for name in ("pdf-text-tool", "pdf-render-tool", "ocr-tool", "latex-compiler",
                 "office-renderer", "browser-automation", "font-discovery",
                 "scientific-python", "official-deepseek-harness"):
        caps["unverified"].append("%s (declared by organizer, no version or invocation available)" % name)
    with open(os.path.join(args.out, "capabilities.json"), "w", encoding="utf-8") as f:
        json.dump(caps, f, ensure_ascii=False, indent=2)
    print(json.dumps({"render_backend": caps["runtime_measured"]["office_render_backend"],
                      "pdf_text": caps["runtime_measured"]["pdf_text_backend"],
                      "com": com}, ensure_ascii=False))


if __name__ == "__main__":
    main()
