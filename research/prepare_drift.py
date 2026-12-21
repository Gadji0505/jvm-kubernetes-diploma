"""Build matched, standalone RQ3 schedules without contacting Kubernetes."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

from jvm_optimizer.campaign_schedule import CampaignArm, parse_plan
from jvm_optimizer.configuration import RunConfiguration, load_configuration, parse_configuration
from jvm_optimizer.journal import canonical
from research.prepare_campaign_plan import seed_for

TEMPLATE = Path(__file__).resolve().parents[1] / "docs/evidence/axis-repeat-plan/axis-repeat-b001-bo-hybrid-joint.json"
SCALES = (0.32,) * 4 + (1.0,) * 4 + (0.32,) * 4
ORDER = ("shift", "keep", "keep", "shift")


def build() -> dict[str, bytes]:
    base = load_configuration(TEMPLATE)
    if not isinstance(base, RunConfiguration) or base.online.context_shift_threshold != 1.0:
        raise ValueError("Expected the joint online configuration with threshold 1")
    rates = [base.traffic.context(scale).arrival_rps for scale in SCALES]
    if rates != [80] * 4 + [250] * 4 + [80] * 4:
        raise ValueError("Unexpected workload schedule")
    files: dict[str, bytes] = {}
    rows = []
    for pair, first in enumerate(ORDER, 1):
        traffic = seed_for("drift", 20261221, pair, "traffic")
        search = seed_for("drift", 20261221, pair, "search")
        program = replace(base.traffic, runner=replace(base.traffic.runner, seed=traffic))
        for position, mode in enumerate((first, "keep" if first == "shift" else "shift"), 1):
            study = f"drift-p{pair:02d}-{mode}"
            session = f"{study}-b001-bo-hybrid"
            online = replace(base.online, seed=search, context_shift_threshold=1.0 if mode == "shift" else 2.0)
            config = replace(base, traffic=program, online=online).canonical_bytes
            arm = CampaignArm(session, 1, 1, "bo-hybrid", sha256(config).hexdigest(), search, traffic)
            plan = canonical(dict(schema=1, study=study, order_seed=0, scales=list(SCALES),
                                  arms=[asdict(arm)])) + b"\n"
            digest = sha256(plan).hexdigest()
            parse_plan(plan, digest, session).validate_config(parse_configuration(config))
            files[f"{study}/plan.json"] = plan
            files[f"{study}/plan.sha256"] = (digest + "\n").encode("ascii")
            files[f"{study}/{session}.json"] = config + b"\n"
            rows.append(dict(pair=pair, position=position, mode=mode, study=study,
                             session=session, plan_sha256=digest))
    files["pairs.json"] = canonical(dict(schema=1, campaigns=rows)) + b"\n"
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    files = build()
    target.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        path = target / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    print(sha256(files["pairs.json"]).hexdigest())


if __name__ == "__main__":
    main()
