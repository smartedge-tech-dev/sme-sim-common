"""Collect the full license texts of everything a product distribution ships.

Writes one plain-text file (THIRD-PARTY-LICENSES.txt) with, in this order:

1. ``--include`` files (the product's own LICENSE, vendored data with its own license, ...);
2. the distributions to ship: the ``--dist`` roots first, then their requirement closure (and that of
   ``-r`` requirements files; ``--dist NAME[extra,...]`` / ``--all-extras`` follow the root's optional extras)
   sorted by name, resolved for the platform this runs on (environment markers
   evaluated, extras followed); without ``--dist`` / ``-r``, every installed distribution. Each section has
   name, version, license, home page and every license-like file the distribution installs, including whole
   ``licenses/`` and ``sboms/`` directories under ``.dist-info`` (httptools' ``licenses/vendor``,
   pydantic_core / watchfiles SBOMs), except a product's own ``THIRD-PARTY-NOTICES`` /
   ``THIRD-PARTY-LICENSES*`` summaries; identical texts are kept once per section. A distribution whose wheel ships no license file gets the upstream
   text kept in ``--fallback-dir``/<normalized-name>.txt, if there is one;
3. ``--extra-dist`` distributions, without their requirements (``pyinstaller`` for the bootloader embedded
   in a Windows exe; the other build tools are not shipped);
4. the CPython license (LICENSE.txt of the running interpreter), which also covers the third-party
   components bundled with CPython (OpenSSL, libffi, zlib, bzip2, xz, SQLite, Tcl/Tk, ...).

Only the standard library is needed, plus ``packaging`` or pip's vendored copy of it, so it also runs in
a Docker builder stage. Run it on the platform of the distribution: the dependency set differs (uvloop on
Linux, colorama on Windows), and so does the CPython LICENSE.txt.

    python -m sme_sim_common.third_party_licenses --dist my-product --extra-dist pyinstaller \\
        --include LICENSE -o build/third-party/THIRD-PARTY-LICENSES.txt
    python -m sme_sim_common.third_party_licenses -r requirements.txt --prefix /install \\
        -o /licenses/THIRD-PARTY-LICENSES.txt
"""

from __future__ import annotations

import argparse
import re
import sys
import sysconfig
from email.message import Message
from importlib import metadata
from pathlib import Path

try:
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
except ImportError:  # pragma: no cover - a Docker builder has pip but not packaging
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name

__all__ = ["build", "main", "resolve"]

RULE = "=" * 78
LICENSE_FILE = re.compile(r"(^|/)(LICEN[CS]E|COPYING|NOTICE|AUTHORS|COPYRIGHT)[^/]*$", re.IGNORECASE)
LICENSE_DIRS = ("/licenses/", "/sboms/")


def _search_path(prefix: str | None) -> list[str]:
    path = list(sys.path)
    if prefix:
        scheme_vars = {"base": prefix, "platbase": prefix}
        extra = {sysconfig.get_path("purelib", vars=scheme_vars), sysconfig.get_path("platlib", vars=scheme_vars)}
        path = sorted(extra) + path
    return path


def _distributions(path: list[str]) -> dict[str, metadata.Distribution]:
    found: dict[str, metadata.Distribution] = {}
    for dist in metadata.distributions(path=path):
        name = dist.metadata["Name"]
        if name:
            found.setdefault(canonicalize_name(name), dist)  # first on the path wins, like import
    return found


def _read_requirements(path: Path) -> list[Requirement]:
    reqs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            reqs.append(Requirement(line))
    return reqs


def _wanted(req: Requirement, extras: set[str]) -> bool:
    if req.marker is None:
        return True
    return any(req.marker.evaluate({"extra": extra}) for extra in (extras or {""}))


def _root_extras(dist: metadata.Distribution) -> list[str]:
    """The extras ``dist`` declares (``Provides-Extra``), in metadata order."""
    return list(dict.fromkeys(e for e in (dist.metadata.get_all("Provides-Extra") or []) if e))


def _extra_requirements(dist: metadata.Distribution, extra: str) -> list[Requirement]:
    """Requirements ``dist`` adds for ``extra`` (on this platform), beyond its unconditional ones."""
    reqs = [Requirement(spec) for spec in dist.requires or []]
    return [r for r in reqs if _wanted(r, {extra}) and not _wanted(r, set())]


def _with_extras(
    specs: list[str], dists: dict[str, metadata.Distribution], all_extras: bool
) -> list[Requirement]:
    """``--dist NAME[extra,...]`` as requirements; ``all_extras`` adds every extra that is fully installed."""
    reqs = []
    for spec in specs:
        req = Requirement(spec)
        dist = dists[canonicalize_name(req.name)]
        provided = {canonicalize_name(e): e for e in _root_extras(dist)}
        unknown = [e for e in sorted(req.extras) if provided and canonicalize_name(e) not in provided]
        if unknown:
            raise SystemExit(f"third_party_licenses: {req.name} has no extra {', '.join(unknown)}")
        if all_extras:
            for extra in provided.values():
                if all(canonicalize_name(r.name) in dists for r in _extra_requirements(dist, extra)):
                    req.extras.add(extra)
        reqs.append(req)
    return reqs


