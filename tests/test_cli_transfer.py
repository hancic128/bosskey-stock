"""Tests for CLI 导入/导出：stdout / -o / stdin / --replace 的接线。"""

import json

import pytest

from bosskey_stock import __main__ as cli
from bosskey_stock import config


@pytest.fixture(autouse=True)
def cfg_path(tmp_path, monkeypatch):
    """把 config 的读写指向临时文件，并预置一个空配置。

    autouse：CLI 用例会真的调 config 写盘，没有它就写到用户真实的
    ~/.bosskey.toml 上去了。
    """
    path = str(tmp_path / ".bosskey.toml")
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    monkeypatch.setattr(config, "BACKUP_PATH", path + ".bak")
    with open(path, "w") as f:
        f.write(
            '[display]\nrefresh_interval = 3\nlang = "en"\ncolorize = false\n\n'
            "[watchlist]\ncodes = []\n\n[holdings]\n"
        )
    return path


def _run(argv, monkeypatch):
    """跑一次 CLI（monkeypatch sys.argv），返回解析出的 args。"""
    monkeypatch.setattr("sys.argv", ["bosskey"] + argv)
    cli.main()
    return argv


def test_export_to_stdout_is_pure_json(cfg_path, monkeypatch, capsys):
    """stdout 模式必须只有 JSON —— 摘要走 stderr，否则重定向会污染文件。"""
    config.add_codes("000001")
    _run(["export"], monkeypatch)
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["watchlist"] == ["000001"]
    assert "Exported" in captured.err


def test_export_to_file(cfg_path, monkeypatch, capsys):
    config.add_codes("000001", "600519")
    out = cfg_path + ".json"
    _run(["export", "-o", out], monkeypatch)
    with open(out) as f:
        data = json.load(f)
    assert data["watchlist"] == ["000001", "600519"]
    # 文件模式：摘要走 stdout（终端里给人看）
    assert "Exported" in capsys.readouterr().out


def test_export_write_failure_reports(cfg_path, monkeypatch, capsys):
    _run(["export", "-o", "/nonexistent-dir/x.json"], monkeypatch)
    assert "Cannot write" in capsys.readouterr().out


def test_import_from_file(cfg_path, monkeypatch, capsys):
    payload = {
        "format": "bosskey-stock",
        "version": 1,
        "watchlist": ["000001", "600519"],
        "groups": {"持仓": ["600519"]},
        "holdings": {"600519": {"shares": 100, "cost": 1500.5}},
    }
    path = cfg_path + ".json"
    with open(path, "w") as f:
        json.dump(payload, f)
    _run(["import", path], monkeypatch)
    assert "000001" in config.list_codes()
    assert config.get_groups()["持仓"] == ["600519"]
    assert config.list_positions()["600519"]["shares"] == 100
    assert "Imported" in capsys.readouterr().out


def test_import_from_stdin(cfg_path, monkeypatch, capsys):
    payload = {"format": "bosskey-stock", "version": 1, "watchlist": ["300750"]}
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(payload)))
    _run(["import", "-"], monkeypatch)
    assert "300750" in config.list_codes()


def test_import_missing_file(cfg_path, monkeypatch, capsys):
    _run(["import", cfg_path + ".nope.json"], monkeypatch)
    assert "not found" in capsys.readouterr().out.lower()


def test_import_bad_file_leaves_config_untouched(cfg_path, monkeypatch, capsys):
    """校验失败时配置一个字都不能动。"""
    config.add_codes("000001")
    path = cfg_path + ".json"
    with open(path, "w") as f:
        f.write("{not json")
    _run(["import", path], monkeypatch)
    assert config.list_codes() == ["000001"]  # 未被动过
    assert "valid JSON" in capsys.readouterr().out


def test_import_replace_creates_backup(cfg_path, monkeypatch, capsys):
    config.add_codes("000001")
    payload = {"format": "bosskey-stock", "version": 1, "watchlist": ["300750"]}
    path = cfg_path + ".json"
    with open(path, "w") as f:
        json.dump(payload, f)
    _run(["import", path, "--replace"], monkeypatch)
    assert config.list_codes() == ["300750"]
    out = capsys.readouterr().out
    assert "Replaced" in out and ".bak" in out
    # 备份里应有替换前的旧内容
    with open(cfg_path + ".bak") as f:
        assert "000001" in f.read()


def test_import_replace_keeps_display(cfg_path, monkeypatch):
    config.set_lang("zh")
    payload = {"format": "bosskey-stock", "version": 1, "watchlist": ["300750"]}
    path = cfg_path + ".json"
    with open(path, "w") as f:
        json.dump(payload, f)
    _run(["import", path, "--replace"], monkeypatch)
    assert config.get_lang() == "zh"


def test_export_import_roundtrip(cfg_path, monkeypatch, capsys):
    config.add_codes("000001", "600519")
    config.group_add("持仓", "600519")
    config.add_position("600519", 100, 1500.5)
    out = cfg_path + ".json"
    _run(["export", "-o", out], monkeypatch)
    capsys.readouterr()
    # 清空后再导回来
    config.remove_codes("000001", "600519")
    _run(["import", out, "--replace"], monkeypatch)
    assert config.list_codes() == ["000001", "600519"]
    assert config.get_groups()["持仓"] == ["600519"]
    assert config.list_positions()["600519"]["cost"] == 1500.5
