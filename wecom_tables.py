#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从企业微信智能表格读取两块内容，供大屏展示：

1) 「豫膳煌门店评价表」——门店私域评价，每个门店一个子表；后期新增门店子表会自动纳入
2) 「群问题追踪台账」——群问题清单与闭环状态

只读不写。wecom-cli 授权失效或接口报错时返回 None，由调用方保留上次数据。
"""
import json
import subprocess
import time
from datetime import datetime

# 豫膳煌门店评价表（多门店子表，后期会继续加）
DOC_REVIEW = "s3_AYsAvAYQAJ8CNy5KID6HjQ1ulMZFu"
# 群问题追踪台账
DOC_ISSUE = "s3_AD8AJHjDABECNyR6zMEuNTPWEbcHp_a"
ISSUE_SHEET = "问题清单"

STATUS_KEYS = ["待认领", "处理中", "待确认", "已闭环"]


def cli(args, timeout=60, retries=2):
    """调 wecom-cli 并解析 JSON 输出（输出前面会带身份上下文，取第一个 { 起）。
    接口偶发限流/空返回，失败重试，最多 retries 次。"""
    for attempt in range(retries + 1):
        try:
            p = subprocess.run(["wecom-cli"] + args, capture_output=True,
                               text=True, timeout=timeout)
        except Exception:
            p = None
        out = ((p.stdout if p else "") or "").strip()
        i = out.find("{")
        if i >= 0:
            try:
                d = json.loads(out[i:])
                if d.get("errcode") in (0, None) and d.get("records") is not None or \
                   d.get("sheets") is not None:
                    return d
            except Exception:
                pass
        if attempt < retries:
            time.sleep(2)
    return None


def txt(v):
    """智能表格字段值 → 纯文本"""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        parts = []
        for x in v:
            if isinstance(x, dict):
                t = x.get("text") or x.get("name") or x.get("title") or ""
                if t:
                    parts.append(str(t))
            elif x:
                parts.append(str(x))
        return " ".join(parts).strip()
    if isinstance(v, dict):
        return str(v.get("text") or v.get("name") or "").strip()
    return str(v).strip()


def stars(v):
    """『☆☆☆☆』→ 4；无值返回 None"""
    s = txt(v)
    if not s:
        return None
    n = s.count("☆") + s.count("★")
    return n if n else None


def dt(v):
    """提交时间 / 提出时间 → YYYY-MM-DD"""
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        try:
            n = float(v)
            if n > 1e11:
                n /= 1000.0
            return datetime.fromtimestamp(n).strftime("%Y-%m-%d")
        except Exception:
            return ""
    s = str(v).strip()
    return s[:10] if len(s) >= 10 else s


def fetch_reviews():
    """遍历评价表下所有门店子表，返回 {sheets:[...], captured:...}"""
    d = cli(["smartsheet", "sheets", "list", "--json",
             json.dumps({"docid": DOC_REVIEW})])
    if not d:
        return None
    sheets = [s for s in (d.get("sheets") or [])
              if (s.get("type") == "smartsheet")]
    if not sheets:
        return None
    out = []
    for s in sheets:
        title = s.get("title") or s.get("sheet_title") or ""
        recs = cli(["smartsheet", "records", "list", "--json",
                    json.dumps({"docid": DOC_REVIEW, "sheet_title": title,
                                "limit": 60})])
        items = []
        for r in (recs or {}).get("records") or []:
            f = r.get("values") or r.get("fields") or {}
            it = {
                "product": stars(f.get("产品评分")),
                "service": stars(f.get("服务评分")),
                "overall": stars(f.get("单选")),
                "dish": txt(f.get("问题餐品"))[:20],
                "text": txt(f.get("顾客留言"))[:90],
                "at": dt(f.get("提交时间") or r.get("create_time")),
            }
            if it["product"] or it["service"] or it["text"]:
                items.append(it)
        items.sort(key=lambda x: x.get("at") or "", reverse=True)
        prod = [i["product"] for i in items if i["product"]]
        serv = [i["service"] for i in items if i["service"]]
        out.append({
            "table": title,
            "store": title.replace("豫膳煌", "").strip("（）() "),
            "count": len(items),
            "avg_product": round(sum(prod) / len(prod), 2) if prod else None,
            "avg_service": round(sum(serv) / len(serv), 2) if serv else None,
            "bad": len([i for i in items if (i["product"] or 5) <= 3]),
            "items": items[:6],
            "total_items": len(items),
        })
    return {"captured": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "sheets": out}


def fetch_issues():
    """读取问题清单，按状态统计"""
    recs = cli(["smartsheet", "records", "list", "--json",
                json.dumps({"docid": DOC_ISSUE, "sheet_title": ISSUE_SHEET,
                            "limit": 80})])
    if not recs:
        return None
    items = []
    for r in recs.get("records") or []:
        f = r.get("values") or r.get("fields") or {}
        items.append({
            "id": txt(f.get("问题编号")),
            "summary": txt(f.get("问题摘要"))[:80],
            "owner": txt(f.get("责任人")),
            "status": txt(f.get("状态")) or "待定",
            "due": dt(f.get("截止日")),
            "src": txt(f.get("来源群")),
            "at": dt(f.get("提出时间") or r.get("create_time")),
            "cat": txt(f.get("分类")),
        })
    items.sort(key=lambda x: x.get("at") or "", reverse=True)
    by = {}
    for k in STATUS_KEYS:
        by[k] = 0
    for i in items:
        by[i["status"]] = by.get(i["status"], 0) + 1
    today = datetime.now().strftime("%Y-%m-%d")
    for i in items:
        i["late"] = bool(i["due"] and i["due"] < today and i["status"] not in ("已闭环",))
    return {"captured": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "total": len(items), "by_status": by, "items": items}


if __name__ == "__main__":
    r = fetch_reviews()
    s = fetch_issues()
    print(json.dumps({"private_reviews": r, "issues": s},
                     ensure_ascii=False, indent=2)[:2000])
