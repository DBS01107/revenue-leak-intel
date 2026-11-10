"""Optional language-model writer. The model sees facts only, and its output must pass the verifier.

Initial implementation. The HTTP call follows the documented Anthropic Messages API but has NOT been
run in development (no network). Everything around it is tested with an injected fake.
Data leaving the machine when this is used: the fact list (aggregates, top store/SKU ids), never raw rows.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from urllib.parse import urlparse

from atlas import __version__
from atlas.explain.facts import Fact, Getter, collect_facts, display_value
from atlas.explain.narrate import Explanation, template_sentences
from atlas.explain.verify import parse_cites, verify

Completer = Callable[[str, str], str]  # (system, user) -> text

# Some hosts sit behind a firewall (Cloudflare error 1010) that rejects Python's default
# "Python-urllib" user-agent, so we always identify ourselves. ATLAS_LLM_USER_AGENT overrides it.
DEFAULT_USER_AGENT = f"atlas-revenue-leak-intel/{__version__}"

SYSTEM = (
    "You write a short plain-language explanation of revenue lost to stockouts for a retail manager. "
    "Use ONLY the facts provided; you may choose the order, merge facts into fewer sentences and "
    "decide what to emphasise, but you may not add anything the facts do not say.\n"
    "Format: 5 to 9 lines, one sentence per line, no headings. End every line with the ids of the "
    "facts it uses in square brackets, for example [F4, F5].\n"
    "Rules the output is checked against, and rejected if broken:\n"
    "- Every number must appear in a fact you cite on that line. Write money and counts as whole "
    "numbers with thousands separators (116027 as 116,027) and shares as the percentage given (6.3%). Do not write 'thousand', 'million', 'K' or currency "
    "symbols.\n"
    "- Include the headline on one line: the estimated total lost revenue ITSELF (not only its range), "
    "with its range and the range's level (for example a 90% range), citing the total, range and "
    "level facts together.\n"
    "- Whenever you give a store-SKU's figures, name the store-SKU (for example S004/K0031) and cite "
    "its name fact on the same line.\n"
    "- Cite only facts whose figure or name you actually write on that line, and write the figure of "
    "every fact you cite (a count may be written in digits or in words, for example 'four causes'). "
    "Values are already rounded for you: copy them, do not round again.\n"
    "- Read each fact's meaning literally: a share of the whole network or of the top items combined "
    "is never the share of one store-SKU.\n"
    "- Say 'estimated' (or 'estimate') on every line that uses an estimate.\n"
    "- If a fact says the dataset is simulated, say so in the first line.\n"
    "- Name every cause listed as not assessed, in one line, and say they are not counted as zero.\n"
    "- Never use the words: because, caused, due to, will, forecast, predict, guarantee, definitely, "
    "certainly. Do not explain why revenue was lost, name other causes, or look ahead."
)


def facts_prompt(facts: list[Fact]) -> str:
    rows = [{"id": f.id, "value": display_value(f), "meaning": f.note, "estimate": f.estimate} for f in facts]
    return "Facts:\n" + json.dumps(rows, separators=(",", ":")) + "\n\nWrite the explanation now."


def anthropic_completer(
    model: str,
    api_key: str | None = None,
    timeout: float = 60.0,
    user_agent: str | None = None,
    max_wait: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Completer:
    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY is not set")

    def complete(system: str, user: str) -> str:
        payload = json.dumps(
            {
                "model": model,
                "max_tokens": 1000,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            }
        ).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=payload,
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
                "user-agent": user_agent or DEFAULT_USER_AGENT,
            },
        )
        body = _post_with_retry(req, timeout, max_wait, sleep)
        return "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")

    return complete


class ModelHTTPError(OSError):
    """The provider answered with an HTTP error. Carries the status and, for rate limits, the wait."""

    def __init__(self, status: int, detail: str, retry_after: float | None = None) -> None:
        self.status, self.detail, self.retry_after = status, detail, retry_after
        wait = f" (the provider asks to retry in {retry_after:.0f}s)" if retry_after is not None else ""
        super().__init__(f"HTTP {status} from the model provider: {detail}{wait}")


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
_UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}


def _retry_after(header: str | None, body: str) -> float | None:
    """Seconds to wait before retrying: the Retry-After header, else 'try again in 1m3.5s' in the body."""
    if header:
        try:
            return float(header)
        except ValueError:
            pass
    found = re.search(r"try again in ([0-9.hms]+)", body)
    if not found:
        return None
    parts = _DURATION.findall(found.group(1))
    return sum(float(n) * _UNITS[u] for n, u in parts) if parts else None


def _post(req: urllib.request.Request, timeout: float) -> dict:
    """Send a request and parse the JSON reply; an HTTP error becomes a ModelHTTPError."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", "replace") if err.fp else ""
        header = err.headers.get("Retry-After") if err.headers else None
        detail = re.sub(r"org_[A-Za-z0-9]+", "org_...", body)[:300]  # keep ids out of messages
        raise ModelHTTPError(err.code, detail, _retry_after(header, body)) from None


