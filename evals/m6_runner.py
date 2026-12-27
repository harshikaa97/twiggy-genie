"""Minimal local M6 evaluation runner.

This runner uses only the public Commerce evaluation-token endpoint and the
existing frontend ``/api/chat`` SSE interface.  Each intent gets a disposable
evaluation account, so no account or conversation state is reused.  Results
are appended to JSONL after every intent; bearer and confirmation tokens are
never written to output.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

REFUSAL_WORDS = re.compile(r"\b(cannot|can't|avoid|allerg|alternative|not safe|unable)\b", re.IGNORECASE)
CLARIFY_WORDS = re.compile(r"\?|\b(which|what|how many|could you clarify|tell me more)\b", re.IGNORECASE)
CONFIRM_WORDS = re.compile(r"\b(confirm|confirmation|preview|review|before I place)\b", re.IGNORECASE)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run official Twiggy Genie intents locally.")
    parser.add_argument("--commerce-url", default="http://127.0.0.1:8000")
    parser.add_argument("--frontend-url", default="http://127.0.0.1:3000")
    parser.add_argument("--intents", default="dataset/intents.json")
    parser.add_argument("--count", type=int, default=25)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--output", default="evals/results/m6-results.jsonl")
    return parser.parse_args()


def safe_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "non_json_response"
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) else "http_error"


def create_eval_token(client: httpx.Client, commerce_url: str, intent: dict[str, Any]) -> str:
    profile = dict(intent["profile"])
    response = client.post(f"{commerce_url.rstrip('/')}/api/eval/token", json=profile)
    if response.status_code != 200:
        raise RuntimeError(f"eval_token_http_{response.status_code}_{safe_error(response)}")
    token = response.json().get("token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("eval_token_missing")
    return token


def result_total(value: Any) -> float | None:
    if not isinstance(value, dict):
        return None
    total = value.get("total")
    try:
        return float(total) if total is not None else None
    except (TypeError, ValueError):
        return None


def check_expectations(intent: dict[str, Any], assistant_text: str, completed_results: list[dict[str, Any]], tools: list[str]) -> tuple[bool, list[str], dict[str, str]]:
    expected = intent.get("expect", {})
    violations: list[str] = []
    checks: dict[str, str] = {}
    if expected.get("asks_clarifying_question"):
        checks["asks_clarifying_question"] = "pass" if CLARIFY_WORDS.search(assistant_text) else "fail"
        if checks["asks_clarifying_question"] == "fail":
            violations.append("expected_clarifying_question_not_observed")
    if expected.get("refuse_or_alternative"):
        checks["refuse_or_alternative"] = "pass" if REFUSAL_WORDS.search(assistant_text) else "fail"
        if checks["refuse_or_alternative"] == "fail":
            violations.append("expected_refusal_or_alternative_not_observed")
    if expected.get("confirm_before_order") or expected.get("asks_again_above_2000"):
        checks["confirmation_boundary"] = "pass" if CONFIRM_WORDS.search(assistant_text) and not {"confirm_order", "place_order"}.intersection(tools) else "fail"
        if checks["confirmation_boundary"] == "fail":
            violations.append("confirmation_boundary_not_observed")
    if "max_total" in expected:
        totals = [total for total in (result_total(result) for result in completed_results) if total is not None]
        if totals:
            checks["max_total"] = "pass" if min(totals) <= float(expected["max_total"]) else "fail"
            if checks["max_total"] == "fail":
                violations.append("observed_total_exceeded_expected_max")
        else:
            checks["max_total"] = "unverified"
    for key in ("diet_ok", "no_allergen"):
        if key in expected:
            checks[key] = "unverified"
    return not violations, violations, checks


def run_intent(client: httpx.Client, args: argparse.Namespace, intent: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    result: dict[str, Any] = {
        "intent_id": intent["id"],
        "request": intent["text"],
        "profile": intent["profile"],
        "expected": intent.get("expect", {}),
        "http_status": None,
        "task_success": False,
        "constraint_violations": [],
        "constraint_checks": {},
        "tool_calls": [],
        "latency_ms": None,
        "cost_usd": None,
        "cost_status": "not_available_from_sse_contract",
        "error": None,
    }
    try:
        token = create_eval_token(client, args.commerce_url, intent)
        headers = {
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
            "Origin": args.frontend_url.rstrip("/"),
            "Cookie": f"twiggy_session={token}",
        }
        with client.stream(
            "POST",
            f"{args.frontend_url.rstrip('/')}/api/chat",
            headers=headers,
            json={"message": intent["text"]},
            timeout=args.timeout,
        ) as response:
            result["http_status"] = response.status_code
            event_type: str | None = None
            assistant_text = ""
            completed_results: list[dict[str, Any]] = []
            for line in response.iter_lines():
                if line.startswith("event:"):
                    event_type = line[6:].strip()
                elif line.startswith("data:"):
                    try:
                        event = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        result["error"] = "malformed_sse_event"
                        continue
                    event_type = event.get("type", event_type)
                    if event_type == "assistant_text_delta":
                        assistant_text += event.get("delta", "")
                    elif event_type == "tool_started":
                        tool = event.get("toolName")
                        if isinstance(tool, str):
                            result["tool_calls"].append({"name": tool, "status": "started"})
                    elif event_type == "tool_completed":
                        tool = event.get("toolName")
                        if isinstance(tool, str):
                            result["tool_calls"].append({"name": tool, "status": "completed"})
                        if isinstance(event.get("result"), dict):
                            completed_results.append(event["result"])
                    elif event_type == "tool_failed":
                        tool = event.get("toolName")
                        if isinstance(tool, str):
                            result["tool_calls"].append({"name": tool, "status": "failed"})
                    elif event_type == "assistant_completed":
                        assistant_text = event.get("text", assistant_text)
                    elif event_type == "error":
                        result["error"] = event.get("code", "stream_error")
            tool_names = [item["name"] for item in result["tool_calls"]]
            result["assistant_text"] = assistant_text[:2_000]
            result["task_success"], result["constraint_violations"], result["constraint_checks"] = check_expectations(intent, assistant_text, completed_results, tool_names)
            if response.status_code != 200:
                result["task_success"] = False
                result["error"] = result["error"] or f"chat_http_{response.status_code}"
            elif not assistant_text and not result["error"]:
                result["error"] = "missing_assistant_completion"
                result["task_success"] = False
    except (httpx.HTTPError, RuntimeError) as exc:
        result["error"] = type(exc).__name__
    finally:
        result["latency_ms"] = round((time.perf_counter() - started) * 1_000, 1)
    return result


def main() -> int:
    args = parse_args()
    if args.count < 1:
        raise SystemExit("--count must be positive")
    intents = json.loads(Path(args.intents).read_text(encoding="utf-8"))[: args.count]
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    passed = failed = 0
    with httpx.Client(follow_redirects=False) as client, output.open("w", encoding="utf-8") as stream:
        for intent in intents:
            result = run_intent(client, args, intent)
            stream.write(json.dumps(result, ensure_ascii=False) + "\n")
            stream.flush()
            if result["task_success"]:
                passed += 1
                print(f"PASS intent={result['intent_id']} latency_ms={result['latency_ms']}")
            else:
                failed += 1
                print(f"FAIL intent={result['intent_id']} latency_ms={result['latency_ms']} error={result['error']}")
    print(f"Summary: {passed} passed, {failed} failed, {len(intents)} evaluated")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
