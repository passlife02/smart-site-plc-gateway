"""命令行入口：不装任何依赖，clone 下来直接跑。

  python -m gateway.cli points            打印 IO 点位表
  python -m gateway.cli sim               只起 6 台仿真从站
  python -m gateway.cli poll              轮询并打印实时数据表
  python -m gateway.cli broker            只起内置 MQTT Broker
  python -m gateway.cli bridge            起采集 + 上云（网关本体）
  python -m gateway.cli demo              一条命令跑完整链路
  python -m gateway.cli history temp      查本地历史
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time

from . import mqtt
from .devices import SLAVES, point_summary
from .poller import Poller
from .simulator import SimFarm
from .store import Store
from .uploader import Uploader

RESET = "\033[0m"
DIM = "\033[2m"
RED = "\033[31m"
GRN = "\033[32m"
YEL = "\033[33m"
CYN = "\033[36m"
BOLD = "\033[1m"


def _c(text: str, color: str) -> str:
    return text if os.name == "nt" and not sys.stdout.isatty() else f"{color}{text}{RESET}"


def cmd_points(args) -> int:
    s = point_summary()
    print(f"\n{BOLD}IO 点位表{RESET}  {DIM}(单一事实来源：gateway/devices.py){RESET}\n")
    print(f"  {'站点':<4} {'名称':<14} {'分区':<12} {'模拟量':<6} {'DI':<4} {'DO':<4} 通道")
    print("  " + "-" * 78)
    for sl in SLAVES:
        keys = ",".join(a.key for a in sl.analogs)
        print(f"  {sl.unit:<6} {sl.name:<14} {sl.area:<12} {len(sl.analogs):<8} "
              f"{len(sl.di_bits):<5} {len(sl.do_names):<4} {keys}")
    print("  " + "-" * 78)
    print(f"  {BOLD}合计{RESET}  DI {s['DI']} / DO {s['DO']} / AI {s['AI']} = {s['total']} 点\n")
    return 0


def _render_table(snap) -> str:
    lines = []
    cur_area = None
    for r in snap.readings:
        if r.area != cur_area:
            cur_area = r.area
            lines.append(f"  {BOLD}{r.area}{RESET}")
        if not r.valid:
            lines.append(f"    {r.name:<10} {RED}通讯故障{RESET}  {DIM}{r.error[:40]}{RESET}")
            continue
        val = f"{r.filtered:>8.2f} {r.unit_str:<6}"
        color = YEL if r.key in ("torque", "wind", "load") else ""
        lines.append(f"    {r.name:<10} {val}{_c('', color)}"
                     f"{DIM}raw={r.raw:<6}{RESET}")
    return "\n".join(lines)


def cmd_poll(args) -> int:
    p = Poller(filter_k=args.k)
    for i in range(args.cycles or 10**9):
        snap = p.cycle()
        print(f"\n{BOLD}周期 {snap.stats['cycle']}{RESET}  "
              f"{DIM}{snap.stats['cost_ms']} ms · 错误 {snap.stats['errors']}{RESET}")
        print(_render_table(snap))
        if snap.alarms:
            for a in snap.alarms:
                print(f"  {RED}▲ 报警{RESET} {a}")
        if snap.interlocks:
            for i2 in snap.interlocks:
                print(f"  {RED}✖ 联锁{RESET} {i2}")
        print(f"  {GRN}输出{RESET} 起升={'通' if snap.outputs.get('hoist_enable') else '禁'} "
              f"变幅={'通' if snap.outputs.get('trolley_enable') else '禁'}")
        if args.cycles and i + 1 >= args.cycles:
            break
        time.sleep(args.interval)
    return 0


def cmd_sim(args) -> int:
    farm = SimFarm(base_port=args.port)
    farm.start()
    lo, hi = farm.port(1), farm.port(len(farm.servers))
    print(f"{GRN}仿真农场已启动{RESET}  6 台从站  端口 {lo}-{hi}")
    print(f"{DIM}Ctrl+C 退出{RESET}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        farm.stop()
    return 0


def cmd_broker(args) -> int:
    b = mqtt.Broker(host=args.host, port=args.port)
    b.start()
    print(f"{GRN}MQTT Broker 已启动{RESET}  {args.host}:{b.port}")
    b.on_message = lambda m: print(f"{DIM}PUBLISH {m.topic} ({len(m.payload)} B){RESET}")
    try:
        while True:
            time.sleep(1)
            if int(time.time()) % 10 == 0:
                print(f"{DIM}{b.stats}{RESET}")
                time.sleep(1)
    except KeyboardInterrupt:
        b.stop()
    return 0


def cmd_bridge(args) -> int:
    store = Store(args.db)
    client = mqtt.Client("gateway-" + args.site, args.mqtt_host, args.mqtt_port,
                         max_pending=0)
    up = Uploader(store, client, site=args.site)
    p = Poller(host=args.host, base_port=args.port, filter_k=args.k)
    client.connect()
    print(f"{GRN}网关已启动{RESET}  site={args.site}  序列={args.db}  "
          f"MQTT={args.mqtt_host}:{args.mqtt_port}")
    n = up.flush_spool()
    if n:
        print(f"{YEL}补传积压 {n} 条{RESET}")
    try:
        while True:
            snap = p.cycle()
            ok = up.push(snap)
            flag = f"{GRN}↑{RESET}" if ok else f"{RED}×{RESET}"
            alarms = f" {RED}{len(snap.alarms)} 报警{RESET}" if snap.alarms else ""
            print(f"{flag} #{snap.stats['cycle']:<5} {snap.stats['cost_ms']:>6} ms"
                  f"{alarms}  spool={store.spool_size()}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        up.publish_offline()
        store.close()
    return 0


def cmd_demo(args) -> int:
    """一条命令跑通：仿真从站 → 采集 → MQTT → 订阅端打印。"""
    print(f"{BOLD}=== 智慧工地网关 · 端到端演示 ==={RESET}\n")
    farm = SimFarm(base_port=args.port)
    farm.start()
    ports = [farm.port(u) for u in sorted(farm.servers)]
    print(f"{GRN}[1/4]{RESET} 仿真从站已起，端口 {ports[0]}-{ports[-1]}")

    broker = mqtt.Broker(port=0)
    broker.start()
    print(f"{GRN}[2/4]{RESET} 内置 MQTT Broker 已起，端口 {broker.port}")

    seen: list[str] = []
    sub = mqtt.Client("demo-sub", port=broker.port)
    sub.connect()
    sub.subscribe("site/#", handler=lambda m: seen.append(m.topic))
    sub.start()
    print(f"{GRN}[3/4]{RESET} 订阅端已连，订阅 site/#")

    store = Store(args.db)
    client = mqtt.Client("gateway-demo", port=broker.port, max_pending=0)
    up = Uploader(store, client, site=args.site)
    poller = Poller(host="127.0.0.1", base_port=args.port, filter_k=args.k)
    print(f"{GRN}[4/4]{RESET} 网关已起，序列 {args.db}\n")

    for i in range(args.cycles):
        snap = poller.cycle()
        ok = up.push(snap)
        top = ", ".join(sorted(set(t.split("/")[-1] for t in seen))[:8])
        print(f"  周期{snap.stats['cycle']:<3} 读数{len(snap.readings):<3} "
              f"耗时{snap.stats['cost_ms']:>6}ms  {'↑' if ok else '×'}  "
              f"累计主题{len(seen):<4} 报警{len(snap.alarms)}")
        if snap.alarms:
            print(f"       {RED}{'；'.join(snap.alarms)}{RESET}")
        if snap.interlocks:
            print(f"       {RED}{'；'.join(snap.interlocks)}{RESET}")
        time.sleep(args.interval)

    print(f"\n最新快照点位：{', '.join(list(store.latest()['points'])[:10])}…")
    print(f"历史条数：temp={len(store.history('temp'))} 条")
    print(f"Broker 统计：{broker.stats}")
    print(f"客户端统计：{client.stats}")
    farm.stop()
    broker.stop()
    store.close()
    return 0


def cmd_history(args) -> int:
    st = Store(args.db)
    rows = st.history(args.key, args.limit)
    if not rows:
        print("没有历史数据")
        return 0
    print(f"{BOLD}{args.key}{RESET} 最近 {len(rows)} 条")
    for ts, v in rows[-20:]:
        bar = "█" * max(1, int(v / max(1e-6, max(r[1] for r in rows)) * 40))
        print(f"  {time.strftime('%H:%M:%S', time.localtime(ts))}  {v:>8.2f}  {bar}")
    st.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="gateway", description="智慧工地 PLC 数据网关")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("points", help="打印 IO 点位表")
    sp.set_defaults(func=cmd_points)

    sp = sub.add_parser("sim", help="只起仿真从站")
    sp.add_argument("--port", type=int, default=5020)
    sp.set_defaults(func=cmd_sim)

    sp = sub.add_parser("poll", help="轮询并打印实时数据")
    sp.add_argument("--cycles", type=int, default=0)
    sp.add_argument("--interval", type=float, default=1.0)
    sp.add_argument("--k", type=float, default=0.25)
    sp.set_defaults(func=cmd_poll)

    sp = sub.add_parser("broker", help="只起 MQTT Broker")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=1883)
    sp.set_defaults(func=cmd_broker)

    sp = sub.add_parser("bridge", help="采集 + 上云")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=5020)
    sp.add_argument("--mqtt-host", default="127.0.0.1")
    sp.add_argument("--mqtt-port", type=int, default=1883)
    sp.add_argument("--site", default="hf-01")
    sp.add_argument("--db", default="smart_site.db")
    sp.add_argument("--interval", type=float, default=1.0)
    sp.add_argument("--k", type=float, default=0.25)
    sp.set_defaults(func=cmd_bridge)

    sp = sub.add_parser("demo", help="端到端演示")
    sp.add_argument("--port", type=int, default=5020)
    sp.add_argument("--site", default="hf-01")
    sp.add_argument("--db", default="demo.db")
    sp.add_argument("--cycles", type=int, default=6)
    sp.add_argument("--interval", type=float, default=0.6)
    sp.add_argument("--k", type=float, default=0.25)
    sp.set_defaults(func=cmd_demo)

    sp = sub.add_parser("history", help="查本地历史")
    sp.add_argument("key")
    sp.add_argument("--db", default="smart_site.db")
    sp.add_argument("--limit", type=int, default=200)
    sp.set_defaults(func=cmd_history)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
