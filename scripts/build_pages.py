"""Build the static demo (same fields as Render v41, demo sizes only) into the given directory."""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "v41" / "static"
BANNER = (
    '<div class="demo-banner">DEMO MODE · same form as the live app · '
    "example cutting sheet only · nothing is uploaded</div>"
)
BANNER_CSS = """
.demo-banner {
  position: sticky; top: 0; z-index: 20; text-align: center;
  font-size: .72rem; letter-spacing: .12em; padding: 8px 12px;
  color: #04121a; background: linear-gradient(90deg, #22d3ee, #8b5cf6);
}
"""


def build(out: Path) -> None:
    if not SRC.is_dir():
        raise SystemExit(f"Missing {SRC} — v41 static UI is required for the demo build")

    out.mkdir(parents=True, exist_ok=True)
    static = out / "static"
    static.mkdir(exist_ok=True)

    html = (SRC / "index.html").read_text()
    html = html.replace('<script src="/static/app.js"></script>', '<script src="static/app.js"></script>')
    html = html.replace("href=\"/pricing\"", "href=\"#\" title=\"Demo only\"")
    html = html.replace("<body>", "<body>\n" + BANNER, 1)
    # Hide plan / owner / support blocks that need a real backend
    for section_id in ("plan-card", "support-card", "seats-card", "onboarding-card", "owner-card"):
        html = html.replace(f'id="{section_id}"', f'id="{section_id}" hidden data-demo-hide="1"')
    (out / "index.html").write_text(html)

    # Force demo mode in the same UI script used on Render
    app_js = (SRC / "app.js").read_text()
    app_js = app_js.replace(
        "function isAdminPage() {\n  return location.pathname.replace(/\\/+$/, \"\") === \"/admin\";\n}",
        "function isAdminPage() {\n  return true; // static demo always uses the example cutting sheet\n}",
        1,
    )
    # Point sample clips at relative static paths
    app_js = app_js.replace('file: "/static/samples/', 'file: "static/samples/')
    (static / "app.js").write_text(app_js)

    # Optional sample videos (same as Render)
    samples_src = SRC / "samples"
    if samples_src.is_dir():
        samples_out = static / "samples"
        if samples_out.exists():
            shutil.rmtree(samples_out)
        shutil.copytree(samples_src, samples_out)

    with open(static / "demo-banner.css", "w") as fh:
        fh.write(BANNER_CSS)
    # Inject banner CSS into the page (index has a large inline <style>)
    html2 = (out / "index.html").read_text()
    if "demo-banner" in html2 and BANNER_CSS.strip() not in html2:
        html2 = html2.replace("</style>", BANNER_CSS + "\n  </style>", 1)
        (out / "index.html").write_text(html2)

    (out / ".nojekyll").write_text("")
    print(f"Built demo into {out}")


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "site"))
