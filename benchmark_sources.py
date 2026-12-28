"""Shared benchmark identities used for both ingestion and offline validation."""
from datetime import date
import re

LIVEBENCH_URL = "https://livebench.ai/"
SUITES = {
    "long_agentic": "lb_agentic", "reasoning": "lb_reasoning", "coding": "lb_coding",
    "browser": "lb_browser", "data_analysis": "lb_data", "research": "lb_research",
    "design": "lb_design",
}
LIVEBENCH_ALIASES = {
    "claude-fable-5.2": "fable-5.2",
    "claude-haiku-5.5": "haiku-5.5",
    "claude-opus-5.5": "opus-5.5",
    "claude-opus-5.6": "opus-5.6",
    "claude-sonnet-5.5": "sonnet-5.5",
    "claude-sonnet-5.6": "sonnet-5.6",
    "ergo-1.0": "amazon-ergo",
    "muse-wonder-1.0": "muse-wonder",
    "mistral-large-4-0": "mistral-large-4",
    "nemotron-super-vl-3.5": "nemotron-3.5-super-vl",
}

VALS_URL = "https://www.vals.ai/benchmarks/vals_index"
TBENCH_URL = "https://www.vals.ai/benchmarks/terminal-bench-4-1"

# Exact /models/ slugs. A display name can refer to several different runs.
# In particular Mistral Large 4 Preview and the open release are separate rows.
VALS_IDS = {
    "alibaba_qwen4-max": "qwen4-max",
    "anthropic_claude-fable-5-2": "fable-5.2",
    "anthropic_claude-haiku-5-5": "haiku-5.5",
    "anthropic_claude-opus-5-5": "opus-5.5",
    "anthropic_claude-opus-5-6": "opus-5.6",
    "anthropic_claude-sonnet-5-5": "sonnet-5.5",
    "anthropic_claude-sonnet-5-6": "sonnet-5.6",
    "baseten_nemotron-3.5-super-vl-120b-a12b": "nemotron-3.5-super-vl",
    "deepseek_deepseek-v4.1-flash-1017": "deepseek-v4.1-flash-1017",
    "deepseek_deepseek-v4.1-flash-1214": "deepseek-v4.1-flash-1214",
    "google_gemini-4-carbon": "gemini-4-carbon",
    "google_gemini-4-hydrogen": "gemini-4-hydrogen",
    "google_gemini-4-neon": "gemini-4-neon",
    "google_gemini-helium": "gemini-helium",
    "kimi_kimi-k3.1-pro": "kimi-k3.1-pro",
    "meta_muse-ember-1-1": "muse-ember-1.1",
    "meta_muse-glimmer-1.5-30b": "muse-glimmer-1.5",
    "meta_muse-wonder": "muse-wonder",
    "meta_muse-wonder-full": "muse-wonder-full",
    "minimax_minimax-m3.1-flash": "minimax-m3.1-flash",
    "minimax_minimax-m4": "minimax-m4",
    "mistralai_mistral-5-flash": "mistral-5-flash",
    "mistralai_mistral-5-nano": "mistral-5-nano",
    "mistralai_mistral-large-4-oss": "mistral-large-4",
    "openai_gpt-6.1-sol": "gpt-6.1-sol",
    "openai_gpt-6.1-terra": "gpt-6.1-terra",
    "openai_gpt-6.2-astra": "gpt-6.2-astra",
    "openai_gpt-6.2-sol": "gpt-6.2-sol",
    "openai_gpt-6.3-astra": "gpt-6.3-astra",
    "stepfun_step-5-preview": "step-5",
    "tencent_hy4": "tencent-hy4",
    "thinkingmachines_inkling-2-mini": "inkling-2-mini",
    "thinkingmachines_inkling-2-small": "inkling-2-small",
    "zai_glm-5.3-flash": "glm-5.3-flash",
    "zai_glm-5.4": "glm-5.4",
}

