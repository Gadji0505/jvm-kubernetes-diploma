"""Immutable, externally pinned trial schedules for research campaigns."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from .configuration import CampaignConfiguration, DirectRunConfiguration, execution_configuration, validate_trial_budget
from .domain import Configuration, finite, integer
from .journal import canonical, mapping
from .online import Proposal

MAX_PLAN_BYTES = 512 * 1024
METHODS = ("direct-static", "direct-random", "direct-pso", "direct-bfo", "direct-hybrid",
           "bo-random", "bo-pso", "bo-bfo", "bo-hybrid")
ABLATION_FROZEN_AXES = {
    "bo-hybrid-jvm-only": (2, 3, 4, 5),
    "bo-hybrid-resources-only": (0, 1),
    "bo-hybrid-joint": (),
}
PLAN_METHODS = (*METHODS, *ABLATION_FROZEN_AXES)


def identity(value: object, name: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", value) is None:
        raise ValueError(f"Invalid {name}")
    return value


def digest(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("Invalid SHA-256")
    return value


@dataclass(frozen=True, slots=True)
class CampaignArm:
    session: str
    block: int
    order: int
    method: str
    config_sha256: str
    search_seed: int
    traffic_seed: int

    def __post_init__(self) -> None:
        identity(self.session, "campaign session")
        integer("campaign block", self.block)
        integer("campaign order", self.order)
        if self.method not in PLAN_METHODS:
            raise ValueError("Unknown campaign method")
        digest(self.config_sha256)
        integer("search seed", self.search_seed, 0)
        integer("traffic seed", self.traffic_seed, 0)

    @classmethod
    def from_dict(cls, raw: object) -> CampaignArm:
        row = mapping(raw, "campaign arm")
        if set(row) != set(cls.__dataclass_fields__):
            raise ValueError("Invalid campaign arm fields")
        return cls(cast(str, row["session"]), cast(int, row["block"]), cast(int, row["order"]),
                   cast(str, row["method"]), cast(str, row["config_sha256"]),
                   cast(int, row["search_seed"]), cast(int, row["traffic_seed"]))


@dataclass(frozen=True, slots=True)
class BoundCampaign:
    study: str
    plan_sha256: str
    arm: CampaignArm
    scales: tuple[float, ...]
    source: bytes

    def binding(self) -> dict[str, object]:
        return {"study": self.study, "plan_sha256": self.plan_sha256, "session": self.arm.session,
                "block": self.arm.block, "order": self.arm.order, "method": self.arm.method}

    def validate_config(self, config: CampaignConfiguration) -> None:
        execution = execution_configuration(config)
        if isinstance(config, DirectRunConfiguration):
            method, seed = "direct-" + config.strategy.method, config.strategy.seed
            if config.strategy.total_trials != len(self.scales):
                raise ValueError("Direct physical budget differs from the campaign schedule")
        else:
            method, seed = "bo-" + config.online.search.method, config.online.seed
            if method == "bo-hybrid" and self.arm.method in ABLATION_FROZEN_AXES:
                self.validate_ablation_axes(config)
                method = self.arm.method
        config_sha = hashlib.sha256(config.canonical_bytes).hexdigest()
        if (self.arm.config_sha256, self.arm.method, self.arm.search_seed, self.arm.traffic_seed) != (
                config_sha, method, seed, execution.traffic.runner.seed):
            raise ValueError("Configuration, method or seed differs from the campaign arm")
        if self.arm.traffic_seed + execution.traffic.runner.max_requests >= 2**63:
            raise ValueError("Traffic request seeds do not fit the Java long parameter")
        validate_trial_budget(config, len(self.scales))
        for factor in set(self.scales):
            stages = execution.traffic.scaled(factor)
            if sum(stage.expected_arrivals for stage in stages) < execution.slo.min_started:
                raise ValueError("Campaign rate is below the minimum measurement request count")

    def validate_ablation_axes(self, config: CampaignConfiguration) -> None:
        execution = execution_configuration(config)
        limits = execution.controller.change_limits
        frozen = ABLATION_FROZEN_AXES[self.arm.method]
        region = limits.region(execution.space, execution.controller.baseline)
        if (tuple(i for i, delta in enumerate(limits.max_delta) if delta == 0) != frozen
                or tuple(i for i, axis in enumerate(region.axes) if axis.low == axis.high) != frozen):
            raise ValueError("Campaign change limits or initial search region differ from the ablation axes")

    def verify_ablation_candidate(self, config: CampaignConfiguration, candidate: Configuration) -> None:
        frozen = ABLATION_FROZEN_AXES.get(self.arm.method, ())
        if frozen:
            baseline = execution_configuration(config).controller.baseline.values()
            values = candidate.values()
            if any(values[i] != baseline[i] for i in frozen):
                raise ValueError("Candidate changed a frozen ablation axis")

    def verify_history(self, starts: Iterable[dict[str, object]], *, allow_empty: bool = False) -> None:
        expected = self.binding()
        found = False
        for event in starts:
            found = True
            if (event.get("campaign") != expected
                    or event.get("config_sha256") != self.arm.config_sha256):
                raise ValueError("Campaign binding differs from the recorded execution history")
            schedule = [] if event.get("mode") == "recover" else list(self.scales)
            if event.get("schedule") != schedule or event.get("reset_failure_budget") is not False:
                raise ValueError("Recorded execution schedule differs from the pinned campaign")
        if not found and not allow_empty:
            raise ValueError("Campaign binding is missing from the recorded execution history")

    def verify_prefix(self, config: CampaignConfiguration, proposals: Iterable[Proposal]) -> None:
        traffic = execution_configuration(config).traffic
        for ordinal, proposal in enumerate(proposals, start=1):
            if (ordinal > len(self.scales) or proposal.trial_id != ordinal or
                    proposal.context != traffic.context(self.scales[ordinal - 1])):
                raise ValueError(f"Trial {ordinal} differs from the declared campaign prefix")
            self.verify_ablation_candidate(config, proposal.configuration)


def parse_plan(content: bytes, expected_sha256: str, session: str) -> BoundCampaign:
    identity(session, "selected campaign session")
    if len(content) > MAX_PLAN_BYTES:
        raise ValueError("Campaign plan exceeds 512 KiB")
    if hashlib.sha256(content).hexdigest() != digest(expected_sha256):
        raise ValueError("Campaign plan does not match the pinned SHA-256")
    try:
        raw = mapping(json.loads(content), "campaign plan")
        # Canonical bytes reject ambiguous encodings, duplicate keys and alternative spellings.
        if canonical(raw) + b"\n" != content:
            raise ValueError("Campaign plan must use canonical UTF-8 JSON")
    except (OverflowError, RecursionError) as exc:
        raise ValueError("Campaign plan exceeds finite numeric or JSON nesting limits") from exc
    if set(raw) != {"schema", "study", "order_seed", "scales", "arms"} or type(raw["schema"]) is not int or raw["schema"] != 1:
        raise ValueError("Unsupported campaign plan schema")
    study = identity(raw["study"], "study identifier")
    integer("order seed", cast(int, raw["order_seed"]), 0)
    if not isinstance(raw["scales"], list) or not isinstance(raw["arms"], list):
        raise ValueError("Campaign plan requires scales and arms")
    factors = cast(list[object], raw["scales"])
    if not factors:
        raise ValueError("Campaign plan has no physical trials")
    try:
        for factor in factors:
            finite("campaign scale", factor, 1e-9)
        scales = tuple(float(cast(float, factor)) for factor in factors)
    except OverflowError as exc:
        raise ValueError("Campaign scale exceeds finite numeric limits") from exc
    arms = tuple(CampaignArm.from_dict(row) for row in cast(list[object], raw["arms"]))
    if not arms or len({arm.session for arm in arms}) != len(arms):
        raise ValueError("Campaign sessions must be nonempty and unique")
    blocks = sorted({arm.block for arm in arms})
    if blocks != list(range(1, len(blocks) + 1)) or [arm.block for arm in arms] != sorted(arm.block for arm in arms):
        raise ValueError("Campaign blocks must be consecutive")
    methods = {arm.method for arm in arms}
    if methods.intersection(ABLATION_FROZEN_AXES) and methods != set(ABLATION_FROZEN_AXES):
        raise ValueError("Ablation plans require the three axis modes together")
    previous_seeds: set[int] = set()
    for block in blocks:
        current = [arm for arm in arms if arm.block == block]
        ordered = sorted(methods, key=lambda method: order_key(study, cast(int, raw["order_seed"]), block, method))
        if [arm.order for arm in current] != list(range(1, len(methods) + 1)) or [arm.method for arm in current] != ordered:
            raise ValueError("Campaign block order differs from the seeded method order")
        traffic = {arm.traffic_seed for arm in current}
        search = {arm.search_seed for arm in current}
        if len(traffic) != 1 or len(search) != len(current) or traffic & search or (traffic | search) & previous_seeds:
            raise ValueError("Campaign seeds must share traffic only within a block")
        previous_seeds.update(traffic | search)
    for arm in arms:
        if arm.session == session:
            return BoundCampaign(study, expected_sha256, arm, scales, content)
    raise ValueError("Selected campaign session is absent from the schedule")


def order_key(study: str, seed: int, block: int, method: str) -> bytes:
    return hashlib.sha256(canonical([study, seed, block, method])).digest()


def load_plan(path: Path, expected_sha256: str, session: str) -> BoundCampaign:
    with path.open("rb") as source:
        return parse_plan(source.read(MAX_PLAN_BYTES + 1), expected_sha256, session)