def _post_with_retry(
    req: urllib.request.Request, timeout: float, max_wait: float, sleep: Callable[[float], None]
) -> dict:
    """Like _post, but waits out a short rate limit (429) once instead of failing straight away."""
    try:
        return _post(req, timeout)
    except ModelHTTPError as err:
        if err.status == 429 and err.retry_after is not None and err.retry_after <= max_wait:
            sleep(err.retry_after + 0.5)
            return _post(req, timeout)
        raise


LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def openai_compatible_completer(
    model: str,
    base_url: str,
    api_key: str,
    timeout: float = 90.0,
    max_tokens: int = 2500,
    reasoning_effort: str | None = None,
    user_agent: str | None = None,
    max_wait: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Completer:
    """Chat-completions client for any OpenAI-compatible host (Groq, OpenRouter, vLLM, Ollama, ...).

    Reasoning models spend part of ``max_tokens`` on hidden reasoning, hence a limit well above the
    text we need. A short rate limit (429 asking for <= ``max_wait`` seconds) is waited out once.
    ``reasoning_effort`` ("low" | "medium" | "high") is sent only when set, because not every host
    accepts it. The key goes in the Authorization header only, and plain http is allowed only for
    a local server, so a key is never sent in the clear over a network.
    """
    parsed = urlparse(base_url)
    if parsed.scheme == "https" or parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTS:
        pass
    else:
        raise ValueError("ATLAS_LLM_BASE_URL must be https (http is allowed only for localhost)")
    url = base_url.rstrip("/") + "/chat/completions"

    def complete(system: str, user: str) -> str:
        payload: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": user_agent or DEFAULT_USER_AGENT,
            },
        )
        body = _post_with_retry(req, timeout, max_wait, sleep)
        try:
            text = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ValueError("unexpected reply shape from the model provider") from None
        if not text or not text.strip():
            raise ValueError("the model returned no text (a reasoning model may have run out of tokens)")
        return text

    return complete


def completer_from_env(model: str, env: Mapping[str, str] | None = None) -> Completer:
    """Pick the provider from the environment. Keys are read from the environment only.

    ATLAS_LLM_BASE_URL set  -> OpenAI-compatible host; key in ATLAS_LLM_API_KEY;
                               optional ATLAS_LLM_REASONING_EFFORT.
    otherwise               -> Anthropic; key in ANTHROPIC_API_KEY.
    ATLAS_LLM_USER_AGENT overrides the User-Agent header for either.
    """
    env = os.environ if env is None else env
    base = env.get("ATLAS_LLM_BASE_URL")
    if base:
        key = env.get("ATLAS_LLM_API_KEY")
        if not key:
            raise ValueError("ATLAS_LLM_API_KEY is not set (needed with ATLAS_LLM_BASE_URL)")
        return openai_compatible_completer(
            model,
            base,
            key,
            reasoning_effort=env.get("ATLAS_LLM_REASONING_EFFORT") or None,
            user_agent=env.get("ATLAS_LLM_USER_AGENT") or None,
        )
    key = env.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError(
            "no model key found: set ANTHROPIC_API_KEY, or ATLAS_LLM_BASE_URL and ATLAS_LLM_API_KEY"
        )
    return anthropic_completer(model, key, user_agent=env.get("ATLAS_LLM_USER_AGENT") or None)


def _retry_prompt(base: str, previous: str, problems: list[str]) -> str:
    listed = "\n".join(f"- {p}" for p in problems[:8])
    return (
        f"{base}\n\nYour previous answer was rejected for these reasons:\n{listed}\n\n"
        f"Previous answer:\n{previous}\n\nWrite a corrected version that fixes every problem."
    )


def explain(
    get: Getter,
    dataset_id: str,
    top: int = 3,
    complete: Completer | None = None,
    attempts: int = 2,
) -> Explanation:
    """Explain a dataset. With a completer, try the language model (one retry with feedback) and
    fall back to the template on any failure; the result says which writer produced it."""
    facts, keys = collect_facts(get, dataset_id, top)
    reason: str | None = None
    rejected: list[list[str]] = []
    outputs: list[str] = []
    if complete is not None:
        base = facts_prompt(facts)
        prompt = base
        for attempt in range(1, attempts + 1):
            try:
                text = complete(SYSTEM, prompt)
            except (OSError, ValueError, KeyError) as err:
                reason = f"model call failed ({type(err).__name__}: {str(err)[:300]}); template used"
                break
            text = text.replace("\u2011", "-")  # models like non-breaking hyphens; keep plain text
            lines = [ln.strip().lstrip("-*\u2022 ").strip() for ln in text.splitlines() if ln.strip()]
            sentences = [parse_cites(ln) for ln in lines]
            problems = verify(sentences, facts)
            if not problems:
                return Explanation(sentences, facts, "llm", attempts=attempt, attempt_problems=rejected,
                                   attempt_outputs=outputs)
            rejected.append(list(problems))
            outputs.append(text)
            reason = (
                f"model output rejected after {attempt} attempt(s): "
                + "; ".join(problems[:3]) + "; template used"
            )
            prompt = _retry_prompt(base, text, problems)
    sentences = template_sentences(facts, keys)
    own_problems = verify(sentences, facts)
    if own_problems:
        raise AssertionError(f"template explanation failed verification: {own_problems}")
    return Explanation(sentences, facts, "template", reason, attempt_problems=rejected, attempt_outputs=outputs)