BOARDS = {
    "webapps": {
        "name": "Vibe Code Bench v1.1.1",
        "url": "https://www.vals.ai/benchmarks/vibe-code-v1-1-1",
        "used_for": "Web and UI building",
        "note": "Vals AI web app scores using OpenHands. Costs are USD per test.",
    },
    "programbench": {
        "name": "ProgramBench",
        "url": "https://www.vals.ai/benchmarks/programbench",
        "used_for": "Coding agents, Test automation and QA",
        "note": "Vals AI measures how accurately a model reproduces program behavior. Costs are USD per test where reported.",
    },
    "excel": {
        "name": "Excel Modeling Benchmark v1.1",
        "url": "https://www.vals.ai/benchmarks/emb-v1-1",
        "used_for": "Data analysis",
        "note": "Vals AI financial modeling tasks in Excel. Costs are USD per test.",
    },
}

# Some specialist boards include additional models. Keep versions explicit.
SPECIALIST_IDS = {
    **VALS_IDS,
    "anthropic_claude-fable-5-1": "fable-5.1",
    "anthropic_claude-opus-4-7": "opus-4.7",
    "google_gemini-3.8-flash": "gemini-3.8-flash",
    "google_gemini-4-argon": "gemini-4-argon",
    "grok_grok-4.7": "grok-4.7",
    "meta_muse_spark_1_3": "muse-spark-1.3",
    "openai_gpt-6-astra": "gpt-6-astra",
    "openai_gpt-6-luna": "gpt-6-luna",
    "xiaomi_mimo-v2.6-pro": "mimo-v2.6-pro",
}

TBENCH_HARNESS = "Mini-SWE-agent"
WEBAPPS_HARNESS = "OpenHands"
BOARD_URLS = {"lb": LIVEBENCH_URL, "vals": VALS_URL, "tbench": TBENCH_URL,
              **{key: spec["url"] for key, spec in BOARDS.items()}}
METRIC_SOURCE = {
    **{metric: "lb" for metric in (*SUITES.values(), "lb_overall", "lb_cost_per_success")},
    "vals_index": "vals", "vals_cost_per_test": "vals", "tbench": "tbench",
    **{metric: board for board in BOARDS for metric in (board, board + "_cost_per_test")},
}
# Register only reviewed manual records. Unobserved legacy scores require no entry.
# (metric, model_id) -> (source_id, source_url, source_model, config)
MANUAL_RECORDS = {}


def config(board, day):
    if board == "lb":
        return "LiveBench 2.0 · seven-suite release " + day
    if board == "tbench":
        return "Terminal-Bench 4.1 · " + TBENCH_HARNESS
    if board == "vals":
        return "Vals Index"
    return BOARDS[board]["name"] + (" · " + WEBAPPS_HARNESS if board == "webapps" else "")


def livebench_model(slug, models):
    model = LIVEBENCH_ALIASES.get(slug, slug)
    if model != slug and model in models and slug in models:
        raise ValueError(f"Ambiguous LiveBench model {slug}")
    # An explicit mapping pins the upstream label. Do not silently accept a
    # different row just because it happens to match our internal model key.
    if slug in LIVEBENCH_ALIASES.values():
        return None
    return model if model in models else None


def vals_model(slug, updated, *, specialist=False):
    # The undated Ergo entry is an older, separate run. Never fall back to it.
    ergo = re.fullmatch(r"amazon_ergo-1\.0-(\d{4}-\d{2}-\d{2})", slug)
    if ergo:
        run = date.fromisoformat(ergo[1])
        if run > updated:
            raise ValueError("Vals Ergo run is newer than the dataset")
        return "amazon-ergo", run
    ids = SPECIALIST_IDS if specialist else VALS_IDS
    return ids.get(slug), date.min


def matches(metric, key, row, models):
    """Resolve the upstream identity independently of the key on the receipt."""
    sid, url, slug, observed_config = (row[f] for f in ("source_id", "source_url", "source_model", "config"))
    board = METRIC_SOURCE.get(metric)
    if board is None:
        return MANUAL_RECORDS.get((metric, key)) == (sid, url, slug, observed_config)
    day = row["board_date"]
    if sid != board or url != BOARD_URLS[board] or observed_config != config(board, day):
        return False
    if board == "lb":
        return livebench_model(slug, models) == key
    model, _ = vals_model(slug, date.fromisoformat(day), specialist=board in BOARDS)
    return model == key
