"""Build a standalone static website in dist/ for Vercel or local hosting.

Run:  python3 -I build_web.py           (from the folder holding index.html and out/)
Reads index.html (Claude dashboard fragment) and out/*.json.
Writes dist/index.html (full HTML5 shell with light/dark theme tokens, D3 v7, and
a lightweight window.dash fetch runtime) and copies out/*.json to dist/out/*.json.
Keeps index.html untouched so the Claude artifact workflow continues to work.
"""
import hashlib
import json
import os
import re
import shutil
import sys

HERE = os.getcwd()
SRC_HTML = os.path.join(HERE, "index.html")
OUT_DIR = os.path.join(HERE, "out")
DIST_DIR = os.path.join(HERE, "dist")
DATASETS = ("models", "sources", "history", "changes", "labs", "jobs", "news", "upcoming")

SHELL_HEAD = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>AI Model Leaderboard</title>
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231c1b18'/%3E%3Crect x='6' y='16' width='5' height='10' rx='1.5' fill='%2360a5fa'/%3E%3Crect x='13.5' y='8' width='5' height='18' rx='1.5' fill='%234cd08a'/%3E%3Crect x='21' y='12' width='5' height='14' rx='1.5' fill='%23f2f0ea'/%3E%3C/svg%3E">
  <meta name="description" content="Combined public AI model rankings across overall capability, coding, reasoning, value, speed, open weights, and popularity.">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <style>
    :root {
      color-scheme: light dark;

      --font-anthropic-sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      --font-anthropic-serif: "Newsreader", "Iowan Old Style", Georgia, Cambria, "Times New Roman", serif;

      --cds-font-size-title: clamp(2.1rem, 3.8vw, 2.75rem);
      --cds-font-size-heading: 1.25rem;
      --cds-font-size-body: 0.95rem;
      --cds-font-size-caption: 0.83rem;
      --cds-font-weight-medium: 600;

      --cds-gap-xs: 6px;
      --cds-gap-sm: 10px;
      --cds-gap-md: 16px;
      --cds-gap-lg: 24px;
      --cds-pad-sm: 8px;
      --cds-pad-md: 14px;
      --cds-pad-lg: 20px;
      --cds-radius: 12px;

      /* Light/dark palette pairs */
      --bg-light: #faf9f5;
      --bg-dark: #161614;
      --panel-light: #ffffff;
      --panel-dark: #1f1f1c;
      --fg-light: #1c1b18;
      --fg-dark: #f2f0ea;
      --fg-muted-light: #5f5d55;
      --fg-muted-dark: #a6a399;
      --border-light: #e4e1d8;
      --border-dark: #32312c;
      --ok-light: #157a4b;
      --ok-dark: #4cd08a;
      --warn-light: #a65d00;
      --warn-dark: #f0ad4e;
      --bad-light: #c0322b;
      --bad-dark: #f07167;
      --axis-light: #c7c3b8;
      --axis-dark: #494740;
      --grid-light: #ece9e0;
      --grid-dark: #2a2925;
      --popover-light: #ffffff;
      --popover-dark: #262521;
      --shadow-light: 0 6px 20px rgba(20, 19, 16, 0.12);
      --shadow-dark: 0 8px 24px rgba(0, 0, 0, 0.45);
      --accent-light: #2563eb;
      --accent-dark: #60a5fa;

      --color-bg: var(--bg-light);
      --color-panel: var(--panel-light);
      --color-fg: var(--fg-light);
      --color-fg-muted: var(--fg-muted-light);
      --color-border-line: var(--border-light);
      --color-ok: var(--ok-light);
      --color-warn: var(--warn-light);
      --color-bad: var(--bad-light);
      --cds-text-secondary: var(--fg-muted-light);
      --cds-chart-axis: var(--axis-light);
      --cds-chart-grid: var(--grid-light);
      --cds-surface-popover: var(--popover-light);
      --cds-border: var(--border-light);
      --cds-shadow-popover: var(--shadow-light);
      --accent: var(--accent-light);
      accent-color: var(--accent);
    }

    @media (prefers-color-scheme: dark) {
      :root {
        --color-bg: var(--bg-dark);
        --color-panel: var(--panel-dark);
        --color-fg: var(--fg-dark);
        --color-fg-muted: var(--fg-muted-dark);
        --color-border-line: var(--border-dark);
        --color-ok: var(--ok-dark);
        --color-warn: var(--warn-dark);
        --color-bad: var(--bad-dark);
        --cds-text-secondary: var(--fg-muted-dark);
        --cds-chart-axis: var(--axis-dark);
        --cds-chart-grid: var(--grid-dark);
        --cds-surface-popover: var(--popover-dark);
        --cds-border: var(--border-dark);
        --cds-shadow-popover: var(--shadow-dark);
        --accent: var(--accent-dark);
      }
    }

    @supports (color: light-dark(white, black)) {
      :root {
        --color-bg: light-dark(var(--bg-light), var(--bg-dark));
        --color-panel: light-dark(var(--panel-light), var(--panel-dark));
        --color-fg: light-dark(var(--fg-light), var(--fg-dark));
        --color-fg-muted: light-dark(var(--fg-muted-light), var(--fg-muted-dark));
        --color-border-line: light-dark(var(--border-light), var(--border-dark));
        --color-ok: light-dark(var(--ok-light), var(--ok-dark));
        --color-warn: light-dark(var(--warn-light), var(--warn-dark));
        --color-bad: light-dark(var(--bad-light), var(--bad-dark));
        --cds-text-secondary: light-dark(var(--fg-muted-light), var(--fg-muted-dark));
        --cds-chart-axis: light-dark(var(--axis-light), var(--axis-dark));
        --cds-chart-grid: light-dark(var(--grid-light), var(--grid-dark));
        --cds-surface-popover: light-dark(var(--popover-light), var(--popover-dark));
        --cds-border: light-dark(var(--border-light), var(--border-dark));
        --accent: light-dark(var(--accent-light), var(--accent-dark));
      }
    }

    *, *::before, *::after { box-sizing: border-box; }
    html, body { margin: 0; padding: 0; background: var(--color-bg); color: var(--color-fg); }
    body {
      font-family: var(--font-anthropic-sans);
      -webkit-font-smoothing: antialiased;
      text-rendering: optimizeLegibility;
    }
    main.lb-shell {
      max-width: 1140px;
      margin: 0 auto;
      padding: clamp(20px, 3.5vw, 40px) clamp(16px, 3vw, 28px) 72px;
    }
    .dash-select {
      font: inherit;
      font-size: var(--cds-font-size-caption);
      padding: 6px 10px;
      border: 1px solid var(--color-border-line);
      border-radius: var(--cds-radius);
      background-color: var(--color-panel);
      color: var(--color-fg);
      cursor: pointer;
    }
    .dash-select:focus-visible { outline: 2px solid var(--color-fg); outline-offset: 2px; }
    .dash-skeleton { opacity: 0.55; }
    @media (prefers-reduced-motion: no-preference) {
      .dash-skeleton { animation: lb-pulse 1.4s ease-in-out infinite; }
      @keyframes lb-pulse { 0%, 100% { opacity: 0.45; } 50% { opacity: 0.78; } }
    }
    .lb-runtime-err {
      margin: 0 0 16px;
      padding: 12px 14px;
      border: 1px solid var(--color-bad);
      border-radius: var(--cds-radius);
      color: var(--color-bad);
      background: var(--color-panel);
      font-size: var(--cds-font-size-caption);
    }
  </style>
  <script src="https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js"></script>
  <script>
    (() => {
      const NAMES = ["models", "sources", "history", "changes", "labs", "jobs", "news", "upcoming"];
      const store = Object.fromEntries(NAMES.map((n) => [n, { status: "loading", data: [], meta: [] }]));
      const handlers = new Map();
      let flushQueued = false;

      const runHandler = (name) => {
        const fn = handlers.get(name);
        if (!fn) return;
        document.querySelectorAll(`[data-draw="${name}"]`).forEach((el) => {
          try { fn(el); } catch (err) { console.error("draw failed:", name, err); }
        });
      };

      const flushAll = () => {
        flushQueued = false;
        handlers.forEach((_fn, name) => runHandler(name));
      };

      const scheduleFlush = () => {
        if (flushQueued) return;
        flushQueued = true;
        if (typeof requestAnimationFrame === "function") requestAnimationFrame(flushAll);
        else setTimeout(flushAll, 0);
      };

      window.dash = {
        colors: ["#2563eb", "#16a34a", "#d97706", "#dc2626", "#7c3aed", "#0891b2", "#db2777", "#64748b"],
        data(id) {
          return store[id] || { status: "error", data: [], meta: [] };
        },
        draw(name, fn) {
          if (typeof fn === "function") handlers.set(name, fn);
          runHandler(name);
        },
        setLink(id) {
          if (!id) return;
          const next = "#" + encodeURIComponent(id);
          if (location.hash !== next) history.pushState(null, "", next);
        },
      };

      NAMES.forEach((name) => {
        fetch(`./out/${name}.json?v=__DATA_VER__`, { cache: "default" })
          .then((res) => {
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            return res.json();
          })
          .then((payload) => {
            store[name] = {
              status: "ok",
              data: Array.isArray(payload.rows) ? payload.rows : [],
              meta: Array.isArray(payload.meta) ? payload.meta : [],
            };
            scheduleFlush();
          })
          .catch((err) => {
            console.error(`Failed to load out/${name}.json:`, err);
            store[name] = { status: "error", data: [], meta: [] };
            scheduleFlush();
          });
      });

      window.addEventListener("DOMContentLoaded", () => {
        if (typeof window.d3 === "undefined") {
          const banner = document.createElement("div");
          banner.className = "lb-runtime-err";
          banner.setAttribute("role", "alert");
          banner.textContent = "D3 failed to load from CDN, so charts and formatted dates could not render.";
          const host = document.querySelector("main.lb-shell") || document.body;
          host.prepend(banner);
        }
      });
    })();
  </script>
