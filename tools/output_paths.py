"""Portable relative paths used by generated project writers."""

from pathlib import PurePosixPath

FORBIDDEN_PATH_CHARACTERS = set('<>:"|?*')
WINDOWS_RESERVED_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
}


def safe_relative_path(raw_path: str) -> PurePosixPath:
    normalized = raw_path.strip().replace("\\", "/")
    relative = PurePosixPath(normalized)
    if not normalized or relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Unsafe generated file path: {raw_path}")
    if not relative.parts or any(part.lower() == ".git" for part in relative.parts):
        raise ValueError(f"Unsafe generated file path: {raw_path}")
    for part in relative.parts:
        reserved_name = part.split(".", maxsplit=1)[0].lower()
        if (
            part in {"", ".", ".."}
            or any(ord(c) < 32 for c in part)
            or any(character in FORBIDDEN_PATH_CHARACTERS for character in part)
            or part.endswith((" ", "."))
            or reserved_name in WINDOWS_RESERVED_NAMES
        ):
            raise ValueError(f"Unsafe generated file path: {raw_path}")
    return relative
