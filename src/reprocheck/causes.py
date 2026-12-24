"""Name the likely sources of nondeterminism behind an observed artifact drift.

Every cause carries a confidence that says how it was established:

``observed``  a controlled experiment reproduced the difference (attribution runs);
``likely``    the differing bytes themselves look like the cause (a timestamp, a
              random identifier, a build path);
``possible``  the project or profile is known for this source, but nothing observed
              in this experiment points to it.

Nothing here normalizes equality: it only explains differences already proven by
hashes, and it never claims a cause it did not see.
"""

from __future__ import annotations

import re
from typing import Any, Final, Iterable, cast

from .models import Ecosystem, JSONValue

TIMESTAMP: Final[re.Pattern[str]] = re.compile(
    r"\b(?:19|20)\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?"
    r"|\b\d{2}:\d{2}:\d{2}\b"
    r"|\b1[5-9]\d{8}\b|\b1[5-9]\d{11}\b|\b1[5-9]\d{17}\b"
    r"|\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b"
    r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) {1,2}\d{1,2} (?:19|20)\d{2}\b"
)
RANDOM_VALUE: Final[re.Pattern[str]] = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\b[0-9a-f]{16,}\b",
    re.IGNORECASE,
)
BUILD_PATH: Final[re.Pattern[str]] = re.compile(
    r"/workspace[\w./-]*|/tmp/[\w./-]+|/home/[\w./-]+|/Users/[\w./-]+|[A-Za-z]:\\[\w.\\-]+"
)

_FACTOR_TITLES: Final[dict[str, tuple[str, str]]] = {
    "tz": ("Time zone", "Output depends on the local time zone; build in UTC (TZ=UTC)."),
    "locale": (
        "Locale",
        "Output depends on the locale; set LC_ALL=C.UTF-8 (or C) for the build.",
    ),
    "hostname": (
        "Host name",
        "Output records the machine name; stop embedding the hostname.",
    ),
    "path": (
        "Build directory path",
        "Output embeds the absolute build directory; remap or strip build paths "
        "(see the ecosystem advice below).",
    ),
    "cpus": (
        "CPU count / parallelism",
        "Output depends on how many CPUs the build sees; fix the parallelism level "
        "(for example -j1) and check for order-dependent parallel output.",
    ),
    "mtime": (
        "Source file modification times",
        "Output records source file times; set SOURCE_DATE_EPOCH or the tool's "
        "reproducible-timestamp option so file times are not copied into artifacts.",
    ),
}

_ECOSYSTEM_ADVICE: Final[dict[tuple[Ecosystem, str], str]] = {
    (Ecosystem.GO, "path"): "Build with `go build -trimpath`.",
    (Ecosystem.RUST, "path"): "Pass `--remap-path-prefix=$PWD=/build` in RUSTFLAGS.",
    (Ecosystem.JAVA, "timestamp"): (
        "Set `project.build.outputTimestamp` (Maven) or disable "
        "`preserveFileTimestamps` and enable `reproducibleFileOrder` (Gradle archive tasks)."
    ),
    (Ecosystem.PYTHON, "timestamp"): "Export SOURCE_DATE_EPOCH before building wheels and sdists.",
    (Ecosystem.NODE, "timestamp"): (
        "Stop writing Date.now() or new Date() into build output; "
        "bundlers should use fixed banners."
    ),
    (Ecosystem.UNKNOWN, "timestamp"): (
        "For C and C++, avoid __DATE__ and __TIME__; set SOURCE_DATE_EPOCH where honoured."
    ),
    (Ecosystem.UNKNOWN, "path"): "Use -ffile-prefix-map=OLD=NEW for compilers that support it.",
}

_ML_NAMES: Final[tuple[str, ...]] = (
    "torch",
    "pytorch",
    "tensorflow",
    "jax",
    "jaxlib",
    "cupy",
    "cuda",
    "triton",
    "onnxruntime-gpu",
    "mxnet",
    "xgboost",
    "lightgbm",
)


def _changed_lines(diff_text: str) -> list[str]:
    lines = []
    for line in diff_text.splitlines():
        if line.startswith(("---", "+++", "@@")):
            continue
        if line.startswith(("-", "+")):
            lines.append(line[1:])
    return lines


