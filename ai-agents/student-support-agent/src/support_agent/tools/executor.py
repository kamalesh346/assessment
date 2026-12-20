"""Run tool calls and turn the outcome into a structured result. See SPEC-06."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from typing import Any

from support_agent.messages import ToolCall
from support_agent.tools.errors import ToolError, ToolTimeout
from support_agent.tools.registry import ToolContext, ToolRegistry


@dataclass
class ToolResult:
    call_id: str
    name: str
    ok: bool
    data: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    attempts: int = 1
    latency_ms: float = 0.0
    events: list[dict[str, Any]] = field(default_factory=list)

    def content(self) -> str:
        """The JSON string sent back to the model as the tool message."""
        if self.ok:
            return json.dumps({"ok": True, "data": self.data}, ensure_ascii=False)
        return json.dumps({"ok": False, "error": self.error}, ensure_ascii=False)

    def to_trace(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.name,
            "ok": self.ok,
            "attempts": self.attempts,
            "latency_ms": round(self.latency_ms, 1),
            "data": self.data,
            "error": self.error,
            "events": self.events,
        }


class ToolExecutor:
    def __init__(
        self,
        registry: ToolRegistry,
        *,
        timeout_s: float = 5.0,
        max_retries: int = 2,
        backoff_s: Sequence[float] = (0.5, 1.0),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.registry = registry
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_s = tuple(backoff_s)
        self.sleep = sleep

    def execute(self, call: ToolCall, ctx: ToolContext) -> ToolResult:
        tool = self.registry.get(call.name)
        if tool is None:
            return ToolResult(
                call.id, call.name, ok=False,
                error={"code": "UNKNOWN_TOOL", "message": f"No tool named {call.name}",
                       "retryable": False},
                attempts=0,
            )

        args = dict(call.arguments)
        validation_error = _validate_arguments(args, tool.parameters)
        if validation_error is not None:
            return ToolResult(
                call.id, call.name, ok=False,
                error={"code": "INVALID_ARGUMENTS", "message": validation_error,
                       "retryable": False},
                attempts=0,
            )

        started = time.perf_counter()
        events: list[dict[str, Any]] = []
        attempts = 0
        for attempt in range(1 + self.max_retries):
            attempts += 1
            try:
                data = self._run_with_timeout(tool.handler, ctx, args)
                return ToolResult(
                    call.id, call.name, ok=True, data=data,
                    attempts=attempts,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    events=events,
                )
            except ToolError as exc:
                if exc.retryable and attempt < self.max_retries:
                    delay = (
                        self.backoff_s[min(attempt, len(self.backoff_s) - 1)]
                        if self.backoff_s
                        else 0.0
                    )
                    events.append({"type": "retry", "attempt": attempts, "delay_s": delay,
                                   "error": exc.code})
                    self.sleep(delay)
                    continue
                if exc.retryable:
                    return ToolResult(
                        call.id, call.name, ok=False,
                        error={
                            "code": "TOOL_UNAVAILABLE",
                            "message": str(exc),
                            "retryable": False,
                            "fallback": (
                                f"The {call.name} service is currently unavailable. "
                                "Apologize to the student, explain that you cannot check this "
                                "right now, and offer to raise a support ticket or try again later."
                            ),
                        },
                        attempts=attempts,
                        latency_ms=(time.perf_counter() - started) * 1000,
                        events=events,
                    )
                return ToolResult(
                    call.id, call.name, ok=False,
                    error={"code": exc.code, "message": str(exc), "retryable": False},
                    attempts=attempts,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    events=events,
                )
            except Exception as exc:
                events.append({"type": "exception", "exception": type(exc).__name__})
                return ToolResult(
                    call.id, call.name, ok=False,
                    error={
                        "code": "INTERNAL_ERROR",
                        "message": f"Tool {call.name} failed unexpectedly.",
                        "retryable": False,
                    },
                    attempts=attempts,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    events=events,
                )

        raise AssertionError("unreachable")

    def _run_with_timeout(
        self, handler: Any, ctx: ToolContext, args: dict[str, Any]
    ) -> dict[str, Any]:
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(handler, ctx, args)
        try:
            return future.result(timeout=self.timeout_s)
        except FuturesTimeoutError as exc:
            raise ToolTimeout(f"Tool timed out after {self.timeout_s}s") from exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def _validate_arguments(arguments: dict[str, Any], schema: dict[str, Any]) -> str | None:
    for required in schema.get("required", []):
        if required not in arguments:
            return f"Missing required argument '{required}'"
    properties = schema.get("properties", {})
    for field_name, value in arguments.items():
        prop = properties.get(field_name)
        if not isinstance(prop, dict):
            continue
        expected_type = prop.get("type")
        if isinstance(expected_type, str) and not _matches_type(value, expected_type):
            return f"Argument '{field_name}' must be of type {expected_type}"
        if "enum" in prop and value not in prop["enum"]:
            return f"Argument '{field_name}' must be one of {prop['enum']}"
        if "minimum" in prop and value < prop["minimum"]:
            return f"Argument '{field_name}' must be >= {prop['minimum']}"
        if "maximum" in prop and value > prop["maximum"]:
            return f"Argument '{field_name}' must be <= {prop['maximum']}"
    return None