def _sort_key(dist: metadata.Distribution) -> str:
    return canonicalize_name(dist.metadata["Name"])


def resolve(
    roots: list[Requirement],
    dists: dict[str, metadata.Distribution],
    exclude: set[str] = frozenset(),
) -> list[metadata.Distribution]:
    """Transitive closure of ``roots`` over the installed distributions, sorted by name.

    Excluded (canonical) names are skipped together with their own requirements.
    """
    seen: dict[str, set[str]] = {}
    queue = [r for r in roots if _wanted(r, set())]
    while queue:
        req = queue.pop()
        key = canonicalize_name(req.name)
        if key in exclude:
            continue
        if key not in dists:
            raise SystemExit(f"third_party_licenses: {req.name} is required but not installed")
        extras = set(req.extras)
        if key in seen and extras <= seen[key]:
            continue
        seen.setdefault(key, set()).update(extras)
        for spec in dists[key].requires or []:
            sub = Requirement(spec)
            if _wanted(sub, seen[key]):
                queue.append(sub)
    return sorted((dists[k] for k in seen), key=_sort_key)


def _license_of(meta: Message) -> str:
    expr = meta.get("License-Expression")
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return "; ".join(classifiers)
    text = (meta.get("License") or "").strip()
    return text.splitlines()[0][:80] if text else "UNKNOWN"


def _home_of(meta: Message) -> str:
    if meta.get("Home-page"):
        return meta["Home-page"]
    for url in meta.get_all("Project-URL") or []:
        label, _, link = url.partition(",")
        if label.strip().lower() in ("homepage", "home", "source", "repository", "source code"):
            return link.strip()
    return ""


def _license_files(dist: metadata.Distribution, fallback_dir: Path | None) -> list[tuple[str, str]]:
    out = []
    seen_texts: set[str] = set()
    # A legacy egg-info (e.g. `setup.py develop`) lists its sources relative to the project root, where a
    # top-level LICENSE is the project's own license.
    egg_info = str(getattr(dist, "_path", "")).endswith(".egg-info")
    for f in dist.files or []:
        rel = str(f).replace("\\", "/")
        posix = "/" + rel
        in_metadata = ".dist-info/" in posix or ".egg-info/" in posix
        if not in_metadata and not (egg_info and "/" not in rel):
            continue  # only files the wheel declares as metadata, not e.g. a package's own LICENSE module
        if _is_product_summary(rel):
            continue  # a product's own THIRD-PARTY-NOTICES / -LICENSES summary, not a license of this dist
        if any(d in posix for d in LICENSE_DIRS) or LICENSE_FILE.search(posix):
            located = Path(f.locate())
            if located.is_file():
                out.append((rel, located.read_text(encoding="utf-8", errors="replace")))
    if not out and fallback_dir is not None:
        fallback = fallback_dir / f"{canonicalize_name(dist.metadata['Name'])}.txt"
        if fallback.is_file():
            label = f"{fallback_dir.as_posix()}/{fallback.name} (upstream LICENSE)"
            out.append((label, fallback.read_text(encoding="utf-8")))
    unique = []
    for label, text in sorted(out):
        key = text.strip()
        if key not in seen_texts:  # the same text under two names (licenses/LICENSE and LICENSE.txt, ...)
            seen_texts.add(key)
            unique.append((label, text))
    return unique


def _is_product_summary(rel: str) -> bool:
    base = rel.rsplit("/", 1)[-1].upper()
    return base.split(".", 1)[0] == "THIRD-PARTY-NOTICES" or base.startswith("THIRD-PARTY-LICENSES")


def _section(title: str, header: list[str], files: list[tuple[str, str]]) -> str:
    parts = [RULE, title, RULE, *header, ""]
    if not files:
        parts.append("(no license file shipped; see the license and home page above)\n")
    for name, text in files:
        parts += [f"----- {name} -----", text.rstrip("\n"), ""]
    return "\n".join(parts) + "\n"


