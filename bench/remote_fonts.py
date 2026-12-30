"""Runs on the Windows reference host: stage the installed fonts once, checked against Word's fontset ID.

Usage: python remote_fonts.py <target directory> <expected fontset id>
Standard library only. The fonts never leave the host.
"""

import hashlib
import os
import shutil
import sys
from pathlib import Path

SUFFIXES = (".ttf", ".ttc", ".otf", ".otc")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identity(paths):
    return "sha256:" + hashlib.sha256("\n".join(sorted(digest(p) for p in paths)).encode()).hexdigest()


def installed():
    folders = (Path(os.environ["WINDIR"]) / "Fonts", Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts")
    return [p for folder in folders if folder.is_dir() for p in folder.iterdir()
            if p.is_file() and not p.is_symlink() and p.suffix.lower() in SUFFIXES]


def main(target, expected):
    target = Path(target)
    files = installed()
    if identity(files) != expected:
        raise SystemExit(f"The installed fonts ({identity(files)}) differ from the expected fontset {expected}")
    staging = target.with_name(target.name + ".tmp")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for i, file in enumerate(files):
        shutil.copyfile(file, staging / f"{i:05d}{file.suffix.lower()}")
    copied = [p for p in staging.iterdir() if p.suffix in SUFFIXES]
    if identity(copied) != expected:
        raise SystemExit("The fonts changed while staging")
    (staging / "fontset.ok").write_text(expected + "\n")
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    print(f"Staged {len(copied)} font files in {target}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
