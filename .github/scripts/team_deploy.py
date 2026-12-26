"""Pin a tagged deployment bundle or advance only the live branch image defaults."""
import argparse
import re
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

PINS = (".env.example", "docker-compose.yml", "docker-compose.sqlite.yml")
FILES = (*PINS, ".gitignore", "README.md", "init.sh", "models.json.example")


def version(tag):
    match = re.fullmatch(r"team-v(\d+)\.(\d+)\.(\d+)(?:-([a-z0-9.-]+))?", tag)
    if not match:
        raise ValueError(tag)
    major, minor, patch, pre = match.groups()
    parts = tuple((0, int(x)) if x.isdigit() else (1, x) for x in (pre or "").split("."))
    return int(major), int(minor), int(patch), pre is None, parts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("image")
    parser.add_argument("tag")
    parser.add_argument("--advance", action="store_true")
    args = parser.parse_args()
    target = version(args.tag)
    updates = {}
    for name in PINS:
        path = args.directory / name
        text = path.read_text()
        prefix = "TEAM_IMAGE=" if name == ".env.example" else 'x-image: &image "${TEAM_IMAGE:-'
        pattern = re.escape(prefix) + r"ghcr\.io/[a-z0-9_.-]+/hercules-team:(team-v[0-9a-z.-]+)"
        old, = re.findall(pattern, text)
        if args.advance and version(old) > target:
            print("Keeping newer deployment", old)
            return
        updates[path] = re.sub(pattern, prefix + args.image + ":" + args.tag, text)
    for path, text in updates.items():
        path.write_text(text)
    if args.advance:
        return
    stem = "hercules-deploy-" + args.tag
    with ZipFile(stem + ".zip", "w", ZIP_DEFLATED) as archive:
        for name in FILES:
            path = args.directory / name
            if not path.is_file() or path.is_symlink():
                raise ValueError(name)
            archive.write(path, stem + "/" + name)


if __name__ == "__main__":
    main()
