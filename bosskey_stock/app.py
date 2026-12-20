"""主循环：Rich Live + 非阻塞键盘输入

策略：只在输入侧设 raw 参数（去掉 ICANON/ECHO），保留输出侧的 OPOST
（\n → \r\n 转换），全程只需一次 tcsetattr，无需后台线程。
"""

import os
import select
import sys
import termios
from datetime import datetime

from rich.box import HORIZONTALS
from rich.console import Group
from rich.live import Live
from rich.table import Table
from rich.text import Text

from .boss import BossGenerator
from .data import fetch, price_decimals
from .i18n import lang

# ── 底部大盘指数（缩写一行） ───────────────────────────────────────
# 显式前缀避开 sz:000001=平安银行歧义；与段位规则一致的就裸代码、不一致才存前缀。
_MARKET_INDICES = (
    "sh:000001",  # 上证指数
    "sz:399001",  # 深证成指
    "sz:399006",  # 创业板指
    "sh:000300",  # 沪深 300
    "sh:000905",  # 中证 500
    "sh:000688",  # 科创 50
)
# 缩写：code → i18n key（在 i18n._T 维护中英文）
_INDEX_SHORT_KEYS = {
    "sh:000001": "idx_sse",
    "sz:399001": "idx_szse",
    "sz:399006": "idx_chinext",
    "sh:000300": "idx_csi300",
    "sh:000905": "idx_csi500",
    "sh:000688": "idx_star",
}


# ── 列分组与竖线分隔 ─────────────────────────────────────────
# 自然分组：标识 / 行情 / 交易 / 持仓 / 仓位 / 收益 / 今日。
# 仅在每个分组**首列**前注入 `│`，让组与组之间出现竖线、组内不出现；
# 表格整体仍用 HORIZONTALS box（行间 `─` 分隔，无外框）。
_GROUP_STARTS = frozenset({"Price", "Vol", "Pos", "MktVal", "HoldP/L", "TodayP/L"})


def _with_sep(text):
    """在 Text 单元格内容前注一个 `│ ` 分隔符（dim 灰色）以标记组边界。

    `│` 与单元格原始样式（红/绿/默认）独立，由 `bright_black` 固定，保证它是结构性
    标记、不喧宾夺主。
    """
    prefix = Text("│ ", style="bright_black")
    prefix.append_text(text)
    return prefix

# ── 交易时段 ────────────────────────────────────────────

_MORNING = (9 * 60 + 30, 11 * 60 + 30)
_AFTERNOON = (13 * 60, 15 * 60)


def _in_session() -> bool:
    now = datetime.now()
    if now.weekday() >= 5:
        return False
    m = now.hour * 60 + now.minute
    return (_MORNING[0] <= m <= _MORNING[1]) or (_AFTERNOON[0] <= m <= _AFTERNOON[1])


# ── 成交量格式化 ────────────────────────────────────────


def _fmt_vol(shares):
    if shares is None:
        return "--"
    lots = shares / 100
    if lots >= 10_000_0000:
        return f"{lots / 10_000_0000:.2f}亿"
    if lots >= 10_000:
        return f"{lots / 10_000:.2f}万"
    return f"{lots:.0f}"


# ── 持仓收益计算与列渲染 ──────────────────────────────

# 模式 0 基础列；change_pct 列按语言取表头（Chg% / 涨跌幅）
_BASE_COLS = ("Code", "Name", "Price", "Chg%", "Chg", "Vol", "Open", "High", "Low")
_DISPLAY_MODES = 5  # 0=基础, 1=+持仓/成本, 2=+市值/占比, 3=+持仓收益, 4=+今日收益


def _pos_metrics(s, holdings):
    """行情 + 持仓 → 持仓/今日收益指标；无持仓或缺数据返回 None。"""
    h = holdings.get(s["code"])
    if not h:
        return None
    shares = h.get("shares")
    cost = h.get("cost")
    price = s["price"]
    if not shares or not cost or price is None:
        return None
    return {
        "shares": shares,
        "cost": cost,
        "mkt_val": price * shares,
        "hold_pl": (price - cost) * shares,
        "hold_pct": (price - cost) / cost * 100,
        "today_pl": s["change"] * shares if s["change"] is not None else None,
        "today_pct": s["change_pct"],
    }


def _portfolio_value(stocks, holdings):
    """全部持仓的总市值 —— 占比列的分母。

    传入**未按分组过滤**的股票列表：占比是「占整个组合多少」，
    分组视图下也按组合算，切组时数字不跳。
    """
    total = 0.0
    for s in stocks:
        m = _pos_metrics(s, holdings)
        if m:
            total += m["mkt_val"]
    return total


