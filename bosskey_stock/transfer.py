"""数据导入/导出：JSON 交换格式的构造、解析与校验。

导出内容只含「数据」——自选列表、分组、持仓。`display` 段（语言 / 单色 / 刷新间隔）
是本机界面偏好，不进交换格式：换台机器搬数据时，界面偏好不该跟着走。

格式自描述（带 format + version），便于日后演进：读文件时先看版本，
高版本直接拒绝，不做「尽力而为」的猜测性解析。
"""

import json
from datetime import datetime

from . import data

FORMAT_NAME = "bosskey-stock"
FORMAT_VERSION = 1


class TransferError(ValueError):
    """导入导出错误：key 为 i18n 文案键，fmt 为格式化参数。

    与 config.GroupError 同构：调用方拿到 key 后交给 i18n 取词，
    错误文案不散落在业务逻辑里。
    """

    def __init__(self, key, **fmt):
        self.key = key
        self.fmt = fmt
        super().__init__(key)


def plain_num(v):
    """数值归一为纯 Python int/float：整数保持 int（JSON 里是 100 而非 100.0）。"""
    f = float(v)
    return int(f) if f.is_integer() else f


def build_payload(codes, groups, holdings, exported_at=None):
    """构造交换 payload。

    codes / groups 为代码列表，holdings 为 {code: {shares, cost}}。
    """
    return {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "exported_at": exported_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        "watchlist": [str(c) for c in codes],
        "groups": {str(name): [str(c) for c in codes_] for name, codes_ in groups.items()},
        "holdings": {
            str(code): {"shares": plain_num(h["shares"]), "cost": plain_num(h["cost"])}
            for code, h in holdings.items()
        },
    }


def render(payload):
    """payload → JSON 文本（缩进两格、中文不转义，便于人工查看与 diff）。"""
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def parse_payload(text):
    """JSON 文本 → 已校验的 payload；出错抛 TransferError。

    校验全部做完才返回，调用方拿到的一定是干净数据 —— 导入因此是全有或全无的：
    文件不合法时配置一个字都不会动。
    """
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise TransferError("transfer_bad_json", detail=str(e)) from e
    return validate_payload(raw)


def validate_payload(raw):
    """校验并归一 payload；出错抛 TransferError。

    归一含两件事：代码格式统一（`sz:000001` → `000001`，
    与 `bosskey add` 的存储规则一致，不让配置变脏）；持仓数值转成纯数字。
    """
    if not isinstance(raw, dict):
        raise TransferError("transfer_not_object")
    if raw.get("format") != FORMAT_NAME:
        raise TransferError("transfer_bad_format")

    version = raw.get("version", FORMAT_VERSION)
    if isinstance(version, bool) or not isinstance(version, int):
        raise TransferError("transfer_bad_version")
    if version > FORMAT_VERSION:
        raise TransferError("transfer_newer_version", version=version, supported=FORMAT_VERSION)

    codes = raw.get("watchlist", [])
    if not isinstance(codes, list):
        raise TransferError("transfer_bad_watchlist")
    codes = [_check_code(c) for c in codes]

    groups_raw = raw.get("groups", {})
    if not isinstance(groups_raw, dict):
        raise TransferError("transfer_bad_groups")
    groups = {}
    for name, group_codes in groups_raw.items():
        if not isinstance(name, str) or not name.strip():
            raise TransferError("group_name_empty")
        if not isinstance(group_codes, list):
            raise TransferError("transfer_bad_groups")
        groups[name] = [_check_code(c) for c in group_codes]

    holdings_raw = raw.get("holdings", {})
    if not isinstance(holdings_raw, dict):
        raise TransferError("transfer_bad_holdings")
    holdings = {}
    for code, h in holdings_raw.items():
        code = _check_code(code)
        if not isinstance(h, dict):
            raise TransferError("transfer_bad_holding", code=code)
        shares = h.get("shares")
        cost = h.get("cost")
        if not _is_positive_num(shares) or not _is_positive_num(cost):
            raise TransferError("transfer_bad_holding", code=code)
        holdings[code] = {"shares": plain_num(shares), "cost": plain_num(cost)}

    return {
        "format": FORMAT_NAME,
        "version": version,
        "exported_at": raw.get("exported_at"),
        "watchlist": codes,
        "groups": groups,
        "holdings": holdings,
    }


def _is_positive_num(v):
    """是否为正数（bool 不算数字）。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return v > 0


def _check_code(code):
    """校验存储键并归一：裸 6 位代码，或已知交易所前缀 + 6 位代码。

    前缀合法性交给 data.split_key —— 交易所清单由数据层单点维护，
    这里不重复一份，免得加交易所时漏改。
    """
    if not isinstance(code, str):
        raise TransferError("transfer_bad_code", code=code)
    prefix, digits = data.split_key(code)
    if len(digits) != 6 or not digits.isdigit():
        raise TransferError("transfer_bad_code", code=code)
    if prefix:
        # 与 add 相同的存储规则：前缀与段位规则一致时存裸代码
        return data.make_key(prefix, digits)
    return code
