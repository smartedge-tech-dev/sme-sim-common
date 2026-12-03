"""python -m sme_sim_common.third_party_licenses: full license texts for product distributions."""

import subprocess
import sys

import pytest

from sme_sim_common import third_party_licenses as tpl


def _titles(text: str) -> list[str]:
    lines = text.splitlines()
    return [lines[i + 1] for i, line in enumerate(lines[:-1]) if line == tpl.RULE and i + 2 < len(lines)
            and lines[i + 2] == tpl.RULE]


def test_dist_closure_has_own_mit_text_and_python_license(tmp_path):
    out = tmp_path / "THIRD-PARTY-LICENSES.txt"
    assert tpl.main(["--dist", "sme-sim-common", "-o", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert text.startswith("THIRD-PARTY LICENSES of sme-sim-common\n")
    titles = _titles(text)
    # the root comes first, then its requirement closure sorted by name, then Python
    assert titles[0].startswith("sme-sim-common ")
    deps = [t.split()[0].lower() for t in titles[1:-1]]
    assert deps == sorted(deps, key=lambda n: n.replace("_", "-").replace(".", "-"))
    assert {"fastapi", "pydantic", "starlette", "pyyaml"} <= set(deps)
    assert "pytest" not in deps  # dev extra not followed
    assert titles[-1].startswith("Python ") and titles[-1].endswith("(PSF-2.0)")
    own = text.split(tpl.RULE)[2]
    assert "MIT License" in own and "smartedge-tech.com" in own
    assert "Python Software Foundation" in text  # CPython LICENSE.txt of this interpreter


def test_output_is_deterministic(tmp_path):
    args = ["--dist", "sme-sim-common", "--extra-dist", "pyinstaller"]
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    tpl.main([*args, "-o", str(a)])
    tpl.main([*args, "-o", str(b)])
    assert a.read_bytes() == b.read_bytes()
    text = a.read_text(encoding="utf-8")
    assert "Included as: bootloader / runtime code embedded by the build tool" in text


def test_include_exclude_and_fallback(tmp_path):
    notice = tmp_path / "data" / "LICENSE"
    notice.parent.mkdir()
    notice.write_text("Vendored data license\n", encoding="utf-8")
    fallback = tmp_path / "licenses"
    fallback.mkdir()
    out = tmp_path / "out.txt"
    tpl.main(["--dist", "sme-sim-common", "--exclude", "fastapi", "--name", "SME Demo",
              "--include", f"Vendored data (Apache-2.0)={notice}", "--fallback-dir", str(fallback),
              "-o", str(out)])
    text = out.read_text(encoding="utf-8")
    titles = _titles(text)
    assert text.startswith("THIRD-PARTY LICENSES of SME Demo\n")
    assert titles[0] == "Vendored data (Apache-2.0)" and "Vendored data license" in text
    assert not any(t.lower().startswith("fastapi ") for t in titles)
    assert any(t.lower().startswith("starlette ") for t in titles)  # still required by sme-sim-common


def test_requirements_file_and_missing(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text("# comment\npyyaml>=6\n-e .\n", encoding="utf-8")
    out = tmp_path / "out.txt"
    tpl.main(["-r", str(req), "-o", str(out)])
    titles = _titles(out.read_text(encoding="utf-8"))
    assert [t.split()[0].lower() for t in titles[:-1]] == ["pyyaml"]
    req.write_text("no-such-distribution-xyz\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="no-such-distribution-xyz"):
        tpl.main(["-r", str(req), "-o", str(out)])


def test_cli_module_exit_0(tmp_path):
    out = tmp_path / "nested" / "THIRD-PARTY-LICENSES.txt"
    proc = subprocess.run(
        [sys.executable, "-m", "sme_sim_common.third_party_licenses", "--dist", "sme-sim-common", "-o", str(out)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "wrote" in proc.stdout and out.is_file()


def _fake_dist(site, name, requires=(), extras=(), files=None):
    """A minimal installed distribution: <site>/<name>-1.0.dist-info with METADATA and RECORD."""
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    meta = [f"Metadata-Version: 2.4", f"Name: {name}", "Version: 1.0", "License-Expression: MIT"]
    meta += [f"Provides-Extra: {e}" for e in extras] + [f"Requires-Dist: {r}" for r in requires]
    (info / "METADATA").write_text("\n".join(meta) + "\n", encoding="utf-8")
    record = [f"{info.name}/METADATA,,", f"{info.name}/RECORD,,"]
    for rel, text in (files or {}).items():
        path = info / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        record.append(f"{info.name}/{rel},,")
    (info / "RECORD").write_text("\n".join(record) + "\n", encoding="utf-8")


@pytest.fixture
def fake_site(tmp_path, monkeypatch):
    site = tmp_path / "site"
    _fake_dist(site, "fake-prod", requires=[
        "pyyaml",
        'fake-dep[x]; extra == "sftp"',
        'no-such-distribution-xyz; extra == "dev"',
    ], extras=["sftp", "dev"], files={
        "licenses/LICENSE": "Fake product license\n",
        "licenses/LICENSE.txt": "Fake product license\n",  # identical text under a second name
        "licenses/THIRD-PARTY-NOTICES": "Product summary notices\n",
        "licenses/third-party-licenses.txt": "Product summary licenses\n",
        "licenses/THIRD-PARTY-NOTICES.md": "Product summary notices md\n",
    })
    _fake_dist(site, "fake-dep", requires=['fake-sub; extra == "x"'], extras=["x"],
               files={"licenses/LICENSE": "Fake dep license\n"})
    _fake_dist(site, "fake-sub", files={"licenses/COPYING": "Fake sub license\n"})
    monkeypatch.setattr(tpl, "_search_path", lambda prefix: [str(site), *sys.path])
    return tmp_path


def _names(path) -> list[str]:
    return [t.split()[0].lower() for t in _titles(path.read_text(encoding="utf-8"))[:-1]]


def test_dist_without_extras_skips_optional_deps(fake_site):
    out = fake_site / "out.txt"
    tpl.main(["--dist", "fake-prod", "-o", str(out)])
    assert _names(out) == ["fake-prod", "pyyaml"]


def test_dist_extras_followed_recursively(fake_site):
    out = fake_site / "out.txt"
    tpl.main(["--dist", "Fake_Prod[SFTP]", "-o", str(out)])  # PEP 503 names, extras as written
    assert _names(out) == ["fake-prod", "fake-dep", "fake-sub", "pyyaml"]


def test_dist_extra_with_missing_dep_or_unknown_extra_fails(fake_site):
    out = fake_site / "out.txt"
    with pytest.raises(SystemExit, match="no-such-distribution-xyz"):
        tpl.main(["--dist", "fake-prod[sftp,dev]", "-o", str(out)])
    with pytest.raises(SystemExit, match="has no extra nope"):
        tpl.main(["--dist", "fake-prod[nope]", "-o", str(out)])


def test_all_extras_takes_installed_extras_only(fake_site):
    out = fake_site / "out.txt"
    tpl.main(["--dist", "fake-prod", "--all-extras", "-o", str(out)])
    assert _names(out) == ["fake-prod", "fake-dep", "fake-sub", "pyyaml"]


def test_product_summaries_skipped_and_identical_texts_deduplicated(fake_site):
    out = fake_site / "out.txt"
    tpl.main(["--dist", "fake-prod", "-o", str(out)])
    own = out.read_text(encoding="utf-8").split(tpl.RULE)[2]
    assert own.count("Fake product license") == 1
    assert "Product summary" not in own
    assert tpl._is_product_summary("x.dist-info/licenses/Third-Party-Notices.txt")
    assert tpl._is_product_summary("x.dist-info/THIRD-PARTY-LICENSES")
    assert not tpl._is_product_summary("x.dist-info/licenses/NOTICE")
