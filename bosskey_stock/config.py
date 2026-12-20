"""配置读写 ~/.bosskey.toml"""

import os
import shutil
import tempfile
from pathlib import Path

import tomlkit

from . import i18n, transfer

CONFIG_PATH = os.path.expanduser("~/.bosskey.toml")

DEFAULT = {
    "display": {"refresh_interval": 3, "lang": "en", "colorize": False},
    "watchlist": {"codes": ["000001", "600519", "300750"], "groups": {}},
    "holdings": {},
}


class GroupError(ValueError):
    """分组操作错误：key 为 i18n 文案键，fmt 为格式化参数。"""

    def __init__(self, key, **fmt):
        self.key = key
        self.fmt = fmt
        super().__init__(key)


class ConfigError(ValueError):
    """配置读不出来（文件损坏 / 不可读）：key 为 i18n 文案键。

    与 GroupError 一样带 i18n key，CLI 直接打文案，不甩 traceback 给用户。
    """

    def __init__(self, key, **fmt):
        self.key = key
        self.fmt = fmt
        super().__init__(key)


def _ensure():
    """Create default config if not exists."""
    if not os.path.exists(CONFIG_PATH):
        Path(CONFIG_PATH).parent.mkdir(parents=True, exist_ok=True)
        save(DEFAULT)
        return DEFAULT
    return None


def get_lang():
    """返回规范化的语言代码（未知值回落 en）。"""
    cfg = load()
    return i18n.resolve(cfg.get("display", {}).get("lang", "en"))


def set_lang(code):
    """写入语言设置并持久化。"""
    cfg = load()
    cfg.setdefault("display", {})["lang"] = code
    save(cfg)


def get_colorize():
    """返回是否启用红绿着色；缺省 False（默认单色），兼容旧配置无此键。"""
    cfg = load()
    return bool(cfg.get("display", {}).get("colorize", False))


def set_colorize(value):
    """写入着色开关（True=彩色）并持久化。"""
    cfg = load()
    cfg.setdefault("display", {})["colorize"] = bool(value)
    save(cfg)


def load():
    """读取配置。

    两种「读不出来」分开处理：
      - 文件损坏（TOML 语法错）→ 抛 ConfigError。**不**静默改写用户的文件 ——
        成本价是手敲的财务数据，宁可报错让人来处理，也不悄悄换成默认配置。
      - 缺 [watchlist] 段（手写的配置）→ 补一个空的自选列表，让调用方照常工作。
    """
    _ensure()
    try:
        with open(CONFIG_PATH) as f:
            cfg = tomlkit.load(f)
    except tomlkit.exceptions.ParseError as e:
        raise ConfigError("cli_config_corrupt", path=CONFIG_PATH, detail=str(e)) from e
    except OSError as e:
        raise ConfigError("cli_config_unreadable", path=CONFIG_PATH, detail=str(e)) from e
    _ensure_watchlist(cfg)
    return cfg


def _ensure_watchlist(cfg):
    """保证 [watchlist].codes 存在：缺段补空表，缺键补空列表。"""
    watchlist = cfg.setdefault("watchlist", {})
    if not isinstance(watchlist, dict):  # 手写成了别的类型：当没有自选处理
        watchlist = {}
        cfg["watchlist"] = watchlist
    if not isinstance(watchlist.get("codes"), list):
        watchlist["codes"] = []


def save(cfg):
    """原子写入：先写同目录临时文件，再 os.replace 覆盖。

    直接 `open(w)` 截断重写时，进程在写一半被杀掉会留下半截 TOML，
    配置就此损坏且不可恢复。os.replace 在同一文件系统内是原子的，
    失败时旧文件仍然完好。
    """
    path = Path(CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".bosskey-", suffix=".toml")
    try:
        with os.fdopen(fd, "w") as f:
            tomlkit.dump(cfg, f)
        # mkstemp 固定 0600，而原写法是按 umask 建文件（通常 0644）。
        # 覆盖已有配置时沿用原权限，别让文件权限被悄悄改掉。
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, CONFIG_PATH)
    except BaseException:
        # 换名失败时清掉临时文件，别在配置目录里留垃圾
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def add_codes(*codes):
    cfg = load()
    existing = cfg["watchlist"]["codes"]
    seen = set(existing)
    for c in codes:
        if c not in seen:
            existing.append(c)
            seen.add(c)
    save(cfg)