def _python_license() -> tuple[str, str] | None:
    for candidate in (Path(sys.base_prefix) / "LICENSE.txt", Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"):
        if candidate.is_file():
            return (candidate.name, candidate.read_text(encoding="utf-8", errors="replace"))
    return None


def _parse_include(spec: str) -> tuple[str, Path]:
    """``PATH`` or ``TITLE=PATH``."""
    title, sep, path = spec.partition("=")
    if not sep:
        return spec, Path(spec)
    return title.strip(), Path(path.strip())


def build(
    *,
    dists_to_ship: list[str] = (),
    requirements: list[Path] = (),
    prefix: str | None = None,
    extra_dists: list[str] = (),
    includes: list[str] = (),
    exclude: list[str] = (),
    fallback_dir: Path | None = None,
    name: str | None = None,
    all_extras: bool = False,
) -> str:
    """Return the THIRD-PARTY-LICENSES.txt text (see the module docstring for the layout)."""
    dists = _distributions(_search_path(prefix))
    excluded = {canonicalize_name(n) for n in exclude}
    root_names = [Requirement(spec).name for spec in dists_to_ship]
    roots = [canonicalize_name(n) for n in root_names]
    missing = [n for n in [*root_names, *extra_dists] if canonicalize_name(n) not in dists]
    if missing:
        raise SystemExit(f"third_party_licenses: {', '.join(missing)} is not installed")
    if roots or requirements:
        reqs = _with_extras(list(dists_to_ship), dists, all_extras)
        for path in requirements:
            reqs += _read_requirements(path)
        closure = resolve(reqs, dists, excluded)
        first = [dists[k] for k in dict.fromkeys(roots) if k not in excluded]
        shipped = first + [d for d in closure if d not in first]
    else:
        shipped = sorted((d for k, d in dists.items() if k not in excluded), key=_sort_key)
    extras = [d for d in (dists[canonicalize_name(n)] for n in extra_dists) if d not in shipped]

    if name is None:
        name = shipped[0].metadata["Name"] if roots else "this distribution"
    out = [
        f"THIRD-PARTY LICENSES of {name}\n",
        "Generated by python -m sme_sim_common.third_party_licenses for "
        f"{sys.platform} / Python {sys.version.split()[0]}. See THIRD-PARTY-NOTICES for the summary.\n\n",
    ]
    for spec in includes:
        title, path = _parse_include(spec)
        if not path.is_file():
            raise SystemExit(f"third_party_licenses: --include {path} does not exist")
        out.append(_section(title, [], [(path.as_posix(), path.read_text(encoding="utf-8"))]))
    for dist in shipped + extras:
        meta = dist.metadata
        header = [f"Version: {meta['Version']}", f"License: {_license_of(meta)}", f"Home page: {_home_of(meta)}"]
        if dist in extras:
            header.append("Included as: bootloader / runtime code embedded by the build tool")
        out.append(_section(f"{meta['Name']} {meta['Version']}", header, _license_files(dist, fallback_dir)))
    py = _python_license()
    out.append(_section(
        f"Python {sys.version.split()[0]} (PSF-2.0)",
        ["The interpreter and standard library; LICENSE.txt also lists the third-party components bundled with",
         "CPython (OpenSSL, libffi, zlib, bzip2, xz, SQLite, Tcl/Tk, ...)."],
        [py] if py else [],
    ))
    return "".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m sme_sim_common.third_party_licenses", description=__doc__.splitlines()[0]
    )
    ap.add_argument("--dist", action="append", default=[], metavar="NAME[EXTRA,...]",
                    help="distribution to ship, with its requirement closure including the requirements of the "
                         "given extras (repeatable; listed first)")
    ap.add_argument("--all-extras", action="store_true",
                    help="for each --dist, also follow every extra whose requirements are all installed")
    ap.add_argument("-r", "--requirements", action="append", default=[], type=Path, metavar="FILE",
                    help="requirements file whose closure is shipped (repeatable)")
    ap.add_argument("--prefix", help="also look for distributions installed with `pip install --prefix PREFIX`")
    ap.add_argument("--extra-dist", action="append", default=[], metavar="NAME",
                    help="add a distribution without its requirements, e.g. pyinstaller (repeatable)")
    ap.add_argument("--include", action="append", default=[], metavar="[TITLE=]PATH",
                    help="add a file as its own section before the distributions (repeatable)")
    ap.add_argument("--exclude", action="append", default=[], metavar="NAME",
                    help="leave out a distribution (with --dist / -r also what only it requires; repeatable)")
    ap.add_argument("--fallback-dir", type=Path, metavar="DIR",
                    help="DIR/<name>.txt is used for a distribution that installs no license file")
    ap.add_argument("--name", help="product name in the heading (default: the first --dist)")
    ap.add_argument("-o", "--output", type=Path, required=True)
    args = ap.parse_args(argv)
    text = build(
        dists_to_ship=args.dist, requirements=args.requirements, prefix=args.prefix,
        extra_dists=args.extra_dist, includes=args.include, exclude=args.exclude,
        fallback_dir=args.fallback_dir, name=args.name, all_extras=args.all_extras,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {args.output} ({text.count(RULE) // 2} sections)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
