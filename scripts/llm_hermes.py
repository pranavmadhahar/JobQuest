"""Minimal Hermes Nous inference-proxy client and managed lifecycle.

JobQuest talks only to the local OpenAI-compatible endpoint started by the
existing Hermes Nous proxy. The proxy carries the Hermes Nous OAuth
credential; JobQuest never receives, stores, or sends an API key. The model
name is read from the existing Hermes TUI selection, not chosen by JobQuest.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib import error, request
from urllib.parse import urlparse

from .llm_calls import LLMCallUncertain

DEFAULT_PROXY_URL = "http://127.0.0.1:8645/v1"
DEFAULT_PROXY_HOST = "127.0.0.1"
DEFAULT_PROXY_PORT = 8645
DEFAULT_TIMEOUT_SECONDS = 60.0
STARTUP_TIMEOUT_SECONDS = 30.0
STOP_TIMEOUT_SECONDS = 10.0


class HermesProxyError(RuntimeError):
    """The managed Hermes proxy is unavailable or misconfigured."""


class LLMProviderError(RuntimeError):
    """The proxy rejected a request or returned a known provider failure."""


@dataclass(frozen=True)
class HermesProxyConfig:
    base_url: str = DEFAULT_PROXY_URL
    model: str = ""
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.base_url, str) or not self.base_url.strip():
            raise HermesProxyError("Hermes proxy base URL is required")
        if not self.model or not self.model.strip():
            raise HermesProxyError("Hermes proxy model is required")
        try:
            parsed = urlparse(self.base_url)
        except ValueError as exc:
            raise HermesProxyError(f"invalid Hermes proxy base URL: {exc}") from exc
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HermesProxyError("Hermes proxy base URL must be HTTP(S) with a host")
        if not isinstance(self.timeout_seconds, (int, float)) or isinstance(
            self.timeout_seconds, bool
        ) or self.timeout_seconds <= 0:
            raise HermesProxyError("Hermes proxy timeout must be positive")
        if (
            self.max_output_tokens is not None
            and (
                not isinstance(self.max_output_tokens, int)
                or isinstance(self.max_output_tokens, bool)
                or self.max_output_tokens <= 0
            )
        ):
            raise HermesProxyError("Hermes proxy max_output_tokens must be positive")


@dataclass(frozen=True)
class HermesProxyCompletion:
    content: str
    model: str
    usage: Mapping[str, int]
    cost: float | None
    cost_known: bool
    raw: Mapping[str, Any]


def _clean_error(detail: bytes | str, limit: int = 500) -> str:
    if isinstance(detail, bytes):
        detail = detail.decode("utf-8", errors="replace")
    text = " ".join(str(detail).split())
    return text[:limit] or "no response body"


def _post_json(
    payload: Mapping[str, Any],
    base_url: str,
    timeout_seconds: float,
) -> Mapping[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    http_request = request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(http_request, timeout=timeout_seconds) as response:
            raw = response.read()
    except error.HTTPError as exc:
        detail = _clean_error(exc.read())
        if 400 <= exc.code < 500:
            raise LLMProviderError(
                f"Hermes proxy returned HTTP {exc.code}: {detail}"
            ) from exc
        raise LLMCallUncertain(
            f"Hermes proxy returned HTTP {exc.code}: {detail}"
        ) from exc
    except TimeoutError as exc:
        raise LLMCallUncertain(
            "timed out waiting for the Hermes inference proxy"
        ) from exc
    except error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, TimeoutError):
            raise LLMCallUncertain(
                "timed out waiting for the Hermes inference proxy"
            ) from exc
        raise LLMProviderError(
            f"cannot reach the Hermes inference proxy at {base_url}: {reason}"
        ) from exc
    except OSError as exc:
        raise LLMProviderError(
            f"cannot reach the Hermes inference proxy at {base_url}: {exc}"
        ) from exc
    try:
        parsed = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LLMProviderError(
            "Hermes proxy returned a non-JSON response"
        ) from exc
    if not isinstance(parsed, Mapping):
        raise LLMProviderError("Hermes proxy response is not a JSON object")
    return parsed


def _extract_content(response: Mapping[str, Any]) -> str:
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMProviderError("Hermes proxy response has no choices")
    first = choices[0]
    if not isinstance(first, Mapping):
        raise LLMProviderError("Hermes proxy response has an invalid choice")
    message = first.get("message")
    if not isinstance(message, Mapping):
        raise LLMProviderError("Hermes proxy response has no message")
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, Mapping) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    raise LLMProviderError("Hermes proxy response content is not text")


def _extract_usage(response: Mapping[str, Any]) -> dict[str, int]:
    usage = response.get("usage")
    if not isinstance(usage, Mapping):
        return {}
    result: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            result[key] = value
    return result


def _extract_cost(response: Mapping[str, Any]) -> tuple[float | None, bool]:
    for container_key in ("usage", "cost"):
        container = response.get(container_key)
        if isinstance(container, Mapping) and isinstance(
            container.get("cost"), (int, float)
        ) and not isinstance(container.get("cost"), bool):
            return float(container["cost"]), True
    value = response.get("cost")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value), True
    return None, False


def _build_completion(
    response: Mapping[str, Any],
    *,
    config: HermesProxyConfig,
) -> HermesProxyCompletion:
    content = _extract_content(response)
    if not content.strip():
        raise LLMProviderError("Hermes proxy returned an empty response")
    model = response.get("model")
    if not isinstance(model, str) or not model.strip():
        model = config.model
    usage = _extract_usage(response)
    cost, cost_known = _extract_cost(response)
    return HermesProxyCompletion(
        content=content,
        model=model,
        usage=usage,
        cost=cost,
        cost_known=cost_known,
        raw=response,
    )


class HermesProxyClient:
    """Minimal OpenAI-compatible client for the local Hermes proxy."""

    def __init__(
        self,
        config: HermesProxyConfig,
        *,
        transport: Callable[[Mapping[str, Any], str, float], Mapping[str, Any]] | None = None,
    ) -> None:
        self.config = config
        self._transport = transport or _post_json

    def complete(
        self,
        prompt: str,
        *,
        stage: str,
        purpose: str,
    ) -> Mapping[str, Any]:
        if not isinstance(prompt, str) or not prompt.strip():
            raise LLMProviderError("Hermes proxy prompt is empty")
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        }
        if self.config.max_output_tokens is not None:
            payload["max_tokens"] = self.config.max_output_tokens
        response = self._transport(
            payload,
            self.config.base_url,
            self.config.timeout_seconds,
        )
        completion = _build_completion(response, config=self.config)
        return {
            "content": completion.content,
            "model": completion.model,
            "usage": dict(completion.usage),
            "cost": completion.cost,
            "cost_known": completion.cost_known,
            "stage": stage,
            "purpose": purpose,
        }


def hermes_selected_model() -> str:
    """Return the model selected by the existing Hermes TUI/configuration.

    This is a read of Hermes's selection, not an independent JobQuest model
    choice. Any non-empty value accepted by Hermes is forwarded to the proxy.
    """

    executable = shutil.which("hermes")
    if executable is None:
        raise HermesProxyError("the hermes executable is not available")
    try:
        completed = subprocess.run(
            [executable, "config", "get", "model.default"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HermesProxyError(f"cannot read the Hermes model selection: {exc}") from exc
    if completed.returncode != 0:
        detail = " ".join((completed.stderr or completed.stdout).split())[:500]
        raise HermesProxyError(
            f"cannot read the Hermes model selection" + (f": {detail}" if detail else "")
        )
    model = completed.stdout.strip()
    if not model:
        raise HermesProxyError("the Hermes model selection is empty")
    return model


def load_hermes_proxy_config(
    *,
    base_url: str | None = None,
    model: str | None = None,
) -> HermesProxyConfig:
    """Load the proxy endpoint and the existing Hermes model selection."""

    endpoint = base_url or os.environ.get(
        "JOBQUEST_HERMES_PROXY_URL", DEFAULT_PROXY_URL
    )
    selected_model = model or hermes_selected_model()
    return HermesProxyConfig(base_url=endpoint, model=selected_model)


def _parse_proxy_target(base_url: str) -> tuple[str, int]:
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HermesProxyError("managed proxy base URL must be HTTP(S) with a host")
    host = parsed.hostname
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise HermesProxyError(
            "the managed proxy must listen on a local loopback address"
        )
    try:
        port = parsed.port or DEFAULT_PROXY_PORT
    except ValueError as exc:
        raise HermesProxyError(f"invalid managed proxy port: {exc}") from exc
    if not 1 <= port <= 65535:
        raise HermesProxyError("managed proxy port is out of range")
    return host, port


def _port_is_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    probe_socket = socket.socket(family, socket.SOCK_STREAM)
    probe_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe_socket.bind((host, port))
    except OSError:
        return False
    finally:
        probe_socket.close()
    return True


def _read_log_tail(log_path: Path, limit: int = 2000) -> str:
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return " ".join(text.split())[-limit:]


def _wait_for_proxy(
    *,
    host: str,
    port: int,
    process: subprocess.Popen[str],
    log_path: Path,
    deadline: float,
) -> bool:
    health_url = f"http://{host}:{port}/health"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with request.urlopen(health_url, timeout=1.0) as response:
                payload = json.loads(response.read())
        except (OSError, ValueError):
            time.sleep(0.15)
            continue
        if isinstance(payload, Mapping) and payload.get("authenticated") is True:
            return True
        time.sleep(0.15)
    return False


def managed_hermes_proxy(
    base_url: str = DEFAULT_PROXY_URL,
    *,
    startup_timeout: float = STARTUP_TIMEOUT_SECONDS,
    stop_timeout: float = STOP_TIMEOUT_SECONDS,
) -> Any:
    """Start the Hermes Nous proxy for one JobQuest run and stop it afterwards.

    The context manager refuses to bind a port that is already occupied, so it
    never adopts or leaves an unmanaged proxy running. It terminates only the
    process it started.
    """

    from contextlib import contextmanager

    host, port = _parse_proxy_target(base_url)
    if not _port_is_free(host, port):
        raise HermesProxyError(
            f"port {port} is already in use; refusing to manage an unmanaged "
            "Hermes proxy"
        )
    executable = shutil.which("hermes")
    if executable is None:
        raise HermesProxyError("the hermes executable is not available")
    if startup_timeout <= 0 or stop_timeout <= 0:
        raise HermesProxyError("proxy timeouts must be positive")

    @contextmanager
    def _managed() -> Any:
        log_directory = tempfile.TemporaryDirectory(prefix="jobquest-hermes-proxy-")
        log_path = Path(log_directory.name) / "proxy.log"
        log_handle = open(log_path, "w", encoding="utf-8")
        process: subprocess.Popen[str] | None = None
        pgid: int | None = None
        try:
            process = subprocess.Popen(
                [
                    executable,
                    "proxy",
                    "start",
                    "--provider",
                    "nous",
                    "--host",
                    host,
                    "--port",
                    str(port),
                ],
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
            pgid = process.pid
            deadline = time.monotonic() + startup_timeout
            if not _wait_for_proxy(
                host=host,
                port=port,
                process=process,
                log_path=log_path,
                deadline=deadline,
            ):
                tail = _read_log_tail(log_path)
                raise HermesProxyError(
                    "Hermes proxy did not become healthy before the startup "
                    f"timeout" + (f": {tail}" if tail else "")
                )
            yield f"http://{host}:{port}/v1"
        finally:
            if process is not None:
                target_pgid = pgid if pgid is not None else process.pid
                try:
                    os.killpg(target_pgid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    process.wait(timeout=stop_timeout)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(target_pgid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                    try:
                        process.wait(timeout=stop_timeout)
                    except subprocess.TimeoutExpired:
                        pass
            # A proxy daemon may leave a child behind. Do not return while the
            # managed port is still bound.
            release_deadline = time.monotonic() + 5.0
            while time.monotonic() < release_deadline:
                if _port_is_free(host, port):
                    break
                time.sleep(0.05)
            if not _port_is_free(host, port):
                raise HermesProxyError(
                    f"managed Hermes proxy did not release port {port}"
                )
            log_handle.close()
            log_directory.cleanup()

    return _managed()
