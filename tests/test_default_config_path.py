from pathlib import Path

import pytest

from sme_sim_common.config import default_config_path, user_data_dir


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    return h


@pytest.fixture
def bundled(tmp_path):
    p = tmp_path / "pkg" / "demo.yaml"
    p.parent.mkdir()
    p.write_text("demo: 1\n", encoding="utf-8")
    return p


def test_user_data_dir(home):
    assert user_data_dir("sme-foo-sim") == home / ".sme-foo-sim"
    assert not (home / ".sme-foo-sim").exists()


def test_first_run_copies_bundled(home, bundled):
    path = default_config_path("sme-foo-sim", bundled)
    assert path == home / ".sme-foo-sim" / "config.yaml"
    assert path.read_text(encoding="utf-8") == "demo: 1\n"
    assert bundled.read_text(encoding="utf-8") == "demo: 1\n"


def test_accepts_str_bundled(home, bundled):
    path = default_config_path("sme-foo-sim", str(bundled))
    assert path.read_text(encoding="utf-8") == "demo: 1\n"


def test_existing_file_is_not_overwritten(home, bundled):
    user = home / ".sme-foo-sim" / "config.yaml"
    user.parent.mkdir()
    user.write_text("mine: 2\n", encoding="utf-8")
    assert default_config_path("sme-foo-sim", bundled) == user
    assert user.read_text(encoding="utf-8") == "mine: 2\n"


@pytest.mark.parametrize("missing", ["missing.yaml", None])
def test_missing_bundled_returns_path_without_copy(home, tmp_path, missing):
    bundled = tmp_path / missing if missing else None
    path = default_config_path("sme-foo-sim", bundled)
    assert path == home / ".sme-foo-sim" / "config.yaml"
    assert not path.exists()
    assert not path.parent.exists()


def test_no_home_directory_raises_oserror(monkeypatch):  # #47
    import pytest
    from pathlib import Path

    from sme_sim_common.config import default_config_path

    def boom():
        raise RuntimeError("Could not determine home directory")

    monkeypatch.setattr(Path, "home", staticmethod(boom))
    with pytest.raises(OSError, match="home directory"):
        default_config_path("x-sim", None)
