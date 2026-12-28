# -*- coding: utf-8 -*-
"""
palmmusic 每日自动一期：
  1. 从 queue.json 取下一位歌手/歌曲
  2. iTunes 接口取元数据 + 封面
  3. DeepSeek 按固定文风写稿
  4. 套模板生成 site/issue-NNN.html，并更新 site/index.html
  5. 通过 QQ 邮箱 SMTP 发给 MAIL_TO 里的所有人
  6. 更新 state.json（下一期编号、队列位置）
"""

import os
import json
import base64
import smtplib
import urllib.request
import urllib.parse
import html as _html
from email.mime.text import MIMEText
from email.header import Header
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(ROOT, "site")
CST = timezone(timedelta(hours=8))


# ---------------- 工具 ----------------
def http_json(url, payload=None, headers=None, timeout=60):
    data = None
    h = {"User-Agent": "Mozilla/5.0 palmmusic/1.0"}
    if headers:
        h.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def http_bytes(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def esc(s):
    return _html.escape(str(s or ""), quote=True)


def fmt_duration(ms):
    if not ms:
        return ""
    s = int(ms) // 1000
    return f"{s // 60}:{s % 60:02d}"


# ---------------- 数据 ----------------
def itunes_lookup(artist, title):
    q = urllib.parse.urlencode({"term": f"{artist} {title}", "entity": "song", "limit": 25})
    data = http_json("https://itunes.apple.com/search?" + q)
    results = data.get("results", [])
    if not results:
        raise RuntimeError(f"iTunes 没找到：{artist} - {title}")

    def norm(s):
        return (s or "").lower().strip()

    # 打分选最匹配的：歌名越准分越高，原版（没有 Remix/feat 字样）优先
    best, best_score = None, -1
    for r in results:
        tn = norm(r.get("trackName"))
        an = norm(r.get("artistName"))
        score = 0
        if tn == norm(title):
            score += 6
        elif norm(title) in tn:
            score += 2
        if an == norm(artist):
            score += 4
        elif norm(artist) in an:
            score += 1
        if "remix" in tn or "feat" in tn:
            score -= 2
        if score > best_score:
            best_score, best = score, r
    pick = best
    if pick is None:
        raise RuntimeError(f"iTunes 没找到：{artist} - {title}")

    art = pick.get("artworkUrl100", "").replace("100x100bb", "600x600bb")
    return {
        "title": pick.get("trackName") or title,
        "artist": pick.get("artistName") or artist,
        "album": pick.get("collectionName") or "",
        "year": (pick.get("releaseDate") or "")[:4],
        "duration": fmt_duration(pick.get("trackTimeMillis")),
        "genre": pick.get("primaryGenreName") or "",
        "artwork": art,
        "itunes_url": pick.get("trackViewUrl") or "",
    }


def ask_deepseek(song, meta):
    api_key = os.environ["DEEPSEEK_API_KEY"]

    system = (
        "你是音乐刊物 palmmusic 的编辑，为读者写单曲乐评。\n"
        "文风要求（必须遵守）：说明文/议论文，客观、信息密度高；"
        "不用比喻、拟人、排比、破折号抒情；不写空洞赞美；让读者自己判断。\n"
        "事实要求：只写你确定的事实。不确定的具体数据（BPM、调式、采样来源、乐评评分、榜单名次）一律不写；"
        "不要编造引用和数字。\n"
        "只输出一个 JSON 对象，结构如下：\n"
        '{\n'
        '  "lead": "导语，1 段，说明这首歌为什么值得讨论",\n'
        '  "background": ["背景段落 1", "背景段落 2"],\n'
        '  "arrangement": ["编曲段落 1", "编曲段落 2"],\n'
        '  "vocal": ["演唱与制作段落 1", "演唱与制作段落 2"],\n'
        '  "reception": ["评价段落，1-2 段"],\n'
        '  "closing": ["一句话收尾"],\n'
        '  "extend": ["延伸听什么，1 段"],\n'
        '  "sources": "资料：iTunes 元数据、公开信息"\n'
        '}\n'
        "每段 80-200 字，用中文，纯文本，不要 HTML。"
    )

    user = (
        f"本期歌曲：{meta['title']} — {meta['artist']}\n"
        f"专辑：{meta['album']}｜年份：{meta['year']}｜时长：{meta['duration']}｜流派：{meta['genre']}\n"
        f"（队列里登记的是：{song.get('artist')} — {song.get('title')}）\n"
        "请按结构写这一期的乐评 JSON。"
    )

    resp = http_json(
        "https://api.deepseek.com/chat/completions",
        payload={
            "model": "deepseek-chat",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.6,
            "response_format": {"type": "json_object"},
        },
        headers={"Authorization": "Bearer " + api_key},
        timeout=180,
    )
    content = resp["choices"][0]["message"]["content"]
    return json.loads(content)


# ---------------- 页面模板 ----------------
PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>palmmusic · __TITLE__</title>
</head>
<body style="margin:0;padding:0;background:#ffe9d8;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
       style="background-color:#ffe9d8;background-image:linear-gradient(180deg,#fff0e2 0%,#ffdfcc 100%);">
<tr><td align="center" style="padding:30px 12px;">
  <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
         style="width:600px;max-width:600px;background:#fffdf9;
                font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',Arial,sans-serif;">
    <tr>
      <td bgcolor="#ff8aa8" style="background-color:#ff8aa8;
                 background-image:linear-gradient(120deg,#ff7ba9 0%,#ff9e6d 52%,#ffd08a 100%);
                 padding:22px 40px 20px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
          <tr>
            <td valign="bottom" style="font-size:20px;font-weight:800;color:#2b0d2e;letter-spacing:0.04em;padding-bottom:8px;">palmmusic</td>
            <td align="right" valign="bottom" style="font-size:54px;line-height:0.9;font-weight:800;color:#2b0d2e;letter-spacing:-0.04em;">__ISSUE__</td>
          </tr>
        </table>
      </td>
    </tr>
    <tr>
      <td style="padding:32px 40px 0;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
          <tr>
            <td width="176" valign="top" style="padding-right:22px;">
              <img src="__COVER__" width="176" alt="__TITLE__ 封面" style="display:block;width:176px;max-width:176px;height:auto;border-radius:8px;">
            </td>
            <td valign="top">
              <div style="font-size:34px;line-height:1.12;font-weight:800;color:#1a1512;letter-spacing:-0.8px;">__TITLE__</div>
              <div style="font-size:15px;font-weight:800;color:#d9335e;margin-top:11px;">__ARTIST__</div>
              <div style="font-size:12.5px;line-height:1.85;color:#8a7a72;margin-top:12px;">__YEAR__　·　__ALBUM__<br>__DURATION__　·　__GENRE__</div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
    <tr>
      <td style="padding:26px 40px 0;">
        <div style="font-size:15px;line-height:1.9;color:#2a2422;">__LEAD__</div>
      </td>
    </tr>
__SECTIONS__
    <tr>
      <td style="padding:30px 40px 0;">
        <div style="border-top:1px solid #f0dccb;padding-top:17px;font-size:12.5px;line-height:1.95;color:#6b5c53;">__SOURCES__</div>
      </td>
    </tr>
    <tr>
      <td style="padding:30px 40px 38px;">
        <div style="border-top:1px solid #f0dccb;padding-top:16px;font-size:11.5px;line-height:1.9;color:#a89187;">
          文 / palmmusic　·　__DATE__<br>
          你收到这封邮件，是因为订阅了 palmmusic。<br>
          往期：<a href="issue-001.html" style="color:#d9335e;text-decoration:underline;">001</a>
        </div>
      </td>
    </tr>
  </table>
</td></tr>
</table>
</body>
</html>"""

SECTION = (
    '<tr><td style="padding:26px 40px 0;">'
    '<div style="font-size:15px;font-weight:800;color:#d9335e;letter-spacing:0.05em;margin-bottom:11px;">__HEAD__</div>'
    "__BODY__"
    "</td></tr>"
)

PARA = '<div style="font-size:15px;line-height:1.9;color:#2a2422;margin-bottom:11px;">__P__</div>'


def as_list(v):
    """AI 有时把该是数组的字段写成了一整个字符串；统一成字符串列表。"""
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v.strip() else []
    if isinstance(v, list):
        return [str(x) for x in v if str(x).strip()]
    return [str(v)]


def build_html(issue_no, meta, content, cover_data_uri, date_str):
    lead = content.get("lead", "")
    if isinstance(lead, list):
        lead = "\n".join(str(x) for x in lead)
    secs = [
        ("一　背景", as_list(content.get("background"))),
        ("二　编曲", as_list(content.get("arrangement"))),
        ("三　演唱与制作", as_list(content.get("vocal"))),
        ("四　评价", as_list(content.get("reception"))),
        ("五　一句话", as_list(content.get("closing"))),
        ("六　延伸", as_list(content.get("extend"))),
    ]
    parts = []
    for head, paras in secs:
        if not paras:
            continue
        body = "".join(PARA.replace("__P__", esc(p)) for p in paras)
        parts.append(SECTION.replace("__HEAD__", esc(head)).replace("__BODY__", body))
    sections_html = "\n".join(parts)

    out = (
        PAGE_TEMPLATE
        .replace("__ISSUE__", f"{issue_no:03d}")
        .replace("__TITLE__", esc(meta["title"]))
        .replace("__ARTIST__", esc(meta["artist"]))
        .replace("__YEAR__", esc(meta["year"]))
        .replace("__ALBUM__", esc(meta["album"]))
        .replace("__DURATION__", esc(meta["duration"]))
        .replace("__GENRE__", esc(meta["genre"]))
        .replace("__COVER__", cover_data_uri)
        .replace("__LEAD__", esc(lead))
        .replace("__SECTIONS__", sections_html)
        .replace("__SOURCES__", esc(content.get("sources", "资料：iTunes 元数据、公开信息")))
        .replace("__DATE__", esc(date_str))
    )
    return out


# ---------------- 发信 ----------------
def send_mail(subject, html_body):
    user = os.environ["MAIL_USER"]
    pwd = os.environ["MAIL_PASS"]
    receivers = [x.strip() for x in os.environ["MAIL_TO"].split(",") if x.strip()]
    if not receivers:
        raise RuntimeError("MAIL_TO 是空的")

    msg = MIMEText(html_body, "html", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = user
    msg["To"] = ", ".join(receivers)

    server = smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=60)
    server.login(user, pwd)
    for to in receivers:
        server.sendmail(user, [to], msg.as_string())
        print("已发送 ->", to)
    server.quit()


# ---------------- 主流程 ----------------
def main():
    with open(os.path.join(ROOT, "queue.json"), encoding="utf-8") as f:
        queue = json.load(f)
    with open(os.path.join(ROOT, "state.json"), encoding="utf-8") as f:
        state = json.load(f)

    idx = state["queue_index"] % len(queue)
    issue_no = state["next_issue"]
    song = queue[idx]
    print(f"第 {issue_no:03d} 期 -> {song['artist']} — {song['title']}")

    meta = itunes_lookup(song["artist"], song["title"])
    print("元数据:", json.dumps(meta, ensure_ascii=False))

    # 封面下载并内嵌，邮件里离线也能显示
    cover_uri = ""
    try:
        cover_bytes = http_bytes(meta["artwork"])
        cover_uri = "data:image/jpeg;base64," + base64.b64encode(cover_bytes).decode()
        print("封面已内嵌，", len(cover_bytes), "bytes")
    except Exception as e:
        print("封面下载失败，用外链:", e)
        cover_uri = meta["artwork"]

    content = ask_deepseek(song, meta)
    date_str = datetime.now(CST).strftime("%Y 年 %m 月 %d 日")
    page = build_html(issue_no, meta, content, cover_uri, date_str)

    os.makedirs(SITE, exist_ok=True)
    issue_path = os.path.join(SITE, f"issue-{issue_no:03d}.html")
    with open(issue_path, "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(SITE, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    print("页面已生成:", issue_path)

    subject = f"{meta['title']} — {meta['artist']} ｜ palmmusic {issue_no:03d}"
    send_mail(subject, page)
    print("邮件已发出")

    state["next_issue"] = issue_no + 1
    state["queue_index"] = (idx + 1) % len(queue)
    with open(os.path.join(ROOT, "state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    print("state 已更新:", state)


if __name__ == "__main__":
    main()