def _pl_style(v, colorize=True):
    """收益列着色：正红负绿，零/空无色；单色模式关闭时无色。"""
    if v is None or v == 0 or not colorize:
        return None
    return "red3" if v > 0 else "green3"


def _fmt_price(v, dp=3):
    """价格/成本：最多 dp 位小数，去尾零。None → '--'

    dp 默认 3（股票/场内基金的成本列），场外基金传 4，避免 2.8377 被截成 2.838。
    """
    if v is None:
        return "--"
    return f"{v:.{dp}f}".rstrip("0").rstrip(".")


def _fmt_shares(v):
    """持仓份数：整数与原来完全一致（100 → '100'），小数保留 2 位去尾零。

    场外基金按金额申购，份额是小数（1000 元 ÷ 净值 2.8377 ≈ 352.4 份），
    不能再走 int() 截断。
    """
    if v == int(v):
        return f"{int(v):,}"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def _cost_decimals(code):
    """成本列精度：场外基金 4 位（净值 4 位小数），其余品种保持历史 3 位。

    价格列直接看 price_decimals()；成本列历史固定 3 位，放宽到 2 位（股票）会改变
    既有显示，故只在场外基金上提高。
    """
    return 4 if price_decimals(code) == 4 else 3


# ── 终端：单键输入（保留输出侧 OPOST） ──────────────────


def _setup_tty(fd):
    """设置终端为逐键输入模式，不破坏 \n → \r\n 输出转换。"""
    attrs = termios.tcgetattr(fd)
    # IFLAG：关掉 BRKINT / ICRNL / INPCK / ISTRIP / IXON
    #   ICRNL 最关键 —— 否则回车会被转成 \n，干扰 select
    attrs[0] &= ~(termios.BRKINT | termios.ICRNL | termios.INPCK | termios.ISTRIP | termios.IXON)
    # OFLAG：保留（OPOST = 1），确保写入 \n 时终端自动补 \r
    # LFLAG：关掉 ECHO / ICANON / ISIG / IEXTEN
    #   ICANON 是关键 —— 关掉后输入不再等换行
    attrs[3] &= ~(termios.ECHO | termios.ICANON | termios.ISIG | termios.IEXTEN)
    # VMIN=1，VTIME=0 —— read 至少返回 1 字节
    attrs[6][termios.VMIN] = 1
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSAFLUSH, attrs)


_MAX_WAIT = 0.5  # select 最大等待秒数


def _read_key(fd):
    """非阻塞读一个按键。返回字符或 None。"""
    r, _, _ = select.select([fd], [], [], _MAX_WAIT)
    if r:
        return os.read(fd, 1).decode("utf-8", errors="replace")
    return None


# ── UI 构建 ─────────────────────────────────────────────


_COL_KEYS = {
    "Code": "col_code",
    "Name": "col_name",
    "Price": "col_price",
    "Chg%": "col_chg_pct",
    "Chg": "col_chg",
    "Vol": "col_vol",
    "Open": "col_open",
    "High": "col_high",
    "Low": "col_low",
    "Pos": "col_pos",
    "Cost": "col_cost",
    "MktVal": "col_mkt_val",
    "Weight": "col_weight",
    "HoldP/L": "col_hold_pl",
    "HoldP/L%": "col_hold_pct",
    "TodayP/L": "col_today_pl",
}


