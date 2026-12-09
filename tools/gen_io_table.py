#!/usr/bin/env python3
"""从 gateway/devices.py 生成 IO 点位表（Markdown + CSV）。

点表只有一处定义，文档由脚本产出——避免代码和文档各写一份
然后慢慢对不上。

  python tools/gen_io_table.py            # 打印到 stdout
  python tools/gen_io_table.py --write    # 写入 docs/io-table.md 和 docs/io-table.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway.devices import SLAVES, point_summary   # noqa: E402


def build_rows() -> list[dict]:
    rows = []
    for s in SLAVES:
        for a in s.analogs:
            rows.append({
                "从站": s.unit, "设备": s.name, "分区": s.area,
                "分区号": s.area_slug, "类型": "AI", "通道": a.key,
                "名称": a.name, "单位": a.unit, "寄存器": a.reg,
                "缩放": a.scale, "下限": a.lo, "上限": a.hi,
                "典型值": a.nominal,
            })
        for bit, name in sorted(s.di_bits.items()):
            rows.append({
                "从站": s.unit, "设备": s.name, "分区": s.area,
                "分区号": s.area_slug, "类型": "DI", "通道": f"X{bit // 8}.{bit % 8}",
                "名称": name, "单位": "-", "寄存器": s.status_reg,
                "缩放": "-", "下限": "-", "上限": "-", "典型值": "-",
            })
        for coil, name in sorted(s.do_names.items()):
            rows.append({
                "从站": s.unit, "设备": s.name, "分区": s.area,
                "分区号": s.area_slug, "类型": "DO", "通道": f"Q{coil // 8}.{coil % 8}",
                "名称": name, "单位": "-", "寄存器": s.coil_base + coil,
                "缩放": "-", "下限": "-", "上限": "-", "典型值": "-",
            })
    return rows


def to_markdown(rows: list[dict], stat: dict) -> str:
    out = io.StringIO()
    out.write("# IO 点位表\n\n")
    out.write("> 本文件由 `tools/gen_io_table.py` 从 `gateway/devices.py` 自动生成，请勿手改。\n\n")
    out.write(f"**合计 {stat['total']} 点**：DI {stat['DI']} / DO {stat['DO']} / AI {stat['AI']}\n\n")

    for unit in sorted({r["从站"] for r in rows}):
        sub = [r for r in rows if r["从站"] == unit]
        head = sub[0]
        out.write(f"## 从站 {unit} · {head['设备']}（{head['分区']}）\n\n")
        out.write("| 类型 | 通道 | 名称 | 单位 | 寄存器 | 量程 / 备注 |\n")
        out.write("|---|---|---|---|---|---|\n")
        for r in sub:
            if r["类型"] == "AI":
                rng = f"{r['下限']} ~ {r['上限']}（典型 {r['典型值']}），÷{r['缩放']}"
            elif r["类型"] == "DI":
                rng = f"状态字 bit，寄存器 {r['寄存器']}"
            else:
                rng = f"线圈 {r['寄存器']}"
            out.write(f"| {r['类型']} | `{r['通道']}` | {r['名称']} | {r['单位']} "
                      f"| {r['寄存器']} | {rng} |\n")
        out.write("\n")
    return out.getvalue()


def to_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="写入 docs/")
    args = ap.parse_args()

    rows = build_rows()
    stat = point_summary()
    md = to_markdown(rows, stat)

    if not args.write:
        print(md)
        return 0

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(os.path.join(root, "docs"), exist_ok=True)
    with open(os.path.join(root, "docs", "io-table.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    with open(os.path.join(root, "docs", "io-table.csv"), "w", encoding="utf-8",
              newline="") as f:
        f.write(to_csv(rows))
    print(f"已生成 docs/io-table.md（{len(rows)} 行）与 docs/io-table.csv")
    print(f"点位统计：{stat}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
