"""Tests for 数据导入/导出：payload 构造、校验、合并与替换语义。"""

import pytest

from bosskey_stock import config, transfer

# ── payload 构造 / 渲染 ─────────────────────────────────


def test_build_payload_shape():
    p = transfer.build_payload(
        ["000001", "sh:000001"],
        {"持仓": ["000001"]},
        {"600519": {"shares": 100, "cost": 1500.5}},
    )
    assert p["format"] == "bosskey-stock"
    assert p["version"] == 1
    assert p["watchlist"] == ["000001", "sh:000001"]
    assert p["groups"] == {"持仓": ["000001"]}
    assert p["holdings"] == {"600519": {"shares": 100, "cost": 1500.5}}
    assert p["exported_at"]


def test_build_payload_normalizes_numbers():
    """整数份额保持 int（JSON 里是 100 而非 100.0），小数份额保精度。"""
    p = transfer.build_payload(
        [],
        {},
        {
            "600519": {"shares": 100, "cost": 1500.0},
            "fu:110022": {"shares": 352.41, "cost": 2.8377},
        },
    )
    assert p["holdings"]["600519"]["shares"] == 100
    assert isinstance(p["holdings"]["600519"]["shares"], int)
    assert p["holdings"]["fu:110022"]["shares"] == pytest.approx(352.41)


def test_render_is_valid_json_and_keeps_chinese():
    p = transfer.build_payload([], {"持仓组": ["000001"]}, {})
    out = transfer.render(p)
    import json

    assert json.loads(out)["groups"] == {"持仓组": ["000001"]}
    assert "持仓组" in out  # 中文不转义
    assert out.endswith("\n")


# ── 校验：各种坏文件都要被拒 ─────────────────────────────


def _err(fn):
    """跑 fn，断言抛 TransferError，返回其 key。"""
    with pytest.raises(transfer.TransferError) as e:
        fn()
    return e.value.key


def test_parse_rejects_bad_json():
    assert _err(lambda: transfer.parse_payload("{not json")) == "transfer_bad_json"


def test_parse_rejects_non_object():
    assert _err(lambda: transfer.parse_payload("[1,2]")) == "transfer_not_object"


def test_parse_rejects_wrong_format():
    assert _err(lambda: transfer.parse_payload('{"format": "other"}')) == "transfer_bad_format"


def test_parse_rejects_missing_format():
    assert _err(lambda: transfer.parse_payload("{}")) == "transfer_bad_format"


def test_parse_rejects_bad_version():
    assert _err(lambda: transfer.parse_payload('{"format":"bosskey-stock","version":"x"}')) == (
        "transfer_bad_version"
    )


def test_parse_rejects_newer_version():
    key = _err(lambda: transfer.parse_payload('{"format":"bosskey-stock","version":99}'))
    assert key == "transfer_newer_version"


def test_parse_accepts_older_version():
    """旧版本号照收（向后兼容），缺的段按空处理。"""
    p = transfer.parse_payload('{"format":"bosskey-stock","version":0}')
    assert p["watchlist"] == []
    assert p["groups"] == {}
    assert p["holdings"] == {}


def test_parse_rejects_bad_watchlist_type():
    key = _err(lambda: transfer.parse_payload('{"format":"bosskey-stock","watchlist":"x"}'))
    assert key == "transfer_bad_watchlist"


def test_parse_rejects_bad_groups_type():
    key = _err(lambda: transfer.parse_payload('{"format":"bosskey-stock","groups":[]}'))
    assert key == "transfer_bad_groups"


def test_parse_rejects_bad_holdings_type():
    key = _err(lambda: transfer.parse_payload('{"format":"bosskey-stock","holdings":[]}'))
    assert key == "transfer_bad_holdings"


def test_parse_rejects_empty_group_name():
    key = _err(
        lambda: transfer.parse_payload('{"format":"bosskey-stock","groups":{"  ":["000001"]}}')
    )
    assert key == "group_name_empty"


def test_parse_rejects_bad_code():
    key = _err(lambda: transfer.parse_payload('{"format":"bosskey-stock","watchlist":["abc"]}'))
    assert key == "transfer_bad_code"


def test_parse_rejects_unknown_prefix():
    """未知交易所前缀要拒（交易所清单由数据层单点维护）。"""
    key = _err(
        lambda: transfer.parse_payload('{"format":"bosskey-stock","watchlist":["xx:000001"]}')
    )
    assert key == "transfer_bad_code"


def test_parse_rejects_non_positive_holding():
    for bad in ('{"shares":0,"cost":1.0}', '{"shares":1,"cost":-1}', '{"shares":"x","cost":1}'):
        key = _err(
            lambda b=bad: transfer.parse_payload(
                '{"format":"bosskey-stock","holdings":{"600519":%s}}' % b
            )
        )
        assert key == "transfer_bad_holding"


