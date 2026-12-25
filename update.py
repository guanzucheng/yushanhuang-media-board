#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""豫膳煌新媒体追踪大屏 · 每日更新脚本（纯标准库，无第三方依赖）

做四件事：
1) 抓 4 个门店账号的抖音公开资料（作品数 / 累计获赞 / 关注数）
2) 与上一次快照比对，得出「今日变更」
3) 更新 data.json 并重建 index.html
4) 推送 GitHub（有变化才提交），并把摘要发到企业微信运营小群

手动运行：python3 update.py
自动运行：由 launchd 每天 10:00 触发（见 定时任务安装.md）
"""

import gzip
import http.client
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime

HOME = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data.json")
BUILD = os.path.join(BASE, "build.py")
TOKEN_FILE = os.path.join(HOME, ".yushanhuang-token")
PUSH_CONF = os.path.join(BASE, "push_config.json")
REPO = "guanzucheng/yushanhuang-media-board.git"

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
      "Mobile/15E148 Safari/604.1")


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def fetch_account(sec_uid):
    """返回抖音账号公开资料 dict，失败返回 None"""
    if not sec_uid:
        return None
    url = ("https://www.iesdouyin.com/web/api/v2/user/info/?sec_uid="
           + urllib.parse.quote(sec_uid))
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = json.loads(r.read().decode("utf-8", "ignore"))
        return body.get("user_info") or None
    except Exception as e:
        log(f"  抓取失败 sec_uid={sec_uid[:12]}… {type(e).__name__}: {e}")
        return None


PC_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
         "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def fetch_dp(uuid):
    """大众点评商户公开页（免登录头部数据）。失败返回 None"""
    if not uuid:
        return None
    url = f"https://m.dianping.com/shop/{uuid}"
    req = urllib.request.Request(url, headers={
        "User-Agent": PC_UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "gzip",
    })
    raw = b""
    enc = ""
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            enc = r.headers.get("Content-Encoding", "") or ""
            raw = r.read()
    except http.client.IncompleteRead as e:
        raw = e.partial
    except Exception as e:
        log(f"  点评抓取失败 {uuid[:10]}… {type(e).__name__}: {e}")
        return None
    if "gzip" in enc and raw:
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    h = raw.decode("utf-8", "ignore")
    out = {}
    m = re.search(r'"shopPowerRate":"([0-9.]+)"', h)
    if m:
        out["rating"] = float(m.group(1))
    m = re.search(r'"avgPrice":([0-9]+)', h)
    if m:
        out["price"] = int(m.group(1))
    m = re.search(r'"scoreTextList":\[([^\]]*)\]', h)
    if m:
        parts = [p.replace(":", " ") for p in re.findall(r'"([^"]+)"', m.group(1))]
        if parts:
            out["sub"] = " · ".join(parts)
    m = re.search(r'"bizStatus":"([^"]+)"', h)
    if m:
        out["biz"] = m.group(1)
    m = re.search(r'"picCount":([0-9]+)', h)
    if m:
        out["pics"] = int(m.group(1))
    return out or None


def to_int(v):
    try:
        return int(str(v).replace(",", "").strip())
    except Exception:
        return None


def load_token():
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def run_git(args):
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    p = subprocess.run(["git"] + args, cwd=BASE, env=env,
                       capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def wecom_push(webhook, lines):
    if not webhook:
        return
    payload = {"msgtype": "markdown",
               "markdown": {"content": "\n".join(lines)}}
    req = urllib.request.Request(
        webhook,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            log(f"企微推送 {r.status}")
    except Exception as e:
        log(f"企微推送失败 {type(e).__name__}: {e}")


def push_via_api(token, files, message):
    """GitHub 网页 API 上传（本机 git https 连不上 github.com 时的兜底）"""
    import base64
    done = []
    headers = {"Authorization": f"token {token}",
               "Accept": "application/vnd.github+json",
               "User-Agent": "ysh-board"}
    for path in files:
        full = os.path.join(BASE, path)
        if not os.path.exists(full):
            continue
        api = ("https://api.github.com/repos/guanzucheng/"
               f"yushanhuang-media-board/contents/{path}")
        sha = None
        try:
            req = urllib.request.Request(api, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as r:
                sha = json.loads(r.read().decode()).get("sha")
        except Exception:
            pass
        body = {"message": message, "branch": "main",
                "content": base64.b64encode(open(full, "rb").read()).decode()}
        if sha:
            body["sha"] = sha
        try:
            req = urllib.request.Request(api, data=json.dumps(body).encode(),
                                         headers=headers, method="PUT")
            with urllib.request.urlopen(req, timeout=40) as r:
                log(f"  API 上传 {path} {r.status}")
            done.append(path)
        except Exception as e:
            log(f"  API 上传 {path} 失败 {type(e).__name__}: {e}")
    return done


def main():
    with open(DATA, encoding="utf-8") as f:
        data = json.load(f)

    accounts = data.get("accounts", [])
    changes = []
    status = []
    today = datetime.now().strftime("%Y-%m-%d")

    for acc in accounts:
        info = fetch_account(acc.get("sec_uid"))
        if not info:
            continue
        old_works = to_int(acc.get("works"))
        old_likes = to_int(acc.get("likes"))
        new_works = to_int(info.get("aweme_count"))
        new_likes = to_int(info.get("total_favorited"))
        if new_works is not None:
            acc["works"] = new_works
        if new_likes is not None:
            acc["likes"] = new_likes
        if info.get("following_count") is not None:
            acc["following"] = to_int(info["following_count"])
        # 名称同步（改了昵称也能跟上）
        if info.get("nickname"):
            acc["name"] = info["nickname"]

        # —— 账号标签：认证信息 + 简介关键词（抖音不公开垂类/人群标签）——
        ver = (info.get("enterprise_verify_reason")
               or info.get("custom_verify") or "").strip()
        acc["verify"] = ver
        sig = (info.get("signature") or "").replace("\n", " ").strip()
        acc["signature"] = sig[:80]
        auto = list(acc.get("tags_auto") or [])
        if ver:
            auto.append(ver if len(ver) <= 12 else ver[:11] + "…")
        for kw in ("胡辣汤", "金汤", "水煎包", "油馍头", "早餐", "加盟"):
            if kw in sig:
                auto.append(kw)
        seen = set()
        acc["tags_auto"] = [x for x in auto if not (x in seen or seen.add(x))]

        dw = (new_works - old_works) if (new_works is not None and old_works is not None) else 0
        dl = (new_likes - old_likes) if (new_likes is not None and old_likes is not None) else 0
        if dw > 0:
            changes.append(f"**{acc.get('store') or acc.get('name')}** 发了 {dw} 条新作品（累计 {new_works} 条）")
        if dl >= 20:
            changes.append(f"**{acc.get('store') or acc.get('name')}** 新增 {dl} 赞（累计 {new_likes}）")
        status.append((acc.get("store") or acc.get("name"), dw, new_works))
        log(f"{acc.get('name')}: 作品 {old_works}->{new_works}, 赞 {old_likes}->{new_likes}")

    # —— 大众点评门店：手工录入一次，之后每次刷新评分/人均/分项 ——
    for st in data.get("stores", []):
        dp = st.get("dp")
        if not dp or not dp.get("uuid"):
            continue
        info = fetch_dp(dp["uuid"])
        if not info:
            dp["last_error"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            log(f"{st.get('name')}: 点评本次刷新失败，保留上次数据")
            continue
        if "rating" in info:
            st["rating"] = info["rating"]
        if "price" in info:
            st["price"] = info["price"]
        if "sub" in info:
            st["sub"] = info["sub"]
        if "biz" in info:
            dp["biz"] = info["biz"]
        if "pics" in info:
            dp["pics"] = info["pics"]
        dp["captured"] = today
        dp.pop("last_error", None)
        log(f"{st.get('name')}: 点评 评分 {st.get('rating')} / 人均 {st.get('price')}"
            f" / 状态 {info.get('biz','')}")

    # —— 记录当日快照，供大屏「每日更新榜」对比 ——
    snap = {"date": today, "at": datetime.now().strftime("%H:%M"),
            "accounts": {a["id"]: {"works": to_int(a.get("works")),
                                   "likes": to_int(a.get("likes"))}
                         for a in accounts if a.get("id")}}
    hist = [h for h in data.get("history", []) if h.get("date") != today]
    hist.append(snap)
    data["history"] = sorted(hist, key=lambda h: h.get("date", ""))[-90:]

    data.setdefault("meta", {})["updated_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
    data["meta"]["last_check_date"] = today

    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    # 重建 index.html
    rc = subprocess.run([sys.executable, BUILD], cwd=BASE,
                        capture_output=True, text=True).returncode
    log(f"build.py 退出码 {rc}")

    # 推送 GitHub
    token = load_token()
    pushed = False
    if not token:
        log("未找到 token，跳过推送（把 token 粘贴到 ~/.yushanhuang-token 后重跑）")
    else:
        url = f"https://x-access-token:{token}@github.com/{REPO}"
        # 先与远端对齐：如果之前在网页端手动传过文件，避免推送被拒或误删文件
        run_git(["fetch", "-q", url, "main:refs/remotes/origin/main"])
        _, ahead = run_git(["rev-list", "--count", "HEAD..origin/main"])
        if ahead.strip().isdigit() and int(ahead) > 0:
            log(f"远端有 {ahead.strip()} 个新提交，先合并（本地数据优先）")
            run_git(["merge", "-X", "ours", "--no-edit",
                     "origin/main"])
        run_git(["config", "user.name", "guanzucheng"])
        run_git(["config", "user.email", "18538185621@163.com"])
        run_git(["add", "-A"])
        rc_c, out_c = run_git(["commit", "-m", f"每日数据更新 {today}"])
        if rc_c != 0 and "nothing to commit" not in out_c:
            log(f"commit 异常: {out_c[-200:]}")
        # token 只出现在本次推送的命令行里，不写进 .git/config
        rc_p, out_p = run_git(["push", "-q", url, "main"])
        pushed = rc_p == 0
        log("push 成功" if pushed else f"push 失败: {out_p[-300:]}")
        if not pushed:
            log("改用 GitHub API 上传 index.html / data.json")
            done = push_via_api(token, ["index.html", "data.json"],
                                f"每日数据更新 {today}")
            pushed = len(done) == 2
            log("API 上传完成" if pushed else "API 上传未全部成功")

    # 企微通知
    webhook = ""
    try:
        with open(PUSH_CONF, encoding="utf-8") as f:
            webhook = (json.load(f).get("wecom_webhook") or "").strip()
    except Exception:
        pass

    lines = [f"**豫膳煌大屏 · {today}**"]
    up = [x for x in status if x[1] > 0]
    if up:
        lines.append(f"> 今日 {len(up)}/{len(status)} 个账号有新作品")
        lines += [f"> **{n}** 新作品 +{dw}（累计 {w}）" for n, dw, w in up]
    if status:
        idle = [n for n, dw, _ in status if dw <= 0]
        if idle:
            lines.append(f"> 未更新 {len(idle)} 家：{'、'.join(idle)}")
    lines.append(f"> [打开大屏](https://guanzucheng.github.io/yushanhuang-media-board/)")
    wecom_push(webhook, lines)
    log("完成")


if __name__ == "__main__":
    main()