def _build_table(
    stocks, holdings, mode, tr, colorize=True, group_name=None, has_groups=False,
    portfolio_total=None,
):
    # 表格标题：始终指明当前视图（分组名或「全部」），有分组时才显示
    title = None
    if has_groups:
        title = tr("group_status", name=group_name) if group_name else tr("view_all")
    table = Table(
        box=HORIZONTALS,
        show_header=True,
        header_style="",
        show_edge=False,
        show_lines=True,
        padding=(0, 1),
        title=title or None,
        title_style="bold yellow",
    )
    cols = list(_BASE_COLS)
    if mode >= 1:
        cols += ["Pos", "Cost"]
    if mode >= 2:
        cols += ["MktVal", "Weight"]
    if mode >= 3:
        cols += ["HoldP/L", "HoldP/L%"]
    if mode >= 4:
        cols += ["TodayP/L"]
    for col in cols:
        header = Text(tr(_COL_KEYS[col]))
        if col in _GROUP_STARTS:
            header = _with_sep(header)
        table.add_column(header)

    # 占比的分母：组合总市值。传 portfolio_total 时用它（主循环传的是
    # **全量**组合，切分组时占比不跳）；没传就用当前这批股票自算。
    if portfolio_total is None:
        portfolio_total = _portfolio_value(stocks, holdings)

    for s in stocks:
        price = s["price"]
        chg = s["change"]
        pct = s["change_pct"]
        up = price is not None and chg is not None and chg >= 0
        style = ("red3" if up else "green3") if colorize else None
        dp = price_decimals(s["code"])

        row = [
            Text(s["code"], style=style),
            Text(s["name"], style=style),
            Text(f"{price:.{dp}f}" if price is not None else "--", style=style),
            Text(f"{pct:+.2f}%" if pct is not None else "--", style=style),
            Text(f"{chg:+.{dp}f}" if chg is not None else "--", style=style),
            Text(_fmt_vol(s["vol"]), style=style),
            Text(f"{s['open']:.{dp}f}" if s["open"] is not None else "--", style=style),
            Text(f"{s['high']:.{dp}f}" if s["high"] is not None else "--", style=style),
            Text(f"{s['low']:.{dp}f}" if s["low"] is not None else "--", style=style),
        ]

        m = _pos_metrics(s, holdings)
        if mode >= 1:
            if m:
                row.append(Text(_fmt_shares(m["shares"])))
                row.append(Text(_fmt_price(m["cost"], _cost_decimals(s["code"]))))
            else:
                row.append(Text("--"))
                row.append(Text("--"))
        if mode >= 2:
            if m:
                row.append(Text(f"{m['mkt_val']:,.2f}"))
                if portfolio_total:
                    row.append(Text(f"{m['mkt_val'] / portfolio_total * 100:.2f}%"))
                else:
                    row.append(Text("--"))
            else:
                row.append(Text("--"))
                row.append(Text("--"))
        if mode >= 3:
            if m:
                row.append(Text(f"{m['hold_pl']:+,.2f}", style=_pl_style(m["hold_pl"], colorize)))
                row.append(Text(f"{m['hold_pct']:+.2f}%", style=_pl_style(m["hold_pct"], colorize)))
            else:
                row.append(Text("--"))
                row.append(Text("--"))
        if mode >= 4:
            if m:
                row.append(Text(f"{m['today_pl']:+,.2f}", style=_pl_style(m["today_pl"], colorize)))
            else:
                row.append(Text("--"))

        # 分组首列前注 `│`（dim），让竖线只出现在组边界
        row = [
            _with_sep(cell) if col in _GROUP_STARTS else cell
            for col, cell in zip(cols, row)
        ]
        table.add_row(*row)

    return table


def _build_status(stocks, after_hours, offline, update_time, mode, tr):
    text = Text()
    if offline:
        text.append(tr("offline"), style="yellow bold")
    if after_hours:
        text.append(tr("after_hours"), style="bright_black")
        if stocks and stocks[0].get("trade_time") and stocks[0].get("date"):
            text.append(f" {tr('last_trade')} {stocks[0]['date']} {stocks[0]['trade_time']}")
        else:
            text.append(f" {tr('last_trade')} --")
    else:
        text.append(f"{tr('last_update')} {update_time}")

    if mode:
        labels = []
        if mode >= 1:
            labels.append(tr("col_group_pos_cost"))
        if mode >= 2:
            labels.append(tr("col_group_mkt_val"))
        if mode >= 3:
            labels.append(tr("col_group_hold_pl"))
        if mode >= 4:
            labels.append(tr("col_group_today_pl"))
        text.append("  " + tr("cols") + " " + " · ".join(labels), style="bright_black")
    return text