def test_parse_normalizes_prefix_to_bare_code():
    """前缀与段位规则一致时归一为裸代码，不让配置变脏。"""
    p = transfer.parse_payload('{"format":"bosskey-stock","watchlist":["sz:000001"]}')
    assert p["watchlist"] == ["000001"]


def test_parse_keeps_meaningful_prefix():
    """前缀与段位规则不一致时保留前缀（sh:000001 上证指数）。"""
    p = transfer.parse_payload('{"format":"bosskey-stock","watchlist":["sh:000001"]}')
    assert p["watchlist"] == ["sh:000001"]


def test_parse_keeps_fu_prefix():
    p = transfer.parse_payload('{"format":"bosskey-stock","watchlist":["fu:110022"]}')
    assert p["watchlist"] == ["fu:110022"]


# ── 合并 / 替换语义 ─────────────────────────────────────


@pytest.fixture(autouse=True)
def cfg_path(tmp_path, monkeypatch):
    """把 config 的读写指向临时文件，并预置一个空配置。

    autouse：没有它的话，本文件里直接调 config.add_codes() 的用例会写到
    用户真实的 ~/.bosskey.toml，把人家的监控列表搞脏。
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


def _payload(codes=(), groups=None, holdings=None):
    return transfer.build_payload(list(codes), groups or {}, holdings or {})


def test_import_merge_unions_codes():
    config.add_codes("000001", "600519")
    config.import_data(_payload(["600519", "300750"]))
    assert config.list_codes() == ["000001", "600519", "300750"]


def test_import_merge_unions_groups():
    config.group_add("A", "000001")
    config.import_data(_payload([], {"A": ["600519"], "B": ["300750"]}))
    groups = config.get_groups()
    assert groups["A"] == ["000001", "600519"]
    assert groups["B"] == ["300750"]


def test_import_merge_holdings_file_wins():
    """持仓是「一个有名字的事实」，两条相加等于翻倍，所以文件优先。"""
    config.add_position("600519", 100, 1500.0)
    config.import_data(_payload([], None, {"600519": {"shares": 200, "cost": 1600.0}}))
    assert config.list_positions()["600519"] == {"shares": 200, "cost": 1600.0}


def test_import_merge_keeps_unrelated_holdings():
    config.add_position("600519", 100, 1500.0)
    config.import_data(_payload([], None, {"000001": {"shares": 300, "cost": 12.5}}))
    pos = config.list_positions()
    assert set(pos) == {"600519", "000001"}


def test_import_merge_pulls_codes_from_groups_and_holdings():
    """分组 / 持仓里出现但不在自选的代码补进自选（与 add_position 一致）。"""
    config.import_data(_payload([], {"G": ["000001"]}, {"600519": {"shares": 1, "cost": 1.0}}))
    assert set(config.list_codes()) == {"000001", "600519"}


def test_import_replace_drops_missing():
    config.add_codes("000001", "600519")
    config.group_add("A", "000001")
    config.add_position("600519", 100, 1500.0)
    config.import_data(_payload(["300750"], {"B": ["300750"]}, None), replace=True)
    assert config.list_codes() == ["300750"]
    assert config.get_groups() == {"B": ["300750"]}
    assert config.list_positions() == {}


def test_import_replace_keeps_display_prefs():
    """display 段是本机界面偏好，导入不该动它。"""
    config.set_lang("zh")
    config.set_colorize(True)
    config.import_data(_payload(["000001"]), replace=True)
    assert config.get_lang() == "zh"
    assert config.get_colorize() is True


def test_import_merge_keeps_display_prefs():
    config.set_lang("zh")
    config.import_data(_payload(["000001"]))
    assert config.get_lang() == "zh"


def test_import_data_reports_added_counts():
    """新增计数相对导入前的状态算：600519 来自文件、300750 由持仓带进来。"""
    config.add_codes("000001")
    n_codes, n_pos = config.import_data(
        _payload(["600519"], None, {"300750": {"shares": 1, "cost": 1.0}})
    )
    assert n_codes == 2
    assert n_pos == 1


def test_backup_config_creates_bak(cfg_path):
    config.add_codes("000001")
    config.backup_config()
    with open(cfg_path + ".bak") as f:
        assert "000001" in f.read()


def test_export_data_roundtrip(cfg_path):
    config.add_codes("000001", "sh:000001")
    config.group_add("持仓", "000001")
    config.add_position("600519", 100, 1500.5)
    payload = config.export_data()
    # add_position 把持仓代码排序后补进自选，故 600519 排在 sh:000001 之前
    assert payload["watchlist"] == ["000001", "600519", "sh:000001"]
    assert payload["groups"] == {"持仓": ["000001"]}
    assert payload["holdings"]["600519"] == {"shares": 100, "cost": 1500.5}


def test_export_data_excludes_display(cfg_path):
    payload = config.export_data()
    assert "display" not in payload
