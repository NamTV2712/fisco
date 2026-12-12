"""Durable, run-wide provider accounting for product qualification."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from typing import Any

from src.evaluation.qualification_receipts import sha256_bytes


class InferenceUnavailable(RuntimeError):
    """A known pre-transport stop, or an unresolved provider attempt."""


class RateLimited(RuntimeError):
    """The provider explicitly rejected the request before inference."""


@dataclass(frozen=True)
class ModelBudget:
    model: str
    input_usd_per_million: Decimal
    output_usd_per_million: Decimal
    max_output_tokens: int = 2048
    max_input_tokens: int = 65_536

    def cost_micros(self, prompt: int, completion: int) -> int:
        cost = self.input_usd_per_million * prompt + self.output_usd_per_million * completion
        return int(cost.to_integral_value(rounding=ROUND_CEILING))


@dataclass(frozen=True)
class CompletionRequest:
    role: str
    model: str
    system: str
    user: str
    max_output_tokens: int
    json_object: bool


@dataclass(frozen=True)
class Completion:
    content: str
    prompt_tokens: int
    completion_tokens: int


class SharedProviderBudget:
    def __init__(
        self, path: Path, *, mode: str, cap_usd: Decimal, profiles: dict[str, ModelBudget],
        transport: Callable[[CompletionRequest], Completion] | None = None,
    ):
        if mode not in {"offline", "fake", "hosted"} or (mode == "offline") != (transport is None):
            raise ValueError("invalid provider mode or transport")
        micros = cap_usd * 1_000_000
        if (not cap_usd.is_finite() or cap_usd < 0 or micros != micros.to_integral_value()
                or mode == "offline" and cap_usd != 0):
            raise ValueError("provider cap must be a nonnegative USD value at microdollar precision")
        for name, profile in profiles.items():
            if (not profile.model or not profile.input_usd_per_million.is_finite()
                    or not profile.output_usd_per_million.is_finite()
                    or min(profile.input_usd_per_million, profile.output_usd_per_million) < 0
                    or min(profile.max_input_tokens, profile.max_output_tokens) <= 0
                    or mode == "hosted" and min(profile.input_usd_per_million, profile.output_usd_per_million) == 0):
                raise ValueError(f"invalid configured maximum or rate for {name}")
        self.path, self.mode, self.cap_micros, self.profiles = path, mode, int(micros), profiles
        self.transport = transport
        config = json.dumps(
            {"cap_micros": self.cap_micros, "mode": mode, "profiles": {k: asdict(v) for k, v in profiles.items()}},
            default=str, sort_keys=True,
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._write() as db:
            db.execute("CREATE TABLE IF NOT EXISTS configuration (id INTEGER PRIMARY KEY CHECK (id = 1), config TEXT)")
            db.execute(
                """CREATE TABLE IF NOT EXISTS requests (
                id TEXT PRIMARY KEY, role TEXT NOT NULL, state TEXT NOT NULL, maximum INTEGER NOT NULL,
                charged INTEGER NOT NULL DEFAULT 0, content TEXT, prompt INTEGER, completion INTEGER
                )""",
            )
            db.execute("CREATE TABLE IF NOT EXISTS events (key TEXT PRIMARY KEY, count INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO configuration VALUES (1, ?)", (config,))
            if db.execute("SELECT config FROM configuration WHERE id = 1").fetchone()[0] != config:
                raise ValueError("provider resume configuration differs")

    @contextmanager
    def _write(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    @staticmethod
    def _count(db: sqlite3.Connection, event: str) -> None:
        db.execute("INSERT INTO events VALUES (?, 1) ON CONFLICT(key) DO UPDATE SET count = count + 1", (event,))

    @staticmethod
    def _totals(db: sqlite3.Connection) -> tuple[int, int]:
        spent, pending = db.execute(
            """SELECT COALESCE(SUM(charged), 0),
               COALESCE(SUM(CASE WHEN state IN ('reserved', 'unknown') THEN maximum ELSE 0 END), 0)
               FROM requests""",
        ).fetchone()
        return spent, pending

    def _reserve(self, key: str, role: str, maximum: int) -> Completion | None:
        stop = None
        with self._write() as db:
            existing = db.execute(
                "SELECT state, content, prompt, completion FROM requests WHERE id = ?", (key,),
            ).fetchone()
            spent, pending = self._totals(db)
            if existing and existing[0] == "completed":
                self._count(db, "cache_hits")
                return Completion(existing[1], existing[2], existing[3])
            if existing:
                stop = "prior_rate_limit" if existing[0] == "rate_limited" else "previous_provider_attempt_unresolved"
            elif self.mode == "offline":
                self._count(db, "offline_cache_misses")
                stop = "hosted_inference_disabled"
            elif spent + pending + maximum > self.cap_micros:
                self._count(db, "rejected_before_transport")
                stop = "shared_budget_exhausted"
            else:
                db.execute("INSERT INTO requests (id, role, state, maximum) VALUES (?, ?, 'reserved', ?)",
                           (key, role, maximum))
                self._count(db, "fake_calls" if self.mode == "fake" else "hosted_calls")
        if stop == "prior_rate_limit":
            raise RateLimited(stop)
        if stop:
            raise InferenceUnavailable(stop)
        return None

    def complete(
        self, role: str, task: str, system: str, user: str, *, json_object: bool = True,
    ) -> tuple[Completion, bool]:
        profile = self.profiles[role]
        # Byte length is a conservative text token upper bound. The margin
        # covers framing and provider-side chat metadata.
        input_bound = len(system.encode("utf-8")) + len(user.encode("utf-8")) + 512
        if input_bound > profile.max_input_tokens:
            raise InferenceUnavailable("configured_request_input_limit")
        maximum = profile.cost_micros(input_bound, profile.max_output_tokens)
        request = CompletionRequest(role, profile.model, system, user, profile.max_output_tokens, json_object)
        fingerprint = sha256_bytes(json.dumps([task, asdict(request)], sort_keys=True).encode("utf-8"))
        for attempt in range(2):
            key = f"{fingerprint}:{attempt}"
            try:
                cached = self._reserve(key, role, maximum)
            except RateLimited:
                continue
            if cached is not None:
                return cached, True
            if self.transport is None:
                raise AssertionError("offline request reached transport")
            try:
                response = self.transport(request)
            except RateLimited:
                with self._write() as db:
                    db.execute("UPDATE requests SET state = 'rate_limited' WHERE id = ?", (key,))
                    self._count(db, "known_rate_limits")
                continue
            except Exception:
                with self._write() as db:
                    db.execute("UPDATE requests SET state = 'unknown' WHERE id = ?", (key,))
                raise InferenceUnavailable("provider_attempt_outcome_unknown") from None
            if (type(response.prompt_tokens) is not int or type(response.completion_tokens) is not int
                    or not 0 <= response.prompt_tokens <= input_bound
                    or not 0 <= response.completion_tokens <= profile.max_output_tokens):
                with self._write() as db:
                    db.execute("UPDATE requests SET state = 'unknown' WHERE id = ?", (key,))
                    self._count(db, "unreconciled_usage")
                raise InferenceUnavailable("provider_usage_outside_reservation")
            with self._write() as db:
                db.execute(
                    """UPDATE requests SET state = 'completed', charged = ?, content = ?, prompt = ?, completion = ?
                       WHERE id = ?""",
                    (profile.cost_micros(response.prompt_tokens, response.completion_tokens), response.content,
                     response.prompt_tokens, response.completion_tokens, key),
                )
            return response, False
        raise InferenceUnavailable("provider_rate_limit_retries_exhausted")

    def callable(self, role: str, task: str, *, on_prompt: Callable[[str], None] | None = None) -> Any:
        def call(system: str, user: str) -> str:
            if on_prompt:
                on_prompt(user)
            try:
                result, cache_hit = self.complete(role, task, system, user)
            except InferenceUnavailable as error:
                call.unavailable.append(str(error))
                call.last_usage = None
                raise
            call.last_usage = {
                "prompt_tokens": 0 if cache_hit else result.prompt_tokens,
                "completion_tokens": 0 if cache_hit else result.completion_tokens, "cache_hit": cache_hit,
            }
            return result.content

        call.model_id = self.profiles[role].model
        call.last_usage = None
        call.unavailable = []
        return call

    def report(self) -> dict[str, Any]:
        with self._write() as db:
            spent, pending = self._totals(db)
            groups = [{"role": role, "state": state, "count": count, "charged_micros": charged}
                      for role, state, count, charged in db.execute(
                          "SELECT role, state, COUNT(*), SUM(charged) FROM requests GROUP BY role, state ORDER BY role, state",
                      )]
            events = dict(db.execute("SELECT key, count FROM events"))
        return {
            "mode": self.mode, "cap_usd": str(Decimal(self.cap_micros) / 1_000_000),
            "hosted_spend_usd": str(Decimal(spent) / 1_000_000) if self.mode == "hosted" else "0",
            "charged_micros": spent, "pending_micros": pending, "hosted_calls": 0,
            "requests": groups, **events,
        }


def groq_transport(request: CompletionRequest) -> Completion:
    from groq import Groq, RateLimitError

    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise ValueError("GROQ_API_KEY is required for separately approved hosted qualification")
    arguments = {"response_format": {"type": "json_object"}} if request.json_object else {}
    with Groq(api_key=key, max_retries=0, timeout=30) as client:
        try:
            response = client.chat.completions.create(
                model=request.model, messages=[{"role": "system", "content": request.system},
                                               {"role": "user", "content": request.user}],
                max_completion_tokens=request.max_output_tokens, temperature=0, **arguments,
                **({"reasoning_effort": "low"} if request.model.startswith("openai/gpt-oss-") else {}),
            )
        except RateLimitError:
            raise RateLimited("provider HTTP 429") from None
    if response.usage is None:
        raise RuntimeError("provider response has no usage")
    return Completion(response.choices[0].message.content or "", response.usage.prompt_tokens,
                      response.usage.completion_tokens)