def _build_summary(stocks, holdings, mode, tr, colorize=True):
    """底部汇总：总市值/总成本、总收益（率）、今日收益（率）。仅 mode>0 时调用。

    阈值跟着**列组**走：某项聚合在它对应的列组出现时才出现 ——
    总市值/总成本对应「持仓/成本」，总收益对应「持仓盈亏」，今日收益对应「今日盈亏」。
    占比组的聚合（组合总市值）在 mode≥1 就已经随总市值一起给出了，不重复。
    """
    cost_val = 0.0
    pos_val = 0.0
    prev_val = 0.0
    today_pl = 0.0
    for s in stocks:
        m = _pos_metrics(s, holdings)
        if not m:
            continue
        cost_val += m["cost"] * m["shares"]
        pos_val += s["price"] * m["shares"]
        if m["today_pl"] is not None:
            today_pl += m["today_pl"]
        if s["pre_close"]:
            prev_val += s["pre_close"] * m["shares"]

    if not cost_val:
        return Text("")

    text = Text()
    if mode >= 1:
        text.append(tr("summary_value_cost", v=f"{pos_val:,.2f}", c=f"{cost_val:,.2f}"))
    if mode >= 3:
        hold_pl = pos_val - cost_val
        hold_pct = hold_pl / cost_val * 100
        text.append("  ·  ")
        text.append(tr("summary_hold_pl"))
        text.append(" ")
        text.append(f"{hold_pl:+,.2f} ({hold_pct:+.2f}%)", style=_pl_style(hold_pl, colorize))
    if mode >= 4:
        denom = prev_val or cost_val
        today_pct = today_pl / denom * 100 if denom else None
        text.append("  ·  ")
        text.append(tr("summary_today_pl"))
        text.append(" ")
        text.append(
            f"{today_pl:+,.2f}" + (f" ({today_pct:+.2f}%)" if today_pct is not None else ""),
            style=_pl_style(today_pl, colorize),
        )
    return text


def _build_help(tr):
    """快捷键提示行：q/r/t/l/b/h。灰色低调，不打断表格。"""
    return Text(tr("help_hint"), style="bright_black")


def _build_market_indices_line(indices, tr, colorize=True):
    """底部一行：缩写指数名 + 涨跌幅（红涨绿跌），以 ` · ` 分隔。

    indices 形态与 data.fetch 返回一致（按 _MARKET_INDICES 顺序）。不在
    _INDEX_SHORT_KEYS 里的代码回退用全名；空列表返回空 Text（让断网时不显示整行）。
    """
    if not indices:
        return Text("")

    text = Text()
    for i, s in enumerate(indices):
        if i > 0:
            text.append(" · ", style="bright_black")
        key = _INDEX_SHORT_KEYS.get(s["code"])
        text.append(tr(key) if key else s["name"])
        pct = s.get("change_pct")
        if pct is None:
            text.append(" --", style="bright_black")
        else:
            text.append(f" {pct:+.2f}%", style=_pl_style(pct, colorize))
    return text


def _build_view(
    stocks, holdings, mode, after, offline, ts, tr, show_help=False, colorize=True,
    group_name=None, has_groups=False, indices=None, portfolio_total=None,
):
    parts = [_build_table(
        stocks, holdings, mode, tr, colorize=colorize, group_name=group_name,
        has_groups=has_groups, portfolio_total=portfolio_total,
    )]
    parts.append(_build_status(stocks, after, offline, ts, mode, tr))
    # 底部大盘指数行：状态行下面、汇总行上面；空列表静默跳过（断网不显示整行）
    if indices:
        parts.append(_build_market_indices_line(indices, tr, colorize=colorize))
    if mode:
        parts.append(_build_summary(stocks, holdings, mode, tr, colorize=colorize))
    if show_help:
        parts.append(_build_help(tr))
    return Group(*parts)


# ── 主循环 ──────────────────────────────────────────────


def _group_filter(stocks, groups, group_view):
    """按当前分组过滤并按组内顺序排列；group_view=None 时原样返回。"""
    if group_view is None:
        return stocks
    by_code = {s["code"]: s for s in stocks}
    return [by_code[c] for c in groups.get(group_view, []) if c in by_code]


