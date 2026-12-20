"""Tests for config management."""

import os
import tempfile

_PREFIX = "bosskey_test_config"


def _monkey_patch_cfg(tmp):
    """Helper: return (patched_module, original_path)."""
    path = os.path.join(tmp, ".bosskey.toml")
    import bosskey_stock.config as cfg

    orig = cfg.CONFIG_PATH
    cfg.CONFIG_PATH = path
    return cfg, orig


def test_defaults():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            loaded = cfg.load()
            assert "display" in loaded
            assert "watchlist" in loaded
            assert loaded["display"]["refresh_interval"] == 3
            assert loaded["display"]["colorize"] is False
            assert "000001" in loaded["watchlist"]["codes"]
        finally:
            cfg.CONFIG_PATH = orig


def test_add_and_list():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_codes("888888", "999999")
            codes = cfg.list_codes()
            assert "888888" in codes
            assert "999999" in codes
        finally:
            cfg.CONFIG_PATH = orig


def test_remove():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_codes("888888")
            assert "888888" in cfg.list_codes()
            cfg.remove_codes("888888")
            assert "888888" not in cfg.list_codes()
        finally:
            cfg.CONFIG_PATH = orig


def test_add_duplicates():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_codes("000001", "000001", "000001")
            assert cfg.list_codes().count("000001") == 1
        finally:
            cfg.CONFIG_PATH = orig


def test_add_preserves_insertion_order():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            # 默认已有 [000001, 600519, 300750]；追加新代码到末尾，已有顺序不变
            cfg.add_codes("000858")
            assert cfg.list_codes() == ["000001", "600519", "300750", "000858"]
            cfg.add_codes("600519", "000001")  # 重复代码不重复追加
            assert cfg.list_codes() == ["000001", "600519", "300750", "000858"]
        finally:
            cfg.CONFIG_PATH = orig


def test_remove_preserves_order():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.remove_codes("600519")
            assert cfg.list_codes() == ["000001", "300750"]
        finally:
            cfg.CONFIG_PATH = orig


def test_reorder_codes():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.reorder_codes(["300750", "000001", "600519"])
            assert cfg.list_codes() == ["300750", "000001", "600519"]
        finally:
            cfg.CONFIG_PATH = orig


def test_reorder_codes_rejects_non_permutation():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            try:
                cfg.reorder_codes(["000001", "600519"])  # 缺一个
                assert False, "应拒绝非排列的 new_order"
            except ValueError:
                pass
            assert cfg.list_codes() == ["000001", "600519", "300750"]  # 未改动
        finally:
            cfg.CONFIG_PATH = orig


def test_remove_nonexistent():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.remove_codes("non_existent")
        finally:
            cfg.CONFIG_PATH = orig


def test_position_add_and_list():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_position("600519", 100, 1500.0)
            cfg.add_position("000001", 300, 12.5)
            pos = cfg.list_positions()
            assert pos["600519"] == {"shares": 100, "cost": 1500.0}
            assert pos["000001"] == {"shares": 300, "cost": 12.5}
        finally:
            cfg.CONFIG_PATH = orig


def test_position_add_joins_watchlist():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_position("888888", 100, 10.0)
            assert "888888" in cfg.list_codes()
        finally:
            cfg.CONFIG_PATH = orig


def test_position_update():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_position("600519", 100, 1500.0)
            cfg.add_position("600519", 200, 1600.0)
            pos = cfg.list_positions()
            assert pos["600519"] == {"shares": 200, "cost": 1600.0}
        finally:
            cfg.CONFIG_PATH = orig


def test_position_remove():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_position("600519", 100, 1500.0)
            cfg.remove_position("600519")
            assert cfg.list_positions() == {}
        finally:
            cfg.CONFIG_PATH = orig


def test_position_remove_nonexistent():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.remove_position("non_existent")
        finally:
            cfg.CONFIG_PATH = orig


def test_position_fractional_shares():
    """场外基金按金额申购：份额是小数（1000 元 ÷ 净值 2.8377），能存取不丢精度。"""
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_position("fu:110022", 352.4, 2.8377)
            pos = cfg.list_positions()
            assert pos["fu:110022"] == {"shares": 352.4, "cost": 2.8377}
            assert "fu:110022" in cfg.list_codes()
        finally:
            cfg.CONFIG_PATH = orig


