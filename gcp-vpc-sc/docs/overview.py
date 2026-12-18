#!/usr/bin/env python3
"""Draws docs/overview.svg and docs/overview-dark.svg, the picture in the README.

    python docs/overview.py
"""

from pathlib import Path

THEMES = {
    "overview.svg": dict(text="#1f2328", muted="#59636e", line="#59636e", box="#ffffff", edge="#afb8c1",
                         inside="#eef6ff", border="#0969da", outside="#f6f8fa", allow="#1a7f37", deny="#cf222e", ground="#ffffff"),
    "overview-dark.svg": dict(text="#e6edf3", muted="#9198a1", line="#9198a1", box="#161b22", edge="#3d444d",
                              inside="#0c2137", border="#4493f8", outside="#11161d", allow="#3fb950", deny="#f85149", ground="#0d1117"),
}


def draw(c):
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 440" font-family="-apple-system, Segoe UI, Helvetica, Arial, sans-serif" font-size="14">',
        "<defs>",
        *(f'<marker id="{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 10 5 0 10z" fill="{c[k]}"/></marker>' for k in ("allow", "line")),
        "</defs>",
        f'<rect width="960" height="440" rx="8" fill="{c["ground"]}"/>',
    ]

    def text(x, y, body, color="text", size=14, weight=400, anchor="middle"):
        out.append(f'<text x="{x}" y="{y}" fill="{c[color]}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}">{body}</text>')

    def box(x, y, w, title, note, edge="edge"):
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="64" rx="6" fill="{c["box"]}" stroke="{c[edge]}" stroke-width="1.5"/>')
        text(x + w / 2, y + 28, title, weight=600)
        text(x + w / 2, y + 48, note, "muted", 12)

    def arrow(points, color="allow", dash=""):
        path = "M" + " L".join(f"{x} {y}" for x, y in points)
        extra = f' stroke-dasharray="{dash}"' if dash else ""
        out.append(f'<path d="{path}" fill="none" stroke="{c[color]}" stroke-width="2" marker-end="url(#{color})"{extra}/>')

    # The two areas
    out.append(f'<rect x="300" y="56" width="280" height="360" rx="10" fill="{c["inside"]}" stroke="{c["border"]}" stroke-width="2.5" stroke-dasharray="9 5"/>')
    text(440, 38, "Your perimeter", "border", 15, 700)
    out.append(f'<rect x="716" y="56" width="228" height="360" rx="10" fill="{c["outside"]}" stroke="{c["edge"]}" stroke-width="1.5"/>')
    text(830, 38, "Databricks' Google Cloud projects", "muted", 14, 600)

    box(340, 84, 200, "Classic clusters", "in your VPC")
    box(340, 204, 200, "Data lake", "Cloud Storage, BigQuery")
    box(340, 324, 200, "Workspace bucket", "in your project")
    box(732, 84, 196, "Managed files", "runtime images")
    box(732, 204, 196, "Serverless compute", "warehouses, notebooks, jobs")
    box(732, 324, 196, "Control plane", "and Unity Catalog")
    box(16, 204, 190, "Admins and CI/CD", "your people and pipelines")
    box(16, 324, 190, "Stolen credential", "from any other network", "deny")

    # Out, inside, in
    arrow([(540, 116), (730, 116)])
    text(648, 106, "egress rule", "allow", 12, 600)
    arrow([(440, 148), (440, 202)], "line")
    text(450, 180, "no rule needed", "muted", 12, 400, "start")
    arrow([(732, 236), (542, 236)])
    text(648, 226, "ingress rule", "allow", 12, 600)
    arrow([(732, 366), (542, 366)])
    text(648, 384, "ingress rules", "allow", 12, 600)
    arrow([(732, 344), (624, 344), (624, 256), (542, 256)])
    arrow([(206, 236), (338, 236)])
    text(253, 226, "ingress rule", "allow", 12, 600)

    # Refused at the line
    out.append(f'<path d="M206 356 H290" fill="none" stroke="{c["deny"]}" stroke-width="2" stroke-dasharray="5 4"/>')
    out.append(f'<circle cx="300" cy="356" r="11" fill="{c["ground"]}" stroke="{c["deny"]}" stroke-width="2"/>')
    out.append(f'<path d="M295.500 351.500 l9 9 m0 -9 l-9 9" stroke="{c["deny"]}" stroke-width="2"/>')
    text(246, 346, "refused", "deny", 12, 600)
    out.append("</svg>")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    for name, colors in THEMES.items():
        (Path(__file__).parent / name).write_text(draw(colors), encoding="utf-8", newline="\n")
        print("Wrote", name)
