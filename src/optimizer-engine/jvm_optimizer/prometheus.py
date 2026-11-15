"""Typed Prometheus instant/range API with finite data and bounded retry policy."""
from __future__ import annotations

import asyncio
import json
import math
from dataclasses import dataclass
from typing import Literal, cast
from urllib.parse import urlsplit

import aiohttp

from .domain import finite, integer
from .journal import mapping


def timestamp_milliseconds(seconds: float) -> int:
    """Match Prometheus numeric UTC parsing for nonnegative epoch timestamps."""
    fraction, whole = math.modf(seconds)
    return int(whole) * 1000 + math.floor(fraction * 1000 + 0.5)


def range_grid(start: float, end: float, step: float) -> tuple[int, int, int]:
    """Return first evaluation, interval, and inclusive point count."""
    first, last = timestamp_milliseconds(start), timestamp_milliseconds(end)
    interval = int(step * 1_000_000_000) // 1_000_000
    if interval < 1 or last < first:
        raise ValueError("Invalid Prometheus millisecond range grid")
    return first, interval, (last - first) // interval + 1


class PrometheusError(RuntimeError):
    """Query transport, API or data contract failure; never a numeric zero."""


class PrometheusDataError(PrometheusError):
    """An incomplete, nonfinite or unsupported result cannot train the model."""


@dataclass(frozen=True, slots=True)
class Sample:
    timestamp: float
    value: float


@dataclass(frozen=True, slots=True)
class Series:
    labels: tuple[tuple[str, str], ...]
    samples: tuple[Sample, ...]

    def label(self, name: str) -> str | None:
        return dict(self.labels).get(name)


@dataclass(frozen=True, slots=True)
class QueryResult:
    kind: Literal["vector", "matrix"]
    series: tuple[Series, ...]
    warnings: tuple[str, ...]
    infos: tuple[str, ...]