def _evidence_texts(difference: dict[str, Any]) -> list[str]:
    """Bounded strings that actually differ between the runs for one path."""

    texts: list[str] = []
    diff = difference.get("text_diff")
    if isinstance(diff, str):
        texts.extend(_changed_lines(diff))
    strings = difference.get("string_diff")
    if isinstance(strings, dict):
        for key in ("only_in_run_a", "only_in_run_b"):
            values = strings.get(key)
            if isinstance(values, list):
                texts.extend(str(value) for value in values)
    archive = difference.get("archive_diff")
    if isinstance(archive, dict):
        for change in archive.get("entry_changes", []) or []:
            if isinstance(change, dict) and isinstance(change.get("text_diff"), str):
                texts.extend(_changed_lines(change["text_diff"]))
    return texts


def _inferred_rules(difference: dict[str, Any]) -> set[str]:
    archive = difference.get("archive_diff")
    if not isinstance(archive, dict):
        return set()
    return {
        str(item.get("rule"))
        for item in archive.get("inferred", []) or []
        if isinstance(item, dict) and item.get("rule")
    }


def _sample(matches: Iterable[str], limit: int = 3) -> list[str]:
    seen: list[str] = []
    for match in matches:
        if match not in seen:
            seen.append(match)
        if len(seen) >= limit:
            break
    return seen


def ml_markers_in(texts: Iterable[str]) -> tuple[str, ...]:
    """Names of ML/GPU libraries mentioned in dependency manifests."""

    found: list[str] = []
    for text in texts:
        lowered = text.lower()
        for name in _ML_NAMES:
            if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", lowered) and name not in found:
                found.append(name)
    return tuple(found)


