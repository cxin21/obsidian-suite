"""Parse the apply_patch command received by Codex hooks."""

from dataclasses import dataclass
import os
import re


_HEADER = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+?)\s*$")


@dataclass(frozen=True)
class PatchOperation:
    action: str
    path: str
    added_text: str
    old_text: str = ""


def _flush(operations, current, old_lines, new_lines):
    if not current:
        return
    action, path = current
    operations.append(
        PatchOperation(
            action,
            path,
            "\n".join(new_lines),
            "\n".join(old_lines),
        )
    )


def parse_patch(command):
    operations = []
    current = None
    old_lines = []
    new_lines = []
    for line in (command or "").splitlines():
        match = _HEADER.match(line)
        if match:
            _flush(operations, current, old_lines, new_lines)
            current = (match.group(1).lower(), match.group(2).strip())
            old_lines = []
            new_lines = []
            continue
        if line == "*** End Patch":
            break
        if not current or line.startswith("@@"):
            continue
        if line.startswith("+") and not line.startswith("+++"):
            new_lines.append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            old_lines.append(line[1:])
        elif line.startswith(" "):
            context = line[1:]
            old_lines.append(context)
            new_lines.append(context)
        else:
            old_lines.append(line)
            new_lines.append(line)
    _flush(operations, current, old_lines, new_lines)
    return operations


def resolve_path(path, cwd):
    if os.path.isabs(path):
        return os.path.abspath(path)
    return os.path.abspath(os.path.join(cwd or os.getcwd(), path))
