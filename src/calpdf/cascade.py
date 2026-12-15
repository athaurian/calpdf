"""Profiling, planning and execution of the extraction cascade.

Cheap deterministic stages run first, and a paid model stage runs only where
the cheap path fails. Each page is profiled, its stages planned from routing
data, and every stage result is cached by content and recorded in a resumable
ledger. The contract is the extraction-cascade specification in the
ecosystem architecture record.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import pikepdf
import typer

from calpdf import errors, output
from calpdf.common import (
    atomic_write,
    locked_paths,
    validate_input_file,
    warn_about_recovery,
)
from calpdf.errors import AppError, CalpdfError, ErrorCode
from calpdf.layout import collect_layout
from calpdf.model import (
    Block,
    BlockKind,
    Document,
    Page,
    Provenance,
    SegmentOptions,
    SerializeOptions,
    Severity,
    Source,
    Stage,
    View,
    Warning,
    _document_meta,
    _outline,
    _page_boxes,
    _sha256_file,
    canonical_json_value,
    segment,
    serialize,
)
from calpdf.ocr import ocr_page
from calpdf.pagemap import page_label_map

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------


class PageClass(StrEnum):
    TEXT = "text"
    SCAN = "scan"
    MIXED = "mixed"
    FORMULA = "formula"
    TABLE = "table"
    EMPTY = "empty"


class StageName(StrEnum):
    TEXT_LAYER = "text-layer"
    OCR_LOCAL = "ocr-local"
    PARSE = "parse"
    SEGMENT_HEURISTIC = "segment-heuristic"
    SEGMENT_MODEL = "segment-model"
    FORMULA_VLM = "formula-vlm"


STAGE_ORDER: tuple[StageName, ...] = (
    StageName.TEXT_LAYER,
    StageName.OCR_LOCAL,
    StageName.PARSE,
    StageName.SEGMENT_HEURISTIC,
    StageName.SEGMENT_MODEL,
    StageName.FORMULA_VLM,
)


@dataclass(frozen=True)
class StageDescriptor:
    name: StageName
    requires: tuple[str, ...]
    produces: tuple[str, ...]
    deterministic: bool
    uses_model: bool
    cost: str

    def to_json(self) -> dict[str, Any]:
        return {
            "name": str(self.name),
            "requires": list(self.requires),
            "produces": list(self.produces),
            "deterministic": self.deterministic,
            "uses_model": self.uses_model,
            "cost": self.cost,
        }


STAGE_DESCRIPTORS: dict[StageName, StageDescriptor] = {
    StageName.TEXT_LAYER: StageDescriptor(
        StageName.TEXT_LAYER,
        ("source",),
        ("pages[].text", "pages[].spans"),
        True,
        False,
        "local",
    ),
    StageName.OCR_LOCAL: StageDescriptor(
        StageName.OCR_LOCAL,
        ("source PDF", "page range"),
        ("pages[].text",),
        False,
        False,
        "local",
    ),
    StageName.PARSE: StageDescriptor(
        StageName.PARSE,
        ("page image",),
        ("pages[].blocks",),
        False,
        True,
        "metered",
    ),
    StageName.SEGMENT_HEURISTIC: StageDescriptor(
        StageName.SEGMENT_HEURISTIC,
        ("primitives",),
        ("pages[].blocks",),
        True,
        False,
        "local",
    ),
    StageName.SEGMENT_MODEL: StageDescriptor(
        StageName.SEGMENT_MODEL,
        ("page image", "primitives"),
        ("pages[].blocks",),
        False,
        True,
        "metered",
    ),
    StageName.FORMULA_VLM: StageDescriptor(
        StageName.FORMULA_VLM,
        ("formula crops",),
        ("blocks[].text", "blocks[].formula.latex"),
        False,
        True,
        "metered",
    ),
}


# ---------------------------------------------------------------------------
# Profiling
# ---------------------------------------------------------------------------


@dataclass
class PageSignals:
    text_chars: int = 0
    replacement_ratio: float = 0.0
    text_coverage: float = 0.0
    image_coverage: float = 0.0
    image_count: int = 0
    rule_count: int = 0
    table_count: int = 0
    math_symbols: int = 0
    font_count: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "text_chars": self.text_chars,
            "replacement_ratio": self.replacement_ratio,
            "text_coverage": self.text_coverage,
            "image_coverage": self.image_coverage,
            "image_count": self.image_count,
            "rule_count": self.rule_count,
            "table_count": self.table_count,
            "math_symbols": self.math_symbols,
            "font_count": self.font_count,
        }


@dataclass
class PageProfile:
    page: int
    classes: list[PageClass]
    quality: str
    signals: PageSignals

    def to_json(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "classes": [str(item) for item in self.classes],
            "quality": self.quality,
            "signals": self.signals.to_json(),
        }


def _area(box: tuple[float, float, float, float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _entry_box(item: dict[str, Any]) -> tuple[float, float, float, float]:
    x = float(item.get("x", 0.0))
    y = float(item.get("y", 0.0))
    return (x, y, x + float(item.get("width", 0.0)), y + float(item.get("height", 0.0)))


def _math_count(text: str) -> int:
    from calpdf.model import _MATH_CHARS

    return sum(1 for char in text if char in _MATH_CHARS)


def profile_page(
    entry: dict[str, Any],
    *,
    min_text_chars: int = 100,
    max_replacement_ratio: float = 0.05,
) -> PageProfile:
    """Compute page signals and classes with deterministic rules only."""
    text = str(entry.get("text") or "")
    chars = entry.get("chars", [])
    images = entry.get("images", [])
    rules = entry.get("rules", [])
    tables = entry.get("tables", [])
    area = max(1.0, float(entry.get("width", 0.0)) * float(entry.get("height", 0.0)))

    replacement = sum(
        1
        for char in text
        if char == "\ufffd" or (ord(char) < 32 and char not in "\n\t")
    )
    text_area = sum(_area(_entry_box(char)) for char in chars)
    image_area = sum(_area(_entry_box(image)) for image in images)
    signals = PageSignals(
        text_chars=len(text),
        replacement_ratio=replacement / max(1, len(text)),
        text_coverage=min(1.0, text_area / area),
        image_coverage=min(1.0, image_area / area),
        image_count=len(images),
        rule_count=len(rules),
        table_count=len(tables),
        math_symbols=_math_count(text),
        font_count=len({str(char.get("font") or "") for char in chars}),
    )

    classes: list[PageClass] = []
    if signals.text_chars == 0 and signals.image_count == 0:
        classes.append(PageClass.EMPTY)
    else:
        if signals.image_coverage >= 0.6 and signals.text_chars < min_text_chars:
            classes.append(PageClass.SCAN)
        if signals.image_coverage >= 0.3 and signals.text_chars >= min_text_chars:
            classes.append(PageClass.MIXED)
        if signals.text_chars >= min_text_chars and signals.image_coverage < 0.3:
            classes.append(PageClass.TEXT)
        if signals.math_symbols >= 5:
            classes.append(PageClass.FORMULA)
        if signals.table_count > 0 or (
            signals.rule_count >= 4 and signals.text_coverage >= 0.2
        ):
            classes.append(PageClass.TABLE)
        if not classes:
            classes.append(PageClass.MIXED)

    if signals.text_chars == 0 and signals.image_count == 0:
        quality = "unusable"
    elif signals.replacement_ratio <= max_replacement_ratio:
        quality = "good"
    elif signals.replacement_ratio < 0.2:
        quality = "degraded"
    else:
        quality = "unusable"

    return PageProfile(
        page=int(entry.get("page", 0)),
        classes=classes,
        quality=quality,
        signals=signals,
    )


# ---------------------------------------------------------------------------
# Routing policy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoutingPolicy:
    """Routing data: class rules, tier allowances and thresholds."""

    rules: dict[str, tuple[StageName, ...]]
    tiers: dict[str, frozenset[StageName]]
    tier: str = "balanced"
    min_text_chars: int = 100
    max_replacement_ratio: float = 0.05
    price_cache_ttl_hours: int = 24
    prices: dict[str, tuple[float, float]] = field(default_factory=dict)

    @classmethod
    def default(cls) -> RoutingPolicy:
        return cls(
            rules={
                "scan": (StageName.PARSE,),
                "scan-local": (StageName.OCR_LOCAL, StageName.SEGMENT_HEURISTIC),
                "mixed": (StageName.PARSE,),
                "formula": (StageName.FORMULA_VLM,),
                "table": (StageName.SEGMENT_HEURISTIC,),
                "text": (StageName.SEGMENT_HEURISTIC,),
            },
            tiers={
                "local": frozenset(
                    {
                        StageName.TEXT_LAYER,
                        StageName.SEGMENT_HEURISTIC,
                        StageName.OCR_LOCAL,
                    }
                ),
                "balanced": frozenset(
                    {
                        StageName.TEXT_LAYER,
                        StageName.SEGMENT_HEURISTIC,
                        StageName.OCR_LOCAL,
                        StageName.PARSE,
                    }
                ),
                "cloud": frozenset(STAGE_ORDER),
            },
        )

    @classmethod
    def from_toml(cls, path: Path, *, tier: str = "balanced") -> RoutingPolicy:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        base = cls.default()
        cascade = data.get("cascade", {})
        rules = {
            name: tuple(StageName(stage) for stage in stages)
            for name, stages in cascade.get("rules", {}).items()
        }
        tiers = {
            name: frozenset(StageName(stage) for stage in stages)
            for name, stages in cascade.get("tiers", {}).items()
        }
        prices = {
            model: (float(entry.get("input", 0.0)), float(entry.get("output", 0.0)))
            for model, entry in data.get("prices", {}).items()
        }
        return cls(
            rules=rules or base.rules,
            tiers=tiers or base.tiers,
            tier=tier,
            min_text_chars=int(cascade.get("min_text_chars", base.min_text_chars)),
            max_replacement_ratio=float(
                cascade.get("max_replacement_ratio", base.max_replacement_ratio)
            ),
            price_cache_ttl_hours=int(
                cascade.get("price_cache_ttl_hours", base.price_cache_ttl_hours)
            ),
            prices=prices,
        )

    def allowed(self, stage: StageName) -> bool:
        return stage in self.tiers.get(self.tier, frozenset())


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Budget:
    max_calls: int | None = None
    max_usd: float | None = None
    max_total_output_tokens: int | None = None

    @classmethod
    def unlimited(cls) -> Budget:
        """Return a budget with no limits. Callers choose this explicitly."""
        return cls()

    @classmethod
    def from_config(cls, values: Mapping[str, object]) -> Budget:
        """Build a bounded budget from a config table.

        All three limits must be present and finite. A missing limit is a
        configuration error. There is no unlimited default here.
        """
        total = values.get("max_total_output_tokens", values.get("max_output_tokens"))
        required = {
            "max_calls": values.get("max_calls"),
            "max_usd": values.get("max_usd"),
            "max_total_output_tokens": total,
        }
        missing = [name for name, value in required.items() if value is None]
        if missing:
            raise ValueError(
                "budget config missing limits: " + ", ".join(sorted(missing))
            )
        max_calls = required["max_calls"]
        max_usd = required["max_usd"]
        if (
            not isinstance(max_calls, int)
            or isinstance(max_calls, bool)
            or max_calls < 0
            or not isinstance(total, int)
            or isinstance(total, bool)
            or total < 0
            or not isinstance(max_usd, (int, float))
            or isinstance(max_usd, bool)
            or not math.isfinite(float(max_usd))
            or max_usd < 0
        ):
            raise ValueError("budget config limits must be finite and >= 0")
        return cls(
            max_calls=max_calls,
            max_usd=float(max_usd),
            max_total_output_tokens=total,
        )


@dataclass
class BudgetState:
    budget: Budget = field(default_factory=Budget.unlimited)
    calls_used: int = 0
    usd_used: float = 0.0
    tokens_used: int = 0

    def can_spend(self, usd: float = 0.0, *, calls: int = 1, tokens: int = 0) -> bool:
        if (
            self.budget.max_calls is not None
            and self.calls_used + calls > self.budget.max_calls
        ):
            return False
        if (
            self.budget.max_usd is not None
            and self.usd_used + usd > self.budget.max_usd
        ):
            return False
        return not (
            self.budget.max_total_output_tokens is not None
            and self.tokens_used + tokens > self.budget.max_total_output_tokens
        )

    def spend(self, usd: float, *, tokens: int = 0) -> None:
        self.calls_used += 1
        self.usd_used += usd
        self.tokens_used += tokens

    def snapshot(self) -> dict[str, Any]:
        return {
            "calls_limit": self.budget.max_calls,
            "calls_used": self.calls_used,
            "usd_limit": self.budget.max_usd,
            "usd_used": self.usd_used,
            "tokens_limit": self.budget.max_total_output_tokens,
            "tokens_used": self.tokens_used,
        }


# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------


@dataclass
class LedgerEntry:
    ts: str
    run: str
    page: int
    stage: StageName
    model: str | None
    cached: bool
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: float | None
    status: str
    error: str | None
    cache_key: str | None

    def to_json(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "run": self.run,
            "page": self.page,
            "stage": str(self.stage),
            "model": self.model,
            "cached": self.cached,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost_usd": self.cost_usd,
            "status": self.status,
            "error": self.error,
            "cache_key": self.cache_key,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> LedgerEntry:
        return cls(
            ts=data["ts"],
            run=data["run"],
            page=int(data["page"]),
            stage=StageName(data["stage"]),
            model=data.get("model"),
            cached=bool(data.get("cached", False)),
            prompt_tokens=data.get("prompt_tokens"),
            completion_tokens=data.get("completion_tokens"),
            cost_usd=data.get("cost_usd"),
            status=data["status"],
            error=data.get("error"),
            cache_key=data.get("cache_key"),
        )


class Ledger:
    """Append-only JSON Lines ledger, safe under concurrent runs."""

    def __init__(self, path: Path):
        self.path = path
        self.corrupt_lines = 0

    def append(self, entry: LedgerEntry) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry.to_json(), ensure_ascii=False) + "\n"
        with locked_paths(self.path), self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def entries(self) -> list[LedgerEntry]:
        self.corrupt_lines = 0
        if not self.path.exists():
            return []
        result: list[LedgerEntry] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                result.append(LedgerEntry.from_json(json.loads(line)))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                self.corrupt_lines += 1
                continue
        return result

    def completed(self) -> set[tuple[int, StageName, str]]:
        return {
            (entry.page, entry.stage, entry.cache_key or "")
            for entry in self.entries()
            if entry.status == "ok" and entry.cache_key
        }


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


class Cache:
    """Content-addressed JSON cache. Entries never expire."""

    def __init__(self, root: Path):
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> tuple[Any | None, bool]:
        """Return (value, corrupt). A miss is (None, False)."""
        path = self._path(key)
        if not path.exists():
            return None, False
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None, True
        if not isinstance(value, dict):
            return None, True
        return value, False

    def put(self, key: str, value: Any) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        atomic_write(path, lambda temp: temp.write_text(text, encoding="utf-8"))


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def plan_stages(
    profile: PageProfile,
    policy: RoutingPolicy,
    budget: Budget,
    *,
    completed: frozenset[StageName] = frozenset(),
    primitives_exist: bool = True,
) -> list[StageName]:
    """Return the stages to run for one page, in canonical order.

    The budget argument is accepted for signature symmetry. Token and USD
    limits are charged at execution time, not during planning.
    """
    classes = set(profile.classes)
    planned: set[StageName] = set()
    for page_class in classes:
        if page_class is PageClass.SCAN:
            continue
        planned.update(policy.rules.get(str(page_class), ()))
    if PageClass.SCAN in classes:
        if policy.allowed(StageName.PARSE):
            planned.update(policy.rules.get("scan", (StageName.PARSE,)))
        else:
            planned.update(
                policy.rules.get(
                    "scan-local", (StageName.OCR_LOCAL, StageName.SEGMENT_HEURISTIC)
                )
            )
    ordered = [
        stage
        for stage in STAGE_ORDER
        if stage in planned and policy.allowed(stage) and stage not in completed
    ]
    if not ordered:
        if (
            primitives_exist
            and StageName.SEGMENT_HEURISTIC not in completed
            and policy.allowed(StageName.SEGMENT_HEURISTIC)
        ):
            return [StageName.SEGMENT_HEURISTIC]
        return []
    return ordered


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def new_run_id(prefix: str = "run") -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"{prefix}-{stamp}-{secrets.token_hex(2)}"


@dataclass
class StageOutput:
    text: str | None = None
    blocks: list[Block] | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "blocks": None
            if self.blocks is None
            else [block.to_json() for block in self.blocks],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StageOutput:
        blocks = data.get("blocks")
        return cls(
            text=data.get("text"),
            blocks=None
            if blocks is None
            else [Block.from_json(block) for block in blocks],
        )


@dataclass
class LedgerSummary:
    calls: int = 0
    cache_hits: int = 0
    cost_usd: float = 0.0
    budget: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "cache_hits": self.cache_hits,
            "cost_usd": self.cost_usd,
            "budget": self.budget,
        }


@dataclass
class CascadeResult:
    document: Document
    profiles: list[PageProfile]
    ledger: LedgerSummary
    warnings: list[Warning]


def _stage_key(
    stage: StageName, source_sha: str, page: int, entry: dict[str, Any]
) -> str:
    payload: dict[str, Any] = {
        "stage": str(stage),
        "source": source_sha,
        "page": page,
    }
    if stage is StageName.TEXT_LAYER:
        payload["text"] = str(entry.get("text") or "")
    elif stage is StageName.OCR_LOCAL:
        payload["dpi"] = 300
        payload["lang"] = "eng"
    else:
        primitives = {
            "chars": entry.get("chars", []),
            "rules": entry.get("rules", []),
            "images": entry.get("images", []),
            "tables": entry.get("tables", []),
        }
        payload["primitives"] = hashlib.sha256(
            canonical_json_value(primitives).encode("utf-8")
        ).hexdigest()
    return hashlib.sha256(canonical_json_value(payload).encode("utf-8")).hexdigest()


def default_workdir(source: Path) -> Path:
    cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return (
        cache_home / "calpdf" / "cascade" / f"{_sha256_file(source)[:16]}-{source.stem}"
    )


def run_cascade(
    source: Path,
    *,
    pages: str | None = None,
    policy: RoutingPolicy | None = None,
    budget: Budget | None = None,
    cache: Cache,
    ledger: Ledger,
    resume: bool = False,
    save_intermediates: bool = False,
    workdir: Path | None = None,
    run: str | None = None,
    dpi: int = 300,
    lang: str = "eng",
) -> CascadeResult:
    """Profile, plan and execute the cascade over *source*."""
    try:
        validate_input_file(source, label="Input PDF")
    except AppError as exc:
        raise CalpdfError(
            str(exc),
            ErrorCode.INPUT,
            {**exc.detail, "reason": "source_unreadable"},
        ) from exc
    policy = policy or RoutingPolicy.default()
    if budget is None:
        raise ValueError(
            "budget is required. Pass Budget.from_config(...) or "
            "Budget.unlimited() explicitly."
        )
    budget_state = BudgetState(budget)
    ledger.entries()
    layout = collect_layout(source, pages=pages, tables=True, max_chars=2000)
    source_sha = _sha256_file(source)
    document_id = "doc-" + source_sha[:16]
    run_id = run or new_run_id()
    workdir = workdir or default_workdir(source)
    completed = ledger.completed() if resume else set()
    summary = LedgerSummary()
    all_warnings: list[Warning] = []

    with pikepdf.open(source) as pdf:
        warn_about_recovery(pdf)
        meta = _document_meta(pdf)
        outline = _outline(pdf)
        labels = page_label_map(pdf)
        profiles: list[PageProfile] = []
        model_pages: list[Page] = []

        for entry in layout["layout"]:
            number = int(entry["page"])
            try:
                rotation = int(entry["rotation"]) % 360
                crop_box, media_box = _page_boxes(pdf.pages[number - 1], rotation)
                profile = profile_page(
                    entry,
                    min_text_chars=policy.min_text_chars,
                    max_replacement_ratio=policy.max_replacement_ratio,
                )
            except (CalpdfError, IndexError, KeyError, TypeError, ValueError) as exc:
                warning = Warning(
                    code="CASCADE_PAGE_UNREADABLE",
                    message=f"Page {number} is unreadable: {exc}",
                    severity=Severity.WARNING,
                    page=number,
                )
                try:
                    entry_rotation = int(entry.get("rotation", 0)) % 360
                except (TypeError, ValueError):
                    entry_rotation = 0
                valid_rotation = (
                    entry_rotation if entry_rotation in (0, 90, 180, 270) else 0
                )
                try:
                    entry_width = float(entry.get("width") or 0)
                except (TypeError, ValueError):
                    entry_width = 0.0
                try:
                    entry_height = float(entry.get("height") or 0)
                except (TypeError, ValueError):
                    entry_height = 0.0
                model_pages.append(
                    Page(
                        id=f"{document_id}:p{number:04d}",
                        number=number,
                        label=labels.get(number),
                        width=entry_width,
                        height=entry_height,
                        rotation=valid_rotation,  # type: ignore[arg-type]
                        crop_box=None,
                        media_box=None,
                        text="",
                        blocks=[],
                        warnings=[warning],
                    )
                )
                all_warnings.extend([warning])
                continue
            profiles.append(profile)
            page_warnings: list[Warning] = []
            page_completed = frozenset(
                stage for (page_no, stage, _key) in completed if page_no == number
            )
            primitives_exist = bool(
                entry.get("chars")
                or entry.get("rules")
                or entry.get("images")
                or entry.get("tables")
            )
            plan = plan_stages(
                profile,
                policy,
                budget_state.budget,
                primitives_exist=primitives_exist,
            )

            text = ""
            blocks: list[Block] = []
            text_provenance = Provenance(stage=Stage.TEXT_LAYER, tool="pdftotext")
            parse_refused = False

            def apply(result: StageOutput) -> None:
                nonlocal text, blocks
                if result.text is not None:
                    text = result.text
                if result.blocks is not None:
                    blocks = result.blocks
                    text = "\n\n".join(
                        block.text
                        for block in blocks
                        if block.kind not in (BlockKind.HEADER, BlockKind.FOOTER)
                    )

            def execute(
                stage: StageName,
                *,
                number: int = number,
                entry: dict[str, Any] = entry,
                page_warnings: list[Warning] = page_warnings,
                page_completed: frozenset[StageName] = page_completed,
            ) -> bool:
                nonlocal text_provenance, parse_refused
                key = _stage_key(stage, source_sha, number, entry)
                if stage in page_completed:
                    cached, _corrupt = cache.get(key)
                    if cached is not None:
                        apply(StageOutput.from_json(cached))
                        return True
                    page_warnings.append(
                        Warning(
                            code="CASCADE_RESUME_INCOMPLETE",
                            message=(
                                f"ledger says {stage} is done but its cache is gone"
                            ),
                            severity=Severity.WARNING,
                            page=number,
                        )
                    )
                    return False
                cached, corrupt = cache.get(key)
                if corrupt:
                    warning = Warning(
                        code="CASCADE_CACHE_CORRUPT",
                        message=(
                            f"cache entry {key[:12]} is unreadable, treated as a miss"
                        ),
                        severity=Severity.WARNING,
                        page=number,
                    )
                    page_warnings.append(warning)
                if cached is not None:
                    result = StageOutput.from_json(cached)
                    ledger.append(
                        _ledger_entry(run_id, number, stage, key, cached=True)
                    )
                    summary.cache_hits += 1
                    apply(result)
                    return True
                descriptor = STAGE_DESCRIPTORS[stage]
                if descriptor.uses_model:
                    ledger.append(
                        _ledger_entry(
                            run_id,
                            number,
                            stage,
                            key,
                            status="skipped",
                            error="CASCADE_MODEL_UNAVAILABLE",
                        )
                    )
                    page_warnings.append(
                        Warning(
                            code="CASCADE_MODEL_UNAVAILABLE",
                            message=f"no model client for stage {stage}",
                            severity=Severity.WARNING,
                            page=number,
                        )
                    )
                    if stage is StageName.PARSE:
                        parse_refused = True
                    return False
                if not budget_state.can_spend():
                    ledger.append(
                        _ledger_entry(
                            run_id, number, stage, key, status="budget-exhausted"
                        )
                    )
                    page_warnings.append(
                        Warning(
                            code="CASCADE_BUDGET_EXHAUSTED",
                            message=f"budget exhausted before stage {stage}",
                            severity=Severity.WARNING,
                            page=number,
                        )
                    )
                    if stage is StageName.PARSE:
                        parse_refused = True
                    return False
                try:
                    if stage is StageName.TEXT_LAYER:
                        result = StageOutput(text=str(entry.get("text") or ""))
                        text_provenance = Provenance(
                            stage=Stage.TEXT_LAYER, tool="pdftotext"
                        )
                    elif stage is StageName.OCR_LOCAL:
                        ocr_text = ocr_page(
                            source,
                            number,
                            dpi,
                            lang,
                            workdir / "ocr",
                        )
                        result = StageOutput(text=ocr_text)
                        text_provenance = Provenance(stage=Stage.OCR, tool="ocrmypdf")
                    elif stage is StageName.SEGMENT_HEURISTIC:
                        result = StageOutput(blocks=segment(entry, SegmentOptions()))
                    else:
                        raise CalpdfError(
                            f"Stage {stage} has no implementation.",
                            ErrorCode.TOOL_MISSING,
                            {"stage": str(stage)},
                        )
                except CalpdfError as exc:
                    ledger.append(
                        _ledger_entry(
                            run_id, number, stage, key, status="error", error=str(exc)
                        )
                    )
                    page_warnings.append(
                        Warning(
                            code="CASCADE_STAGE_FAILED",
                            message=f"{stage}: {exc}",
                            severity=Severity.WARNING,
                            page=number,
                        )
                    )
                    return False
                budget_state.spend(0.0)
                cache.put(key, result.to_json())
                ledger.append(_ledger_entry(run_id, number, stage, key))
                summary.calls += 1
                apply(result)
                if save_intermediates:
                    target = (
                        workdir
                        / "intermediates"
                        / f"page-{number:04d}-after-{stage}.json"
                    )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write(
                        target,
                        lambda temp: temp.write_text(
                            json.dumps(result.to_json(), indent=2, ensure_ascii=False),
                            encoding="utf-8",
                        ),
                    )
                return True

            for stage in plan:
                execute(stage)

            if parse_refused and not blocks:
                execute(StageName.OCR_LOCAL)
            if not blocks and primitives_exist:
                execute(StageName.SEGMENT_HEURISTIC)

            if blocks:
                text = "\n\n".join(
                    block.text
                    for block in blocks
                    if block.kind not in (BlockKind.HEADER, BlockKind.FOOTER)
                )
            elif text:
                blocks = [
                    Block(
                        id="b1",
                        kind=BlockKind.OTHER,
                        bbox=(0.0, 0.0, float(entry["width"]), float(entry["height"])),
                        text=text,
                        provenance=text_provenance,
                    )
                ]
            else:
                text = ""

            model_pages.append(
                Page(
                    id=f"{document_id}:p{number:04d}",
                    number=number,
                    label=labels.get(number),
                    width=float(entry["width"]),
                    height=float(entry["height"]),
                    rotation=rotation,  # type: ignore[arg-type]
                    crop_box=crop_box,
                    media_box=media_box,
                    text=text,
                    blocks=blocks,
                    warnings=page_warnings,
                )
            )
            all_warnings.extend(page_warnings)

    summary.budget = budget_state.snapshot()
    document = Document(
        id=document_id,
        source=Source(
            path=str(source.resolve()),
            sha256=source_sha,
            size_bytes=source.stat().st_size,
            mime="application/pdf",
            page_count=layout["pages"],
        ),
        meta=meta,
        pages=model_pages,
        outline=outline,
        warnings=[
            Warning(
                code="GENERIC",
                message=str(item),
                severity=Severity.WARNING,
            )
            for item in layout.get("warnings", [])
        ]
        + all_warnings
        + (
            [
                Warning(
                    code="CASCADE_LEDGER_CORRUPT",
                    message=(f"{ledger.corrupt_lines} corrupt ledger line(s) skipped"),
                    severity=Severity.WARNING,
                )
            ]
            if ledger.corrupt_lines
            else []
        ),
    )
    return CascadeResult(
        document=document,
        profiles=profiles,
        ledger=summary,
        warnings=document.warnings,
    )


def _ledger_entry(
    run: str,
    page: int,
    stage: StageName,
    key: str,
    *,
    cached: bool = False,
    status: str = "ok",
    error: str | None = None,
) -> LedgerEntry:
    return LedgerEntry(
        ts=datetime.now(UTC).isoformat(),
        run=run,
        page=page,
        stage=stage,
        model=None,
        cached=cached,
        prompt_tokens=None,
        completion_tokens=None,
        cost_usd=0.0 if status == "ok" else None,
        status=status,
        error=error,
        cache_key=key,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    pages: str | None = typer.Option(
        None, "--pages", help="Pages to process, for example '1,4-6'. Default: all."
    ),
    tier: str = typer.Option(
        "balanced", "--tier", help="Routing tier: local, balanced or cloud."
    ),
    max_calls: int | None = typer.Option(
        None, "--max-calls", help="Maximum stage calls for this run."
    ),
    max_usd: float | None = typer.Option(
        None, "--max-usd", help="Maximum estimated spend for this run."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the plan and estimate, make no call."
    ),
    resume: bool = typer.Option(
        False, "--resume", help="Skip stages recorded as complete in the ledger."
    ),
    save_intermediates: bool = typer.Option(
        False, "--save-intermediates", help="Write per-stage documents to the work dir."
    ),
    ledger_path: Path | None = typer.Option(
        None, "--ledger", help="Ledger path. Default: a cache work dir for the PDF."
    ),
    out: str | None = typer.Option(
        None, "--out", help="Output path, or '-' for stdout. Default: stdout."
    ),
    view: str = typer.Option(
        "json", "--view", help="Output view: json, text or markdown."
    ),
) -> None:
    """Extract a PDF through the staged cascade.

    Each page is profiled, its stages planned by tier, and every stage result
    is cached and recorded in a resumable ledger. Cheap deterministic stages
    run first. Paid model stages run only when a model client exists.
    """
    try:
        if tier not in ("local", "balanced", "cloud"):
            raise CalpdfError(
                f"Unknown tier '{tier}'.",
                ErrorCode.ARGUMENT,
                {"tier": tier, "valid": ["local", "balanced", "cloud"]},
            )
        policy = RoutingPolicy.default()
        policy = RoutingPolicy(
            rules=policy.rules,
            tiers=policy.tiers,
            tier=tier,
            min_text_chars=policy.min_text_chars,
            max_replacement_ratio=policy.max_replacement_ratio,
        )
        budget = Budget(max_calls=max_calls, max_usd=max_usd)
        workdir = (
            ledger_path.parent
            if ledger_path is not None
            else default_workdir(input_pdf)
        )
        if dry_run:
            layout = collect_layout(input_pdf, pages=pages, tables=True, max_chars=0)
            plans = []
            for entry in layout["layout"]:
                profile = profile_page(
                    entry,
                    min_text_chars=policy.min_text_chars,
                    max_replacement_ratio=policy.max_replacement_ratio,
                )
                planned = plan_stages(
                    profile,
                    policy,
                    budget,
                    primitives_exist=bool(entry.get("chars")),
                )
                plans.append(
                    {
                        "page": profile.page,
                        "classes": [str(item) for item in profile.classes],
                        "quality": profile.quality,
                        "plan": [str(stage) for stage in planned],
                        "estimate_usd": None,
                    }
                )
            output.raw(json.dumps({"tier": tier, "pages": plans}, indent=2))
            return
        result = run_cascade(
            input_pdf,
            pages=pages,
            policy=policy,
            budget=budget,
            cache=Cache(workdir / "cache"),
            ledger=Ledger(workdir / "ledger.jsonl"),
            resume=resume,
            save_intermediates=save_intermediates,
            workdir=workdir,
        )
        if view not in ("json", "text", "markdown"):
            raise CalpdfError(
                f"Unknown view '{view}'.",
                ErrorCode.ARGUMENT,
                {"view": view, "valid": ["json", "text", "markdown"]},
            )
        text = serialize(
            result.document,
            View(view),  # type: ignore[arg-type]
            options=SerializeOptions(pretty=True, include_provenance=True),
        )
        if out is None or out == "-":
            output.raw(text)
        else:
            target = Path(out)
            atomic_write(
                target,
                lambda temp: temp.write_text(text + "\n", encoding="utf-8"),
            )
            output.info(f"Wrote {target}")
    except typer.Exit:
        raise
    except CalpdfError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
