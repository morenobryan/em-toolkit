"""Screenshot the seven demo pages, dump their JSON and check 390 px overflow.

Usage:
    uv run python scripts/page_shots.py --out DIR [--repo PATH] [--now ISO]
        [--seed N] [--chrome PATH] [--skip-generate] [--no-overflow-check]

Generates a demo sandbox in DIR/demo, builds the seven pages (four dashboards,
two plan pages, the VP page) into DIR/pages, writes their ``--json`` output to
DIR/json, and takes light and dark shots at 1440 and 390 px into DIR/shots
(28 PNGs). DIR must be outside the repository. ``--repo`` selects the checkout
whose ``em`` builds the pages (for before/after comparisons).

Headless Chrome will not lay out a viewport narrower than its minimum window
width, so the 390 px shots and the overflow check render a wrapper page that
holds a 390 px-wide <iframe> of the page; the overflow check measures the
iframe document's scrollWidth (needs --allow-file-access-from-files so the
wrapper may read the file:// iframe). Dark mode has no working Chrome flag here, so
the dark shot renders a temp copy with the media query forced on and the light shot a copy
with it forced off (headless Chrome follows the OS appearance otherwise).
"""

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PAGES = (
    [(f"{t}-dashboard", ["dashboard", "build", "--team", t]) for t in ("ATL", "BOR", "COB", "DUN")]
    + [(f"{t}-plan", ["plan", "build", "--team", t]) for t in ("BOR", "ATL")]
    + [("vp", ["compare", "build-vp", "--team", "ATL"])]
)
SIZES = {1440: 2600, 390: 6000}


def darken(html: str) -> str:
    html, n1 = re.subn(re.escape("(prefers-color-scheme:dark)"), "all", html)
    html, n2 = re.subn(re.escape("color-scheme:light dark"), "color-scheme:dark", html)
    assert n1 and n2, f"dark replacements missed (media={n1}, color-scheme={n2})"
    return html


def lighten(html: str) -> str:
    """Pin light mode: headless Chrome otherwise follows the OS appearance, so a Mac in Dark Mode
    would turn the "light" shots dark."""
    html, n1 = re.subn(re.escape("(prefers-color-scheme:dark)"), "not all", html)
    html, n2 = re.subn(re.escape("color-scheme:light dark"), "color-scheme:light", html)
    assert n1 and n2, f"light replacements missed (media={n1}, color-scheme={n2})"
    return html


def wrap(src: Path, width: int, height: int, probe: bool = False) -> str:
    """Wrapper page showing ``src`` in a ``width`` px iframe."""
    script = ""
    if probe:
        script = (
            "<script>window.addEventListener('load',function(){var d=document.getElementById('f')"
            ".contentDocument;document.body.setAttribute('data-sw',"
            "d.documentElement.scrollWidth)});</script>"
        )
    return (
        "<!doctype html><html><head><style>html,body{margin:0;background:#888}"
        f"iframe{{border:0;display:block;width:{width}px;height:{height}px}}</style></head>"
        f'<body><iframe id="f" src="{src.as_uri()}"></iframe>{script}</body></html>'
    )


def chrome(chrome_bin: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [chrome_bin, "--headless=new", "--hide-scrollbars", "--virtual-time-budget=5000", *args],
        capture_output=True, text=True, check=True,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", default=None)
    ap.add_argument("--now", default="2026-11-30T09:00:00+00:00")
    ap.add_argument("--seed", default="1")
    ap.add_argument("--chrome", default=CHROME)
    ap.add_argument("--skip-generate", action="store_true")
    ap.add_argument("--no-overflow-check", action="store_true")
    a = ap.parse_args()

    here = Path(__file__).resolve().parent.parent
    top = Path(subprocess.run(["git", "-C", str(here), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, check=True).stdout.strip()).resolve()
    out = Path(a.out).resolve()
    if out == top or top in out.parents:
        print(f"--out must be outside the repo ({top})", file=sys.stderr)
        return 2
    repo = Path(a.repo).resolve() if a.repo else here
    em = ["uv", "run", "--project", str(repo), "em"]
    demo, pages, jsons, shots = out / "demo", out / "pages", out / "json", out / "shots"
    for d in (pages, jsons, shots):
        d.mkdir(parents=True, exist_ok=True)

    if not a.skip_generate:
        subprocess.run([*em, "demo", "generate", "--out", str(demo), "--seed", str(a.seed),
                        "--now", a.now, "--force"], check=True, cwd=here)
    common = ["--config", str(demo / "config"), "--data", str(demo / "data"), "--now", a.now]
    for name, cmd in PAGES:
        subprocess.run([*em, *cmd, *common, "--out", str(pages / f"{name}.html")], check=True, cwd=here)
        res = subprocess.run([*em, *cmd, *common, "--json"], check=True, cwd=here,
                             capture_output=True, text=True)
        (jsons / f"{name}.json").write_text(res.stdout)

    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        for name, _ in PAGES:
            page = pages / f"{name}.html"
            html = page.read_text()
            dark, light = tmp / f"{name}-dark.html", tmp / f"{name}-light.html"
            dark.write_text(darken(html))
            light.write_text(lighten(html))
            for w, h in SIZES.items():
                for mode, src in (("light", light), ("dark", dark)):
                    png = shots / f"{name}-{w}-{mode}.png"
                    if w == 390:
                        target = tmp / f"{name}-{mode}-wrap.html"
                        target.write_text(wrap(src, w, h))
                        size = f"{w},{h}"
                    else:
                        target, size = src, f"{w},{h}"
                    chrome(a.chrome, f"--window-size={size}", f"--screenshot={png}", target.as_uri())
                    print(f"shot {png}")

        if a.no_overflow_check:
            return 0
        bad = False
        for name, _ in PAGES:
            target = tmp / f"{name}-probe.html"
            target.write_text(wrap(pages / f"{name}.html", 390, 2000, probe=True))
            res = chrome(a.chrome, "--allow-file-access-from-files", "--window-size=900,2000", "--dump-dom", target.as_uri())
            m = re.search(r'data-sw="(\d+)"', res.stdout)
            if not m:
                print(f"{name}: no scrollWidth", file=sys.stderr)
                bad = True
                continue
            sw = int(m.group(1))
            print(f"{name}: {sw}")
            bad |= sw > 390
        return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