def remove_codes(*codes):
    cfg = load()
    removed = set(codes)
    cfg["watchlist"]["codes"] = [c for c in cfg["watchlist"]["codes"] if c not in removed]
    groups = cfg.get("watchlist", {}).get("groups")
    if groups:
        for name in groups:
            groups[name] = [c for c in groups[name] if c not in removed]
    save(cfg)


def reorder_codes(new_order):
    """将监控列表重排为 new_order（须为当前代码集合的排列）。"""
    cfg = load()
    current = cfg["watchlist"]["codes"]
    if set(new_order) != set(current) or len(new_order) != len(current):
        raise ValueError("new_order must be a permutation of the current codes")
    cfg["watchlist"]["codes"] = list(new_order)
    save(cfg)


def _dedup(codes):
    return list(dict.fromkeys(codes))


def _extend_watchlist(cfg, codes):
    """代码不在 watchlist 则按序追加到尾部。"""
    lst = cfg["watchlist"]["codes"]
    seen = set(lst)
    for c in codes:
        if c not in seen:
            lst.append(c)
            seen.add(c)


# ── 分组 ──────────────────────────────────────────────


def get_groups():
    """返回 {name: [codes]} 保序副本；无分组时 {}。"""
    cfg = load()
    groups = cfg.get("watchlist", {}).get("groups") or {}
    return {name: list(codes) for name, codes in groups.items()}


def _groups_table(cfg):
    return cfg.setdefault("watchlist", {}).setdefault("groups", {})


def _check_group_name(groups, name):
    """校验分组名：非空、不与现有组重名；返回 strip 后的名字。"""
    name = (name or "").strip()
    if not name:
        raise GroupError("group_name_empty")
    if name in groups:
        raise GroupError("group_exists", name=name)
    return name


def group_add(name, *codes):
    """新建分组并归入代码（重名报错）；代码自动进 watchlist。"""
    cfg = load()
    groups = _groups_table(cfg)
    name = _check_group_name(groups, name)
    unique = _dedup(codes)
    groups[name] = list(unique)
    _extend_watchlist(cfg, unique)
    save(cfg)


def group_remove(name):
    """删除分组；组不存在报错。代码保留在 watchlist。"""
    cfg = load()
    groups = _groups_table(cfg)
    if name not in groups:
        raise GroupError("group_not_found", name=name)
    del groups[name]
    save(cfg)


def group_rename(old, new):
    """重命名分组；目标重名报错。组位置移到末尾。"""
    cfg = load()
    groups = _groups_table(cfg)
    if old not in groups:
        raise GroupError("group_not_found", name=old)
    new = (new or "").strip()
    if new == old:
        return
    if not new:
        raise GroupError("group_name_empty")
    if new in groups:
        raise GroupError("group_exists", name=new)
    groups[new] = list(groups[old])
    del groups[old]
    save(cfg)


def group_add_codes(name, *codes):
    """往分组追加代码（组不存在报错）；代码自动进 watchlist，组内去重。"""
    cfg = load()
    groups = _groups_table(cfg)
    if name not in groups:
        raise GroupError("group_not_found", name=name)
    arr = groups[name]
    seen = set(arr)
    for c in _dedup(codes):
        if c not in seen:
            arr.append(c)
            seen.add(c)
    _extend_watchlist(cfg, codes)
    save(cfg)


def group_remove_codes(name, *codes):
    """从分组移除代码（组不存在报错）；组保留（可为空）。"""
    cfg = load()
    groups = _groups_table(cfg)
    if name not in groups:
        raise GroupError("group_not_found", name=name)
    removed = set(codes)
    groups[name] = [c for c in groups[name] if c not in removed]
    save(cfg)


def reorder_group(name, new_order):
    """组内重排（须为该组代码集合的排列）。"""
    cfg = load()
    groups = _groups_table(cfg)
    if name not in groups:
        raise GroupError("group_not_found", name=name)
    current = groups[name]
    if set(new_order) != set(current) or len(new_order) != len(current):
        raise ValueError("new_order must be a permutation of the group codes")
    groups[name] = list(new_order)
    save(cfg)


def list_codes():
    return list(load()["watchlist"]["codes"])


def add_position(code, shares, cost):
    """记录/更新持仓，并把代码加入 watchlist，保证它出现在行情表中。

    新代码追加到自选列表**末尾**，不重排既有顺序：用户在 `list -i` 里调过的
    顺序是配置的一部分，add_position 悄悄 sort 一遍会把它抹掉。
    """
    cfg = load()
    pos = cfg.setdefault("holdings", {})
    pos[code] = {"shares": shares, "cost": cost}
    _extend_watchlist(cfg, [code])
    save(cfg)


