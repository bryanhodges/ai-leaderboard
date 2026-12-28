"""Import the final SWE-rebench Model cohort, separately from live rankings."""
from html.parser import HTMLParser
import re

URL = "https://swe-rebench.com/"
DATE = "2026-12-15"
HEADERS = ["#", "Model", "Resolved Rate (%)", "Pass@3 (%)", "Cost per Problem ($)", "Tokens per Problem"]

# Pin publisher, model, effort and track together. The page also lists older
# models and complete agent systems, which do not share this evaluation.
ROUTES = {
    "Gemini Gemini 4 Neon [high] Model": "google/gemini-4-neon",
    "OpenAI GPT-6.3 Astra [high] Model": "openai/gpt-6.3-astra",
    "OpenAI GPT-6.2 Astra [high] Model": "openai/gpt-6.2-astra",
    "Anthropic Fable 5.2 [high] Model": "anthropic/claude-fable-5.2",
    "OpenAI GPT-6.2 Sol [high] Model": "openai/gpt-6.2-sol",
    "Anthropic Opus 5.5 [high] Model": "anthropic/claude-opus-5.5",
    "DeepSeek DeepSeek-V4.1 Flash [max] Model": None,  # 1017 vs 1214 unknown
    "Z.ai GLM-5.4 [max] Model": "z-ai/glm-5.4",
    "Kimi Kimi K3.1 Pro [max] Model": "moonshotai/kimi-k3.1-pro",
    "Qwen Qwen4-35B-A3B [xhigh] Model": "qwen/qwen4-35b-a3b",
}


class Leaderboard(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.text = []
        self.tables = 0
        self.row = self.cell = None
        self.skip = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip = True
        elif tag == "table":
            self.tables += 1
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data):
        if not self.skip:
            (self.cell if self.cell is not None else self.text).append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = False
        elif tag in ("td", "th"):
            if self.row is None or self.cell is None:
                raise ValueError("Malformed SWE-rebench table")
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr":
            if self.row is None or self.cell is not None:
                raise ValueError("Malformed SWE-rebench row")
            self.rows.append(self.row)
            self.row = None


def snapshot(raw, fetch):
    """Return evidence for reviewed routes only. Never advance its release date."""
    page = Leaderboard()
    page.feed(fetch(URL).decode("utf-8"))
    page.close()
    text = " ".join(" ".join(page.text).split())
    required = ("final SWE-rebench leaderboard update", "From 01/07/2026 To 01/11/2026",
                "100 problems from 91 repositories", f"[{DATE}]: Added 100 tasks from July-October 2026",
                "Each model was run 3 times.")
    if not all(marker in text for marker in required):
        raise ValueError("Unexpected SWE-rebench release or task window")
    if page.tables != 1 or not page.rows or page.rows[0] != HEADERS or page.row is not None:
        raise ValueError("Unexpected SWE-rebench table")

    routes = {}
    for key, spec in raw["model_specs"].items():
        route = spec["provider_id"]
        if route in routes:
            raise ValueError(f"Ambiguous provider ID for {key}")
        routes[route] = key
    results, seen = {}, set()
    for row in page.rows[1:]:
        if len(row) != len(HEADERS):
            raise ValueError("Incomplete SWE-rebench row")
        rank, name, resolved, passed, cost, _ = row
        if resolved == passed == cost == "N/A":
            continue
        if rank != str(len(seen) + 1) or name not in ROUTES or name in seen:
            raise ValueError(f"Unexpected SWE-rebench model at rank {rank}")
        seen.add(name)
        rate = re.fullmatch(r"(\d{1,3}\.\d)% ± \d{1,3}\.\d{2}%", resolved)
        if (not rate or not re.fullmatch(r"\d{1,3}\.\d%", passed)
                or not re.fullmatch(r"\$\d{1,6}\.\d{2}", cost)):
            raise ValueError(f"Invalid SWE-rebench measurements at rank {rank}")
        resolved_pct, pass_pct = float(rate[1]), float(passed[:-1])
        if not 0 <= resolved_pct <= pass_pct <= 100:
            raise ValueError(f"Invalid SWE-rebench percentages at rank {rank}")
        route = ROUTES[name]
        if route is not None and route in routes:
            results[routes[route]] = {
                "resolved": resolved_pct, "pass_at_3": pass_pct,
                "cost_per_problem": float(cost[1:]), "effort": name.split("[")[1].split("]")[0],
            }
    if seen != ROUTES.keys() or not results:
        raise ValueError("Incomplete or unmatched SWE-rebench cohort")
    return {"title": "SWE-rebench", "date": DATE, "url": URL, "tasks": 100, "runs": 3,
            "results": results}