def main_loop(cfg, lang_code=None):
    codes = cfg["watchlist"]["codes"]
    holdings = dict(cfg.get("holdings") or {})
    groups = dict((cfg.get("watchlist") or {}).get("groups") or {})
    group_names = list(groups.keys())
    interval = cfg["display"]["refresh_interval"]

    # 大盘指数与自选股一并 fetch，一次网络请求；按 code 字段拆成两份 cache
    watchlist_set = set(codes)
    fetch_codes = list(codes) + [c for c in _MARKET_INDICES if c not in watchlist_set]
    index_set = set(_MARKET_INDICES)

    boss = BossGenerator()
    boss_mode = False
    mode = 4  # 显示模式：默认全部列（4=全 16 列），t 键逐层收起
    show_help = False  # h 键：底部快捷键提示
    # 默认单色；c 键会话内切换，配置 colorize=true 恢复彩色
    colorize = bool(cfg["display"].get("colorize", False))
    group_view = None  # g 键：None=全部，否则当前分组名
    lang_state = lang(lang_code if lang_code is not None else cfg["display"].get("lang", "en"))
    tr = lang_state["t"]

    # 先确认有终端可用：不是终端（重定向 / 管道 / CI 里跑）就别白跑一趟网络，
    # 单键输入也无从谈起 —— 说清楚就退出，别甩 termios 的原始 traceback
    try:
        fd = sys.stdin.fileno()
        old_tty = termios.tcgetattr(fd)
    except (termios.error, ValueError, OSError):
        print(tr("not_a_tty"))
        raise SystemExit(1)

    # 再拉数据，进备屏前备好（避免用户看到 Loading… 后卡住）
    initial = fetch(fetch_codes)
    offline = initial is None
    if initial is None:
        stocks_cache, indices_cache = [], []
    else:
        stocks_cache = [s for s in initial if s["code"] in watchlist_set]
        indices_cache = [s for s in initial if s["code"] in index_set]
    last_refresh = datetime.now().timestamp()

    try:
        _setup_tty(fd)

        with Live(auto_refresh=False, screen=True) as live:
            # 进入备屏后立即渲染已有数据
            ts = datetime.now().strftime("%H:%M:%S")
            # dirty = 需要重绘。行情每 interval 秒才刷一次，键盘也只在有输入时
            # 才有变化 —— 没变化就不重绘：备屏每次重绘都要重写整屏字节，
            # 原来每 0.5s 一次的无谓重绘是终端流量的大头。
            dirty = True
            prev_after = not _in_session()
            live.update(
                _build_view(
                    _group_filter(stocks_cache, groups, group_view), holdings, mode,
                    prev_after, offline, ts, tr, show_help, colorize, group_view,
                    bool(group_names), indices_cache,
                    _portfolio_value(stocks_cache, holdings),
                ),
                refresh=True,
            )
            dirty = False

            while True:
                # ── 键盘 ──
                key = _read_key(fd)
                if key == "q" or key == "\x03":  # q / Ctrl+C
                    break
                if key == "b":
                    boss_mode = not boss_mode
                    if boss_mode:
                        boss.reset()
                    dirty = True
                if key == "t":
                    # 默认全列，按 t 逐层收起：4 → 3 → 2 → 1 → 0 → 4 循环
                    mode = (mode - 1) % _DISPLAY_MODES
                    dirty = True
                if key == "g":  # 分组循环：全部 → 组1 → … → 组n → 全部
                    if group_names:
                        if group_view is None:
                            group_view = group_names[0]
                        else:
                            idx = group_names.index(group_view)
                            if idx + 1 < len(group_names):
                                group_view = group_names[idx + 1]
                            else:
                                group_view = None
                        dirty = True
                if key == "l":  # 中英切换（会话内，不持久化）
                    lang_state = lang("zh" if lang_state["code"] == "en" else "en")
                    tr = lang_state["t"]
                    dirty = True
                if key == "h":  # 快捷键提示开关
                    show_help = not show_help
                    dirty = True
                if key == "c":  # 彩色/单色切换
                    colorize = not colorize
                    dirty = True
                force = key == "r"
                if force:
                    dirty = True

                # ── boss 模式（跳过行情渲染） ──
                if boss_mode:
                    live.update(boss.render(tr), refresh=True)
                    continue

                # ── 行情 ──
                now = datetime.now()
                after = not _in_session()
                elapsed = now.timestamp() - last_refresh

                # 状态栏的「最近刷新」是**上次取到数据的时刻**，不是当前墙上时间：
                # 两者混同会让状态栏显示的时间比数据新最多一个刷新周期。
                if force or (not after and elapsed >= interval):
                    result = fetch(fetch_codes)
                    ts = now.strftime("%H:%M:%S")
                    dirty = True
                    if result is None:
                        offline = True
                    else:
                        offline = False
                        stocks_cache = [s for s in result if s["code"] in watchlist_set]
                        indices_cache = [s for s in result if s["code"] in index_set]
                    last_refresh = now.timestamp()

                if after != prev_after:  # 开市 / 休市切换：状态栏文案要换
                    prev_after = after
                    dirty = True

                if dirty:
                    live.update(
                        _build_view(
                            _group_filter(stocks_cache, groups, group_view), holdings, mode,
                            after, offline, ts, tr, show_help, colorize, group_view,
                            bool(group_names), indices_cache,
                            # 占比的分母取**全量组合**市值（未按分组过滤）：
                            # 占比回答的是「占整个组合多少」，切分组时数字不该跳
                            _portfolio_value(stocks_cache, holdings),
                        ),
                        refresh=True,
                    )
                    dirty = False
    except KeyboardInterrupt:
        pass
    finally:
        # 恢复终端
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_tty)
        except (ValueError, termios.error, OSError):
            pass