def test_position_integer_shares_still_roundtrip():
    """整数份额照旧存取（含从交互式录入来的 float 100.0）。"""
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.add_position("600519", 100, 1500.0)
            cfg.add_position("000001", 200.0, 12.5)
            pos = cfg.list_positions()
            assert pos["600519"]["shares"] == 100
            assert pos["000001"]["shares"] == 200.0
        finally:
            cfg.CONFIG_PATH = orig


def test_default_lang_en():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            assert cfg.load()["display"]["lang"] == "en"
            assert cfg.get_lang() == "en"
        finally:
            cfg.CONFIG_PATH = orig


def test_set_lang_zh():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.set_lang("zh")
            assert cfg.get_lang() == "zh"
            assert cfg.load()["display"]["lang"] == "zh"
        finally:
            cfg.CONFIG_PATH = orig


def test_get_lang_unknown_falls_back_en():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.set_lang("fr")
            assert cfg.get_lang() == "en"
        finally:
            cfg.CONFIG_PATH = orig


def test_default_colorize_false():
    """默认单色：无 colorize 键（旧配置）回落 False。"""
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.save({"display": {"refresh_interval": 3, "lang": "en"}, "watchlist": {"codes": []}})
            assert cfg.get_colorize() is False
        finally:
            cfg.CONFIG_PATH = orig


def test_set_colorize_true():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.set_colorize(True)
            assert cfg.get_colorize() is True
            assert cfg.load()["display"]["colorize"] is True
            cfg.set_colorize(False)
            assert cfg.get_colorize() is False
        finally:
            cfg.CONFIG_PATH = orig


# ── 分组 ──────────────────────────────────────────────


def test_group_add_and_get():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519", "000001")
            cfg.group_add("ETF", "510300")
            groups = cfg.get_groups()
            assert groups == {"持仓": ["600519", "000001"], "ETF": ["510300"]}
        finally:
            cfg.CONFIG_PATH = orig


def test_group_add_joins_watchlist():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("新票", "888888", "999999")
            assert "888888" in cfg.list_codes()
            assert "999999" in cfg.list_codes()
        finally:
            cfg.CONFIG_PATH = orig


def test_group_add_duplicate_name():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519")
            try:
                cfg.group_add("持仓", "000001")
                assert False, "重名分组应被拒绝"
            except cfg.GroupError as e:
                assert e.key == "group_exists"
        finally:
            cfg.CONFIG_PATH = orig


def test_group_add_empty_name():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            try:
                cfg.group_add("   ", "600519")
                assert False, "空分组名应被拒绝"
            except cfg.GroupError as e:
                assert e.key == "group_name_empty"
        finally:
            cfg.CONFIG_PATH = orig


def test_group_remove_keeps_codes():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519")
            cfg.group_remove("持仓")
            assert cfg.get_groups() == {}
            assert "600519" in cfg.list_codes()  # 代码保留
        finally:
            cfg.CONFIG_PATH = orig


def test_group_remove_not_found():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            try:
                cfg.group_remove("不存在")
                assert False, "不存在的组应报错"
            except cfg.GroupError as e:
                assert e.key == "group_not_found"
        finally:
            cfg.CONFIG_PATH = orig


def test_group_rename():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519", "000001")
            cfg.group_rename("持仓", "自选")
            assert cfg.get_groups() == {"自选": ["600519", "000001"]}
        finally:
            cfg.CONFIG_PATH = orig


def test_group_rename_duplicate_target():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("A", "600519")
            cfg.group_add("B", "000001")
            try:
                cfg.group_rename("A", "B")
                assert False, "重名目标应被拒绝"
            except cfg.GroupError as e:
                assert e.key == "group_exists"
        finally:
            cfg.CONFIG_PATH = orig


def test_group_rename_missing():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            try:
                cfg.group_rename("不存在", "X")
                assert False
            except cfg.GroupError as e:
                assert e.key == "group_not_found"
        finally:
            cfg.CONFIG_PATH = orig


