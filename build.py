#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 data.json 的数据注入 index.tpl.html，生成可双击打开的 index.html。
用法：python3 build.py
说明：index.html 自带一份数据快照，双击（file://）也能正常显示；
      放在线上时会自动去读 data.json，拿到更新后的数据覆盖快照。
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
data = json.loads((BASE / "data.json").read_text(encoding="utf-8"))
tpl = (BASE / "index.tpl.html").read_text(encoding="utf-8")

if "/*__DATA__*/null" not in tpl:
    raise SystemExit("模板里找不到注入点 /*__DATA__*/null")

out = tpl.replace(
    "/*__DATA__*/null",
    json.dumps(data, ensure_ascii=False, separators=(",", ":")),
)
(BASE / "index.html").write_text(out, encoding="utf-8")
print(f"OK 门店 {len(data['stores'])} 家 / 评价 {len(data['comments'])} 条 -> index.html "
      f"({len(out)} 字节)")