def analyze_causes(
    differences: list[JSONValue],
    *,
    ecosystem: Ecosystem = Ecosystem.UNKNOWN,
    attribution: dict[str, Any] | None = None,
    variation_factors: tuple[str, ...] = (),
    verification_network: bool = False,
    ml_markers: tuple[str, ...] = (),
    hints: tuple[str, ...] = (),
) -> list[dict[str, JSONValue]]:
    """Return causes ordered from best to weakest evidence."""

    causes: list[dict[str, JSONValue]] = []

    def add(
        identifier: str,
        title: str,
        confidence: str,
        evidence: list[str],
        advice: str,
        paths: list[str] | None = None,
    ) -> None:
        causes.append(
            {
                "id": identifier,
                "title": title,
                "confidence": confidence,
                "evidence": [cast(JSONValue, text[:200]) for text in evidence[:4]],
                "advice": advice,
                "paths": [cast(JSONValue, path) for path in (paths or [])[:6]],
            }
        )

    # 1. Controlled attribution runs are the only way to say "observed".
    control_differs = False
    if attribution:
        control = attribution.get("control")
        if isinstance(control, dict) and control.get("equal") is False:
            control_differs = True
            add(
                "inherent-nondeterminism",
                "Two identical runs already differ",
                "observed",
                ["A repeat of the baseline run did not match the first run."],
                "The output changes on its own: look for clocks, random values or unordered "
                "iteration in the build or its scripts.",
            )
        factors = attribution.get("factors")
        if isinstance(factors, dict) and not control_differs:
            for name, outcome in factors.items():
                if isinstance(outcome, dict) and outcome.get("equal") is False:
                    title, advice = _FACTOR_TITLES.get(name, (name, ""))
                    extra = _ECOSYSTEM_ADVICE.get((ecosystem, name))
                    add(
                        name,
                        title,
                        "observed",
                        [f"The output differs when only '{name}' is varied."],
                        (advice + (" " + extra if extra else "")).strip(),
                    )

    blamed = {str(cause["id"]) for cause in causes}
    if variation_factors and attribution is None:
        add(
            "environment-dependence",
            "Output changed when the environment was varied",
            "likely",
            ["The second run varied: " + ", ".join(variation_factors) + "."],
            "Rerun with --attribute to find which factor is responsible.",
        )
    elif (
        variation_factors
        and attribution
        and not control_differs
        and isinstance(attribution.get("factors"), dict)
        and attribution["factors"]
        and not blamed
    ):
        add(
            "factor-interaction",
            "No single factor reproduces the difference",
            "observed",
            ["Each factor alone matched the baseline, but all varied together did not."],
            "Several factors interact (for example path and time zone); vary them in pairs.",
        )

    # 2. The differing bytes themselves.
    timestamp_paths: list[str] = []
    timestamp_evidence: list[str] = []
    random_paths: list[str] = []
    random_evidence: list[str] = []
    path_paths: list[str] = []
    path_evidence: list[str] = []
    order_paths: list[str] = []
    for difference in differences:
        if not isinstance(difference, dict):
            continue
        name = str(difference.get("path", ""))
        texts = _evidence_texts(difference)
        rules = _inferred_rules(difference)
        found_time = [m.group(0) for text in texts for m in TIMESTAMP.finditer(text)]
        if "timestamp-only" in rules or "container-header" in rules or found_time:
            timestamp_paths.append(name)
            timestamp_evidence.extend(
                _sample(found_time) or ["Only archive entry timestamps differ."]
            )
        if difference.get("hypothesis"):
            timestamp_paths.append(name)
            timestamp_evidence.append(str(difference["hypothesis"]))
        found_random = [m.group(0) for text in texts for m in RANDOM_VALUE.finditer(text)]
        if found_random:
            random_paths.append(name)
            random_evidence.extend(_sample(found_random))
        found_paths = [m.group(0) for text in texts for m in BUILD_PATH.finditer(text)]
        if found_paths:
            path_paths.append(name)
            path_evidence.extend(_sample(found_paths))
        if "entry-order" in rules:
            order_paths.append(name)

    already = {str(cause["id"]) for cause in causes}
    if timestamp_paths and "mtime" not in already:
        extra = _ECOSYSTEM_ADVICE.get((ecosystem, "timestamp"), "")
        add(
            "timestamp",
            "Embedded timestamp or build time",
            "likely",
            _sample(timestamp_evidence, 4),
            (
                "Do not write the build time into outputs; use a fixed time such as "
                "SOURCE_DATE_EPOCH. " + extra
            ).strip(),
            sorted(set(timestamp_paths)),
        )
    if random_paths:
        add(
            "random-value",
            "Random or generated identifier",
            "likely",
            _sample(random_evidence, 4),
            "A UUID, hash or token is regenerated each run; derive it from the inputs or seed it.",
            sorted(set(random_paths)),
        )
    if path_paths and "path" not in already:
        extra = _ECOSYSTEM_ADVICE.get((ecosystem, "path"), "")
        add(
            "embedded-path",
            "Absolute build path in the output",
            "likely",
            _sample(path_evidence, 4),
            ("Paths of the build directory end up in the artifact. " + extra).strip(),
            sorted(set(path_paths)),
        )
    if order_paths:
        add(
            "file-order",
            "Archive entries stored in a different order",
            "likely",
            ["Same entries, different order."],
            "Sort archive entries (for example reproducible file order in the archive task).",
            sorted(set(order_paths)),
        )

    # 3. Sources this project is known for but that nothing observed implicates.
    if verification_network:
        add(
            "network-at-build",
            "Network access while building",
            "possible",
            ["A verification command ran with the network enabled."],
            "Pin and vendor dependencies and plugins so the build needs no network, then "
            "rerun with the network disabled.",
        )
    if ml_markers:
        add(
            "ml-nondeterminism",
            "GPU / ML framework nondeterminism",
            "possible",
            ["Dependency manifests mention: " + ", ".join(ml_markers[:5])],
            "Seed every RNG and enable the framework's deterministic mode "
            "(for PyTorch torch.use_deterministic_algorithms(True) and CUBLAS_WORKSPACE_CONFIG). "
            "ReproCheck only hints at this: it cannot observe GPU behaviour in its CPU "
            "container.",
        )
    if differences and not causes:
        add(
            "unexplained",
            "No cause could be attributed",
            "possible",
            list(hints[:3]) or ["The bytes differ but nothing recognisable was observed."],
            "Rerun with --vary all --attribute to test environment factors, then inspect "
            "the difference with `reprocheck diff --deep`.",
        )
    order = {"observed": 0, "likely": 1, "possible": 2}
    causes.sort(key=lambda cause: order.get(str(cause["confidence"]), 3))
    return causes


__all__ = [
    "BUILD_PATH",
    "RANDOM_VALUE",
    "TIMESTAMP",
    "analyze_causes",
    "ml_markers_in",
]