def test_group_rename_same_name_noop():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("A", "600519")
            cfg.group_rename("A", "A")  # 同名不报错、不改变
            assert cfg.get_groups() == {"A": ["600519"]}
        finally:
            cfg.CONFIG_PATH = orig


def test_group_add_codes():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519")
            cfg.group_add_codes("持仓", "000001", "000001", "888888")  # 去重 + 自动进 watchlist
            assert cfg.get_groups() == {"持仓": ["600519", "000001", "888888"]}
            assert "888888" in cfg.list_codes()
        finally:
            cfg.CONFIG_PATH = orig


def test_group_add_codes_not_found():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            try:
                cfg.group_add_codes("不存在", "600519")
                assert False
            except cfg.GroupError as e:
                assert e.key == "group_not_found"
        finally:
            cfg.CONFIG_PATH = orig


def test_group_remove_codes_keeps_empty_group():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519", "000001")
            cfg.group_remove_codes("持仓", "600519", "000001")
            assert cfg.get_groups() == {"持仓": []}  # 空组保留
        finally:
            cfg.CONFIG_PATH = orig


def test_reorder_group():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519", "000001", "300750")
            cfg.reorder_group("持仓", ["300750", "600519", "000001"])
            assert cfg.get_groups() == {"持仓": ["300750", "600519", "000001"]}
        finally:
            cfg.CONFIG_PATH = orig


def test_reorder_group_rejects_non_permutation():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("持仓", "600519", "000001")
            try:
                cfg.reorder_group("持仓", ["600519"])  # 缺一个
                assert False, "应拒绝非排列"
            except ValueError:
                pass
            assert cfg.get_groups() == {"持仓": ["600519", "000001"]}  # 未改动
        finally:
            cfg.CONFIG_PATH = orig


def test_remove_codes_cleans_groups():
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.group_add("A", "600519", "000001")
            cfg.group_add("B", "600519")
            cfg.remove_codes("600519")
            assert cfg.get_groups() == {"A": ["000001"], "B": []}  # 组内同步清除
        finally:
            cfg.CONFIG_PATH = orig


# ── 配置读不出来 / 顺序不被抹掉 ───────────────────────────


def test_load_missing_watchlist_section():
    """手写的配置缺 [watchlist] 段：补空列表，不让调用方撞 NonExistentKey。"""
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            with open(cfg.CONFIG_PATH, "w") as f:
                f.write('[display]\nlang = "en"\n')
            loaded = cfg.load()
            assert list(loaded["watchlist"]["codes"]) == []
        finally:
            cfg.CONFIG_PATH = orig


def test_load_missing_codes_key():
    """有 [watchlist] 但没有 codes 键：同样补空列表。"""
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            with open(cfg.CONFIG_PATH, "w") as f:
                f.write("[watchlist]\n")
            assert list(cfg.load()["watchlist"]["codes"]) == []
        finally:
            cfg.CONFIG_PATH = orig


def test_load_corrupt_toml_raises_config_error():
    """配置损坏：抛 ConfigError（带 i18n key），不静默改写用户的文件。"""
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            with open(cfg.CONFIG_PATH, "w") as f:
                f.write("[watchlist\ncodes = broken\n")
            try:
                cfg.load()
            except cfg.ConfigError as e:
                assert e.key == "cli_config_corrupt"
            else:
                raise AssertionError("损坏的配置应抛 ConfigError")
            # 文件保持原样：没有被偷偷换成默认配置
            with open(cfg.CONFIG_PATH) as f:
                assert "broken" in f.read()
        finally:
            cfg.CONFIG_PATH = orig


def test_add_position_preserves_watchlist_order():
    """add_position 追加到自选末尾，不重排用户调过的顺序。"""
    with tempfile.TemporaryDirectory(prefix=_PREFIX) as tmp:
        cfg, orig = _monkey_patch_cfg(tmp)
        try:
            cfg.remove_codes("000001")
            cfg.reorder_codes(["600519", "300750"])
            cfg.add_position("000001", 100, 11.0)
            assert cfg.list_codes() == ["600519", "300750", "000001"]
        finally:
            cfg.CONFIG_PATH = orig