def _string_list(value: object, name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise PrometheusDataError(f"{name} must be an array")
    entries = cast(list[object], value)
    if not all(isinstance(entry, str) for entry in entries):
        raise PrometheusDataError(f"{name} must contain strings")
    return tuple(cast(list[str], entries))


def _sample(value: object) -> Sample:
    if not isinstance(value, list):
        raise PrometheusDataError("Each Prometheus sample requires timestamp and string value")
    pair = cast(list[object], value)
    if len(pair) != 2:
        raise PrometheusDataError("Each Prometheus sample requires timestamp and string value")
    finite("sample timestamp", pair[0])
    if not isinstance(pair[0], (float, int)) or not isinstance(pair[1], str):
        raise PrometheusDataError("Prometheus sample types do not match the API contract")
    number = float(pair[1])
    finite("sample value", number, -math.inf)
    return Sample(float(pair[0]), number)


def parse_result(payload: object, expected: Literal["vector", "matrix"],
                 reject_warnings: bool = True) -> QueryResult:
    try:
        envelope = mapping(payload, "Prometheus response")
        if envelope.get("status") != "success":
            raise PrometheusError(f"Prometheus API error type: {envelope.get('errorType', 'unknown')}")
        warnings = _string_list(envelope.get("warnings", []), "warnings")
        infos = _string_list(envelope.get("infos", []), "infos")
        if warnings and reject_warnings:
            raise PrometheusDataError("Prometheus returned warnings; partial results are rejected")
        data = mapping(envelope.get("data"), "Prometheus data")
        if data.get("resultType") != expected or not isinstance(data.get("result"), list):
            raise PrometheusDataError(f"Expected a {expected} result")
        parsed: list[Series] = []
        identities: set[tuple[tuple[str, str], ...]] = set()
        for value in cast(list[object], data["result"]):
            entry = mapping(value, "series")
            if "histogram" in entry or "histograms" in entry:
                raise PrometheusDataError("Native histograms require an explicit query projection to float samples")
            labels_raw = mapping(entry.get("metric"), "labels")
            if not all(isinstance(v, str) for v in labels_raw.values()):
                raise PrometheusDataError("Prometheus labels must be strings")
            labels = tuple(sorted(cast(dict[str, str], labels_raw).items()))
            if labels in identities:
                raise PrometheusDataError("Duplicate series labels")
            identities.add(labels)
            if expected == "vector":
                samples = (_sample(entry.get("value")),)
            else:
                raw = entry.get("values")
                if not isinstance(raw, list):
                    raise PrometheusDataError("Matrix series requires values array")
                samples = tuple(_sample(s) for s in cast(list[object], raw))
            if any(a.timestamp >= b.timestamp for a, b in zip(samples, samples[1:])):
                raise PrometheusDataError("Series timestamps must strictly increase")
            parsed.append(Series(labels, samples))
        return QueryResult(expected, tuple(parsed), warnings, infos)
    except (ValueError, TypeError, OverflowError) as exc:
        raise PrometheusDataError(f"Invalid Prometheus data: {exc}") from exc


@dataclass(frozen=True, slots=True)
class ClientOptions:
    request_timeout_s: float = 5.0
    total_timeout_s: float = 15.0
    attempts: int = 3
    backoff_s: float = 0.2
    max_response_bytes: int = 16777216
    max_range_steps: int = 100000
    reject_warnings: bool = True

    def __post_init__(self) -> None:
        for name in ("request_timeout_s", "total_timeout_s"):
            finite(name, getattr(self, name), 1e-9)
        finite("backoff_s", self.backoff_s)
        for name in ("attempts", "max_response_bytes", "max_range_steps"):
            integer(name, getattr(self, name))


class PrometheusClient:
    def __init__(self, base_url: str, options: ClientOptions = ClientOptions(), token: str | None = None) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Prometheus base URL must be HTTP(S) without credentials/query/fragment")
        if token is not None and (not token.strip() or "\n" in token or "\r" in token):
            raise ValueError("Bearer token must be nonempty and cannot contain line breaks")
        self.base_url, self.options, self._token = base_url.rstrip("/"), options, token
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> PrometheusClient:
        if self._session is not None:
            raise RuntimeError("Prometheus client context already opened")
        headers = {"Authorization": "Bearer " + self._token} if self._token else {}
        self._session = aiohttp.ClientSession(headers=headers, trust_env=False,
                                             timeout=aiohttp.ClientTimeout(total=self.options.request_timeout_s, ceil_threshold=math.inf))
        return self

    async def __aexit__(self, *_exception: object) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def query(self, expression: str, at: float | None = None) -> QueryResult:
        params = self._params(expression)
        if at is not None:
            finite("evaluation timestamp", at)
            params["time"] = str(at)
        return await self._request("query", params, "vector")

    async def query_range(self, expression: str, start: float, end: float, step_s: float) -> QueryResult:
        for name, number in (("start", start), ("end", end)):
            finite(name, number)
        finite("step", step_s, 1e-9)
        if end <= start or range_grid(start, end, step_s)[2] > self.options.max_range_steps:
            raise ValueError("Range window or resolution exceeds the allowed query budget")
        params = self._params(expression)
        params.update({"start": str(start), "end": str(end), "step": str(step_s)})
        return await self._request("query_range", params, "matrix")

    def _params(self, expression: str) -> dict[str, str]:
        if not expression.strip():
            raise ValueError("A PromQL expression is required")
        return {"query": expression, "timeout": str(max(1, math.ceil(self.options.request_timeout_s))) + "s"}

    async def _request(self, endpoint: str, params: dict[str, str],
                       expected: Literal["vector", "matrix"]) -> QueryResult:
        session = self._session
        if session is None:
            raise RuntimeError("PrometheusClient must be used in async with")
        try:
            async with asyncio.timeout(self.options.total_timeout_s):
                last_reason = "no attempt"
                for attempt in range(self.options.attempts):
                    delay = self.options.backoff_s * 2 ** attempt
                    try:
                        async with session.get(self.base_url + "/api/v1/" + endpoint,
                                               params=params, allow_redirects=False) as response:
                            if response.status in (429, 500, 502, 503, 504):
                                last_reason = "transient HTTP " + str(response.status)
                                retry_after = response.headers.get("Retry-After")
                                if retry_after is not None:
                                    try:
                                        parsed_delay = float(retry_after)
                                        finite("Retry-After", parsed_delay)
                                        delay = max(delay, parsed_delay)
                                    except ValueError:
                                        delay = self.options.backoff_s * 2 ** attempt
                            elif response.status < 200 or response.status >= 300:
                                raise PrometheusError("Prometheus query rejected with HTTP " + str(response.status))
                            else:
                                content = bytearray()
                                async for chunk in response.content.iter_chunked(16384):
                                    content.extend(chunk)
                                    if len(content) > self.options.max_response_bytes:
                                        raise PrometheusDataError("Prometheus response exceeds the configured byte limit")
                                try:
                                    payload: object = json.loads(content)
                                except (ValueError, UnicodeDecodeError) as exc:
                                    raise PrometheusDataError("Prometheus did not return valid JSON") from exc
                                return parse_result(payload, expected, self.options.reject_warnings)
                    except (aiohttp.ClientError, OSError, TimeoutError):
                        # Do not include URL credentials, auth headers or server bodies in errors.
                        last_reason = "transport unavailable or timed out"
                    if attempt + 1 < self.options.attempts:
                        await asyncio.sleep(delay)
                raise PrometheusError(f"Prometheus unavailable after {self.options.attempts} attempts: {last_reason}")
        except TimeoutError as exc:
            raise PrometheusError("Prometheus query exceeded the total retry deadline") from exc