</head>
<body>
<main class="lb-shell">
"""

SHELL_FOOT = """
</main>
</body>
</html>
"""


def strip_fragment_meta(fragment):
    return re.sub(r'^\s*<meta\s+name="dash-[^"]*"[^>]*>\s*\n?', "", fragment, flags=re.MULTILINE)


def build_web(src_html=SRC_HTML, out_dir=OUT_DIR, dist_dir=DIST_DIR):
    if not os.path.exists(src_html):
        raise SystemExit(f"missing {src_html}")
    if not os.path.isdir(out_dir):
        raise SystemExit(f"missing {out_dir}; run python3 -I build.py first")

    with open(src_html, encoding="utf-8") as f:
        fragment = f.read()
    body = strip_fragment_meta(fragment).strip()

    if os.path.exists(dist_dir):
        shutil.rmtree(dist_dir)
    dist_out = os.path.join(dist_dir, "out")
    os.makedirs(dist_out, exist_ok=True)

    missing = []
    digest = hashlib.sha256()
    for name in DATASETS:
        src = os.path.join(out_dir, f"{name}.json")
        if not os.path.exists(src):
            missing.append(f"out/{name}.json")
            continue
        with open(src, encoding="utf-8") as sf:
            compact = json.dumps(json.load(sf), separators=(",", ":")).encode("utf-8")
        digest.update(name.encode("utf-8"))
        digest.update(compact)
        with open(os.path.join(dist_out, f"{name}.json"), "wb") as df:
            df.write(compact)
    if missing:
        raise SystemExit(f"missing built datasets: {', '.join(missing)}")

    data_ver = digest.hexdigest()[:10]
    html = SHELL_HEAD.replace("__DATA_VER__", data_ver) + body + SHELL_FOOT
    with open(os.path.join(dist_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    print(f"built {dist_dir}/index.html and {len(DATASETS)} datasets in {dist_dir}/out/ (v={data_ver})")


def main():
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        print(__doc__.strip())
        return
    build_web()


if __name__ == "__main__":
    main()
