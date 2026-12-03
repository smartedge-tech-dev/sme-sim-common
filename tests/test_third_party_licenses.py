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
