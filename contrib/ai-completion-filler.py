"""Unrelated surrounding code for long-file completion fixtures.

ai-completion-long-context.py places a fixture between the definitions above
and below the SPLIT marker. Nothing here may solve or resemble a fixture task.
"""
import dataclasses
import datetime
import enum
import re
from typing import Iterable, Iterator, Optional


class Severity(enum.Enum):
    NOTE = "note"
    WARNING = "warning"
    ERROR = "error"


@dataclasses.dataclass(frozen=True)
class BuildMessage:
    path: str
    line: int
    column: int
    severity: Severity
    text: str

    def location(self) -> str:
        return f"{self.path}:{self.line}:{self.column}"


@dataclasses.dataclass
class BuildStep:
    name: str
    started: datetime.datetime
    finished: Optional[datetime.datetime] = None
    messages: list = dataclasses.field(default_factory=list)
    exit_code: Optional[int] = None

    def duration(self) -> Optional[datetime.timedelta]:
        if self.finished is None:
            return None
        return self.finished - self.started

    def failed(self) -> bool:
        return self.exit_code not in (None, 0)


MESSAGE_PATTERN = re.compile(
    r"^(?P<path>[^:\n]+):(?P<line>\d+):(?P<column>\d+): "
    r"(?P<severity>note|warning|error): (?P<text>.*)$"
)
STEP_PATTERN = re.compile(r"^\[(?P<index>\d+)/(?P<count>\d+)\] (?P<name>.+)$")


def parse_message(raw: str) -> Optional[BuildMessage]:
    """Parse one compiler diagnostic line, or return None for other output."""
    match = MESSAGE_PATTERN.match(raw.rstrip())
    if match is None:
        return None
    return BuildMessage(
        path=match["path"].replace("\\", "/"),
        line=int(match["line"]),
        column=int(match["column"]),
        severity=Severity(match["severity"]),
        text=match["text"].strip(),
    )


def parse_step_header(raw: str) -> Optional[tuple]:
    """Return (index, count, name) for a ninja-style progress line."""
    match = STEP_PATTERN.match(raw.strip())
    if match is None:
        return None
    return int(match["index"]), int(match["count"]), match["name"]


def read_steps(lines: Iterable[str], clock) -> Iterator[BuildStep]:
    """Group diagnostics under the progress line that precedes them."""
    current = None
    for raw in lines:
        header = parse_step_header(raw)
        if header is not None:
            if current is not None:
                current.finished = clock()
                yield current
            current = BuildStep(name=header[2], started=clock())
            continue
        message = parse_message(raw)
        if message is not None and current is not None:
            current.messages.append(message)
    if current is not None:
        current.finished = clock()
        yield current


def messages_by_file(steps: Iterable[BuildStep]) -> dict:
    """Collect every diagnostic under the file that reported it."""
    grouped = {}
    for step in steps:
        for message in step.messages:
            grouped.setdefault(message.path, []).append(message)
    for messages in grouped.values():
        messages.sort(key=lambda item: (item.line, item.column))
    return grouped


def severity_totals(steps: Iterable[BuildStep]) -> dict:
    totals = {severity: 0 for severity in Severity}
    for step in steps:
        for message in step.messages:
            totals[message.severity] += 1
    return totals


def format_duration(delta: Optional[datetime.timedelta]) -> str:
    """Render a duration the way the status line shows it."""
    if delta is None:
        return "running"
    seconds = delta.total_seconds()
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 90:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes} min {rest:02d} s"


def slowest_steps(steps: Iterable[BuildStep], limit: int = 5) -> list:
    finished = [step for step in steps if step.duration() is not None]
    finished.sort(key=lambda step: step.duration(), reverse=True)
    return finished[:limit]


def render_summary(steps: list) -> str:
    """Build the multi-line text shown after a build finishes."""
    totals = severity_totals(steps)
    failed = [step.name for step in steps if step.failed()]
    rows = [
        f"{len(steps)} steps, {len(failed)} failed",
        f"errors: {totals[Severity.ERROR]}  warnings: {totals[Severity.WARNING]}",
    ]
    for step in slowest_steps(steps, limit=3):
        rows.append(f"  {format_duration(step.duration()):>12}  {step.name}")
    if failed:
        rows.append("failed: " + ", ".join(failed))
    return "\n".join(rows)


class MessageFilter:
    """Hide diagnostics the user has silenced for a path prefix."""

    def __init__(self):
        self._silenced = {}

    def silence(self, prefix: str, severity: Severity) -> None:
        self._silenced.setdefault(prefix, set()).add(severity)

    def restore(self, prefix: str) -> None:
        self._silenced.pop(prefix, None)

    def visible(self, message: BuildMessage) -> bool:
        for prefix, severities in self._silenced.items():
            if message.path.startswith(prefix) and message.severity in severities:
                return False
        return True

    def apply(self, messages: Iterable[BuildMessage]) -> list:
        return [message for message in messages if self.visible(message)]


def relative_to_root(path: str, root: str) -> str:
    """Shorten an absolute diagnostic path for display under the project root."""
    normalized = path.replace("\\", "/")
    base = root.replace("\\", "/").rstrip("/") + "/"
    if normalized.lower().startswith(base.lower()):
        return normalized[len(base):]
    return normalized


def quickfix_entries(steps: Iterable[BuildStep], root: str) -> list:
    """Produce rows for the jump list: display path, line, column and text."""
    entries = []
    for step in steps:
        for message in step.messages:
            if message.severity is Severity.NOTE:
                continue
            entries.append(
                (relative_to_root(message.path, root), message.line, message.column, message.text)
            )
    return entries


# SPLIT


def escape_markup(text: str) -> str:
    """Escape the characters the status widget treats as markup."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def severity_badge(severity: Severity) -> str:
    labels = {Severity.NOTE: "N", Severity.WARNING: "W", Severity.ERROR: "E"}
    return f"[{labels[severity]}]"


def render_message(message: BuildMessage, root: str) -> str:
    where = relative_to_root(message.path, root)
    return (
        f"{severity_badge(message.severity)} {where}:{message.line}:{message.column} "
        f"{escape_markup(message.text)}"
    )


class BuildHistory:
    """Remember recent builds so the picker can reopen an earlier log."""

    def __init__(self, capacity: int = 20):
        self._capacity = capacity
        self._entries = []

    def record(self, command: str, steps: list) -> None:
        self._entries.append((command, steps))
        del self._entries[: -self._capacity]

    def latest(self) -> Optional[tuple]:
        return self._entries[-1] if self._entries else None

    def commands(self) -> list:
        seen = []
        for command, _ in reversed(self._entries):
            if command not in seen:
                seen.append(command)
        return seen

    def failures(self) -> list:
        return [
            (command, steps)
            for command, steps in self._entries
            if any(step.failed() for step in steps)
        ]


def export_rows(history: BuildHistory) -> list:
    """Flatten the history into rows for the CSV export command."""
    rows = []
    for command, steps in history.failures():
        for step in steps:
            if step.failed():
                rows.append((command, step.name, step.exit_code, len(step.messages)))
    return rows