def remove_position(code):
    """移除持仓；未持仓时静默。"""
    cfg = load()
    pos = cfg.get("holdings")
    if pos is not None and code in pos:
        del pos[code]
        save(cfg)


def list_positions():
    """返回 {code: {"shares": int|float, "cost": float}} 纯 dict。

    shares 允许小数：场外基金按金额申购，份额不是整数（1000 元 ÷ 净值 2.8377）。
    """
    cfg = load()
    pos = cfg.get("holdings") or {}
    return {code: dict(v) for code, v in pos.items()}


# ── 导入 / 导出 ─────────────────────────────────────────


BACKUP_PATH = CONFIG_PATH + ".bak"


def export_data():
    """导出当前数据（自选 + 分组 + 持仓）为交换 payload。

    不含 display 段 —— 语言 / 单色 / 刷新间隔是本机界面偏好，不是数据。
    """
    cfg = load()
    watchlist = cfg.get("watchlist") or {}
    groups = watchlist.get("groups") or {}
    holdings = cfg.get("holdings") or {}
    return transfer.build_payload(
        list(watchlist.get("codes") or []),
        {name: list(codes) for name, codes in groups.items()},
        {code: dict(v) for code, v in holdings.items()},
    )


def backup_config():
    """把当前配置复制到 ~/.bosskey.toml.bak；返回备份路径。

    只在 --replace 覆盖前调用：成本价是用户手敲的财务数据，
    写错了没有任何别的地方能找回来。
    """
    if os.path.exists(CONFIG_PATH):
        shutil.copy2(CONFIG_PATH, BACKUP_PATH)
    return BACKUP_PATH


def import_data(payload, replace=False):
    """把 payload 写进配置；返回 (新增代码数, 新增持仓数)。

    replace=False（默认，合并）：
      - 自选列表取并集，已有顺序在前、文件里的新代码追加在后
      - 分组按名字合并，组内代码取并集
      - 持仓按代码覆盖（文件优先）：持仓是「一个有名字的事实」，
        两条记录相加等于把持仓翻倍，所以只能后者覆盖前者
    replace=True（整体替换）：
      自选 / 分组 / 持仓完全按文件来，文件里没有的分组与持仓被丢弃。

    无论哪种模式，只出现在文件分组或持仓里的代码都会补进自选列表
    —— 与 add_position 把持仓代码自动加进自选的行为一致。
    """
    cfg = load()
    watchlist = cfg.setdefault("watchlist", {})
    groups = watchlist.setdefault("groups", {})
    holdings = cfg.setdefault("holdings", {})

    before_codes = set(watchlist.get("codes") or [])
    before_holdings = set(holdings)

    file_codes = list(payload["watchlist"])
    file_groups = {name: list(codes) for name, codes in payload["groups"].items()}
    file_holdings = {code: dict(v) for code, v in payload["holdings"].items()}

    if replace:
        new_codes = file_codes
        merged_groups = file_groups
    else:
        current = list(watchlist.get("codes") or [])
        new_codes = _union(current, file_codes)
        merged_groups = {}
        for name in list(groups.keys()) + [n for n in file_groups if n not in groups]:
            merged_groups[name] = _union(list(groups.get(name) or []), file_groups.get(name, []))

    # 持仓：合并时文件优先；替换时完全按文件
    if replace:
        merged_holdings = file_holdings
    else:
        merged_holdings = {code: dict(v) for code, v in holdings.items()}
        merged_holdings.update(file_holdings)

    # 分组 / 持仓里出现、但不在自选里的代码补进自选
    extra = []
    for codes in merged_groups.values():
        extra.extend(codes)
    extra.extend(merged_holdings.keys())
    new_codes = _union(new_codes, extra)

    watchlist["codes"] = new_codes
    watchlist["groups"] = merged_groups
    cfg["holdings"] = merged_holdings
    save(cfg)

    added_codes = len(set(new_codes) - before_codes)
    added_holdings = len(set(merged_holdings) - before_holdings)
    return added_codes, added_holdings


def _union(a, b):
    """保序并集：a 在前，b 里没出现过的追加在后。"""
    out = list(a)
    seen = set(out)
    for item in b:
        if item not in seen:
            out.append(item)
            seen.add(item)
    return out
