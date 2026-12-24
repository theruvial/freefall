"""On Windows an unset runs_dir defaults to the data folder in the user
profile, not the working directory (audit A-9): run logs hold prompts and
model output, and POSIX modes do not set Windows ACLs, so a log written
under a shared working folder is readable by other accounts. Explicit
values (config file, FREEFALL_RUNS_DIR, --runs-dir) are kept, and other
platforms keep the "runs" default.

The platform is faked with monkeypatch, so these run on every host.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from freefall import config as config_mod
from freefall.config import load_config


@pytest.fixture
def env(monkeypatch, tmp_path):
    """No user config, no FREEFALL_/FREEFALL_ variables."""
    for name in list(os.environ):
        if name.startswith(("FREEFALL_", "FREEFALL_")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [tmp_path / "none.toml"])
    monkeypatch.chdir(tmp_path)
    return monkeypatch


def test_windows_unset_runs_dir_lives_in_the_data_folder(env):
    env.setattr("sys.platform", "win32")
    cfg = load_config()
    assert cfg.runs_dir == str(Path(cfg.data_dir) / "runs")
    assert Path(cfg.runs_dir).is_absolute()


def test_windows_runs_dir_follows_a_chosen_data_folder(env):
    env.setattr("sys.platform", "win32")
    cfg = load_config(overrides={"data_dir": "D:/freefall-data"})
    assert cfg.runs_dir == str(Path("D:/freefall-data") / "runs")


def test_windows_explicit_runs_dir_is_kept(env):
    env.setattr("sys.platform", "win32")
    env.setenv("FREEFALL_RUNS_DIR", "D:/my-runs")
    assert load_config().runs_dir == "D:/my-runs"
    assert load_config(overrides={"runs_dir": "elsewhere"}).runs_dir == "elsewhere"


def test_windows_config_file_runs_dir_is_kept(env, tmp_path):
    user = tmp_path / "user.toml"
    user.write_text('runs_dir = "from-config"\n')
    env.setattr(config_mod, "CONFIG_PATHS", [user])
    env.setattr("sys.platform", "win32")
    assert load_config().runs_dir == "from-config"


def test_other_platforms_keep_the_working_directory_default(env):
    env.setattr("sys.platform", "linux")
    assert load_config().runs_dir == "runs"
    env.setattr("sys.platform", "darwin")
    assert load_config().runs_dir == "runs"
