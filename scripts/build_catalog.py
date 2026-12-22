#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_catalog.py
────────────────
森拓实业（Yongchun Centor Trading Co., Ltd）官方網站產生器。只用 Python 標準庫。

讀取 content/products/<slug>.md、content/articles/<slug>.md、content/settings/company.yml
與 scripts/data/categories.json，產出：

  index.html                     首頁（形象、七大類、關於、聯絡）
  products/index.html            產品總覽（七大類）
  category/<slug>/index.html     各分類頁
  product/<slug>/index.html      商品頁（後台新增商品後自動出現）
  about/index.html               關於我們
  contact/index.html             聯絡我們
  articles/index.html            文章列表
  articles/<slug>/index.html     文章頁
  404.html                       ＜找不到頁面＞
  sitemap.xml / robots.txt

用法：
  python3 scripts/build_catalog.py
"""

import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

# ── 常數 ────────────────────────────────────────────────

ROOT = Path(__file__).resolve().parent.parent
CONTENT_DIR = ROOT / "content" / "products"
ARTICLES_DIR = ROOT / "content" / "articles"
SETTINGS_FILE = ROOT / "content" / "settings" / "company.yml"
CATEGORIES_FILE = ROOT / "scripts" / "data" / "categories.json"

BASE_URL = "https://www.centorindustry.com"
BRAND = "Centor"
COMPANY_NAME = "Yongchun Centor Trading Co., Ltd"
PLACEHOLDER = "assets/images/placeholder.svg"
LOGO = "assets/images/logo.png"

def _content_hash(paths):
    """依檔案內容算版本號，CSS 改了網址就變，訪客不會拿到舊快取。"""
    digest = hashlib.md5()
    for rel in sorted(paths):
        path = ROOT / rel
        if path.is_file():
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:10]


CSS_VERSION = _content_hash([
    "assets/css/design-system.css",
    "assets/css/intro.css",
    "assets/css/catalog.css",
])

# 网站图示：档名不变，浏览器会把 favicon 缓存很久，所以在网址后面带内容杂凑
ICON_VERSION = _content_hash([
    "favicon.ico",
    "icon-96.png",
    "icon-192.png",
    "apple-touch-icon.png",
])


def esc(s):
    return html.escape(str(s), quote=True)


def url_path(path):
    """網站絕對路徑（percent-encode），path 不含開頭斜線。"""
    return "/" + quote(path)


# ── frontmatter 解析（簡易 YAML 子集，不依賴外部套件） ──────────

_KEY_RE = re.compile(r"^([A-Za-z_][\w-]*):\s*(.*)$")


def _strip_comment(val):
    return re.sub(r"\s+#.*$", "", val).strip()


def _scalar(val):
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def parse_frontmatter(text):
    """回傳 (dict, body)。支援純量、字串清單、物件清單與 `|` 區塊字串。"""
    text = text.lstrip("\ufeff")   # Windows 編輯器可能存成帶 BOM 的 UTF-8
    if not text.startswith("---"):
        return {}, text.strip()
    lines = text.split("\n")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text.strip()

    data = {}
    cur_list = None
    cur_dict = None
    block_key = None
    block_lines = []

    def close_block():
        while block_lines and not block_lines[-1].strip():
            block_lines.pop()
        data[block_key] = "\n".join(block_lines)

    for raw in lines[1:end]:
        if block_key is not None:
            if not raw.strip():
                block_lines.append("")
                continue
            if len(raw) - len(raw.lstrip(" ")) >= 2:
                block_lines.append(raw[2:])
                continue
            close_block()
            block_key, block_lines = None, []

        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        m = _KEY_RE.match(line)

        if indent == 0 and m:
            key, val = m.group(1), _strip_comment(m.group(2))
            cur_dict = None
            if val.startswith("|"):
                block_key, block_lines = key, []
                cur_list = None
                continue
            if val in ("", "[]"):
                data[key] = []
                cur_list = data[key] if val == "" else None
            else:
                data[key] = _scalar(val)
                cur_list = None
        elif line.startswith("- ") or line == "-":
            if cur_list is None:
                continue
            item = line[1:].strip()
            dm = _KEY_RE.match(item)
            if dm:
                cur_dict = {dm.group(1): _scalar(_strip_comment(dm.group(2)))}
                cur_list.append(cur_dict)
            else:
                cur_dict = None
                if item:
                    cur_list.append(_scalar(_strip_comment(item)))
        elif indent > 0 and m and cur_dict is not None:
            cur_dict[m.group(1)] = _scalar(_strip_comment(m.group(2)))

    # 區塊字串剛好在檔案最後一個欄位時，迴圈結束前還沒有收尾
    if block_key is not None:
        close_block()

    body = "\n".join(lines[end + 1:]).strip()
    return data, body


# ── Markdown → HTML（段落／粗體／清單／子標題） ─────────────────

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_IMG_RE = re.compile(r'!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
_IMG_ESC_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;.*?&quot;)?\)")
_ITALIC_RE = re.compile(r"(?<![\w*])([*_])(?=\S)(.+?)(?<=\S)\1(?![\w*])", re.ASCII)
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_UL_ITEM_RE = re.compile(r"^[-*]\s+")
_OL_ITEM_RE = re.compile(r"^\d+[.、)]\s*")


def _inline(text):
    out = esc(text)
    out = _BOLD_RE.sub(r"<strong>\1</strong>", out)
    out = _ITALIC_RE.sub(r"<em>\2</em>", out)
    out = _IMG_ESC_RE.sub(r'<img src="\2" alt="\1" loading="lazy" decoding="async">', out)
    out = _LINK_RE.sub(r'<a href="\2">\1</a>', out)
    return out


def _list_items(lines, marker_re):
    """把清單區塊拆成項目；項目換行（縮排續行）會接回同一項。

    回傳 None 表示這個區塊不是清單（例如第一行是普通段落）。
    """
    items, current = [], None
    for line in lines:
        if marker_re.match(line):
            if current is not None:
                items.append(current)
            current = marker_re.sub("", line).strip()
        elif current is not None:
            current = (current + " " + line.strip()).strip()
        else:
            return None
    if current is not None:
        items.append(current)
    return items or None


def md_to_html(md, min_heading=3):
    if not md:
        return ""
    blocks = re.split(r"\n\s*\n", md.strip())
    parts = []
    for block in blocks:
        lines = [ln.rstrip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        ul_items = _list_items(lines, _UL_ITEM_RE)
        ol_items = _list_items(lines, _OL_ITEM_RE)
        if ul_items:
            items = "".join(f"<li>{_inline(i)}</li>" for i in ul_items)
            parts.append(f"<ul>{items}</ul>")
        elif ol_items:
            items = "".join(f"<li>{_inline(i)}</li>" for i in ol_items)
            parts.append(f"<ol>{items}</ol>")
        elif lines[0].startswith("#"):
            hashes = len(lines[0]) - len(lines[0].lstrip("#"))
            level = max(min(hashes + min_heading - 2, 4), min_heading)
            text = lines[0].lstrip("#").strip()
            parts.append(f"<h{level}>{_inline(text)}</h{level}>")
        else:
            parts.append("<p>" + "<br>\n".join(_inline(ln) for ln in lines) + "</p>")
    return "\n".join(parts)


def plain_text(md, limit=160):
    text = _IMG_RE.sub("", md or "")
    text = _LINK_RE.sub(r"\1", text)
    text = re.sub(r"[#*>`\[\]()\-]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


# ── 讀取資料 ────────────────────────────────────────────

def load_settings():
    """content/settings/company.yml：一行一個 key: value，後台「公司資料」維護。"""
    data = {
        "name": COMPANY_NAME,
        "short_name": BRAND,
        "tagline": "Disposable tableware supplier",
        "email": "",
        "phone": "",
        "whatsapp": "",
        "whatsapp_qr": "",
        "wechat": "",
        "hours": "",
        "company_address": "",
        "factory_address": "",
    }
    if not SETTINGS_FILE.is_file():
        return data
    for raw in SETTINGS_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip()
        if key in data:
            data[key] = _scalar(_strip_comment(val))
    return data


SETTINGS = load_settings()


def load_factory():
    """content/settings/factory.yml：工厂页面的标题、简介、影片清单与正文。

    videos 是清单（可放多支影片）；旧版单一 video / poster / caption 仍兼容。
    """
    data = {
        "title": "Inside our factory",
        "intro": "",
        "videos": [],
        "body": "",
    }
    path = ROOT / "content" / "settings" / "factory.yml"
    if not path.is_file():
        return data
    text = path.read_text(encoding="utf-8").lstrip("\ufeff")
    if not text.startswith("---"):
        text = "---\n" + text + "\n---\n"
    fm, _ = parse_frontmatter(text)
    for key in ("title", "intro", "body"):
        value = fm.get(key, "")
        data[key] = value if isinstance(value, str) else ""
    videos = [v for v in (fm.get("videos", []) or [])
              if isinstance(v, dict) and v.get("video")]
    if not videos and fm.get("video"):
        videos = [{
            "video": fm.get("video", ""),
            "poster": fm.get("poster", ""),
            "caption": fm.get("caption", ""),
        }]
    data["videos"] = videos
    return data


FACTORY = load_factory()


def load_categories():
    if not CATEGORIES_FILE.is_file():
        sys.exit(f"看不到分類檔：{CATEGORIES_FILE}")
    return json.loads(CATEGORIES_FILE.read_text(encoding="utf-8"))


CATEGORIES = load_categories()
CATEGORY_BY_SLUG = {c["slug"]: c for c in CATEGORIES}
CATEGORY_ORDER = {c["slug"]: i for i, c in enumerate(CATEGORIES)}


def load_products():
    products = []
    if not CONTENT_DIR.is_dir():
        return products
    for md_file in sorted(CONTENT_DIR.glob("*.md")):
        fm, body = parse_frontmatter(md_file.read_text(encoding="utf-8"))

        def s(key):
            v = fm.get(key, "")
            return v.strip() if isinstance(v, str) else ""

        if str(fm.get("published", "true")).strip().lower() in ("false", "no", "0"):
            continue

        name = s("name")
        if not name:
            print(f"⚠️  products/{md_file.name}: missing name, skipped", file=sys.stderr)
            continue

        category = s("category")
        if category not in CATEGORY_BY_SLUG:
            print(f"⚠️  products/{md_file.name}: unknown category “{category}”, skipped",
                  file=sys.stderr)
            continue

        specs = [d for d in fm.get("specs", []) or []
                 if isinstance(d, dict) and d.get("label")]
        images = [str(p).lstrip("/") for p in fm.get("images", []) or []
                  if isinstance(p, str) and p.strip()]

        products.append({
            "slug": md_file.stem,
            "name": name,
            "category": category,
            "category_name": CATEGORY_BY_SLUG[category]["name"],
            "summary": s("summary") or plain_text(body, 150),
            "specs": specs,
            "packaging": s("packaging"),
            "moq": s("moq"),
            "images": images,
            "featured": str(fm.get("featured", "false")).strip().lower()
                        in ("true", "yes", "1"),
            "body": body,
            "url": f"/product/{quote(md_file.stem)}/",
        })
    # 依分类顺序排列，产品页与分类页的次序才会跟导览一致
    products.sort(key=lambda p: (CATEGORY_ORDER[p["category"]], p["name"].lower()))
    return products


TAIPEI = timezone(timedelta(hours=8))


def git_dates(path):
    """(建立日, 最後更新日)，由 git 紀錄算出；沒有 git 時回傳 (None, None)。"""
    rel = str(path.relative_to(ROOT))

    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.split()

    def day(ts):
        return datetime.fromtimestamp(int(ts), TAIPEI).date()

    try:
        dirty = git("status", "--porcelain", "--", rel)
        stamps = git("log", "--format=%ct", "--", rel)
    except (OSError, subprocess.CalledProcessError):
        return None, None
    today = datetime.now(TAIPEI).date()
    created = day(stamps[-1]) if stamps else today
    updated = today if dirty or not stamps else day(stamps[0])
    return created, updated


def load_articles():
    articles = []
    if not ARTICLES_DIR.is_dir():
        return articles
    for md_file in sorted(ARTICLES_DIR.glob("*.md")):
        fm, body = parse_frontmatter(md_file.read_text(encoding="utf-8"))
        if str(fm.get("published", "true")).strip().lower() in ("false", "no", "0"):
            continue
        title = str(fm.get("title", "") or "").strip()
        if not title:
            print(f"⚠️  articles/{md_file.name}: missing title, skipped", file=sys.stderr)
            continue
        created, updated = git_dates(md_file)
        if created is None:
            m = re.match(r"(\d{4})(\d{2})(\d{2})-", md_file.stem)
            created = updated = (date(int(m[1]), int(m[2]), int(m[3])) if m
                                 else datetime.now(TAIPEI).date())
        cover = str(fm.get("cover", "") or "").strip().lstrip("/")
        first_para = next((b for b in re.split(r"\n\s*\n", body)
                           if plain_text(b) and not b.lstrip().startswith("#")), "")
        summary = (str(fm.get("summary", "") or "").strip()
                   or plain_text(first_para, 120))
        articles.append({
            "slug": md_file.stem,
            "title": title,
            "created": created,
            "updated": updated,
            "cover": cover,
            "summary": summary,
            "body": body,
            "url": f"/articles/{quote(md_file.stem)}/",
        })
    articles.sort(key=lambda a: a["slug"])
    articles.sort(key=lambda a: a["created"], reverse=True)
    return articles


# ── 分類圖示（線條圖，跟著品牌色） ─────────────────────────

CAT_ICONS = {
    "paper-cup": '<path d="M7 7h10l-1.2 12.2a2 2 0 0 1-2 1.8H10.2a2 2 0 0 1-2-1.8z"/><path d="M6 7h12"/><path d="M6.6 10.5h10.8"/>',
    "paper-bowl": '<path d="M4 11h16a8 8 0 0 1-16 0z"/><path d="M8 8c0-1.5 1-2 1-3.5"/><path d="M12 7.5c0-1.5 1-2 1-3.5"/>',
    "paper-bag": '<path d="M5 8h14l-1.2 12H6.2z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/>',
    "paper-ashtray": '<ellipse cx="12" cy="13" rx="8" ry="5"/><path d="M8 13h5"/><circle cx="16" cy="12.5" r="1"/>',
    "paper-napkin": '<path d="M6 4h12v16H6z"/><path d="M6 9h12"/><path d="M10 4v5"/>',
    "plastic-cup": '<path d="M7 9h10l-1 10.5a2 2 0 0 1-2 1.5h-4a2 2 0 0 1-2-1.5z"/><path d="M6 9h12"/><path d="M12 4v5"/><path d="M9 2.5 12 4l3-1.5"/>',
    "plastic-fast-food-box": '<path d="M4 10h16v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><path d="M4 10 6 4h12l2 6"/><path d="M4 14h16"/>',
    "trash-bag": '<path d="M7 8h10l1 12H6z"/><path d="M9 8V5l3-1 3 1v3"/><path d="M10 12v4"/><path d="M14 12v4"/>',
    "fresh-keeping-bag": '<path d="M6 8h12l-1 12H7z"/><path d="M9 8V5h6v3"/><path d="M9 12h6"/>',
    "aluminum-foil-container": '<path d="M4 9h16l-1.4 10.2a2 2 0 0 1-2 1.8H7.4a2 2 0 0 1-2-1.8z"/><path d="M4 9 6 4h12l2 5"/><path d="M9 4v5"/><path d="M15 4v5"/>',
    "cutlery-kit": '<path d="M7 3v6a2 2 0 0 0 4 0V3"/><path d="M9 11v10"/><path d="M16 3c-1.6 2.2-2.2 3.8-2.2 6.2 0 2 .8 3 2.2 3V21"/>',
    "disposable-gloves": '<path d="M7 13V6.5a1.5 1.5 0 0 1 3 0V12"/><path d="M10 12V5.5a1.5 1.5 0 0 1 3 0V12"/><path d="M13 12V7.5a1.5 1.5 0 0 1 3 0V13"/><path d="M16 13v-1.5a1.5 1.5 0 0 1 3 0V15a6 6 0 0 1-6 6h-2a6 6 0 0 1-6-6v-2"/>',
    "plastic-tablecloth": '<path d="M3 9h18"/><path d="M5 9v10"/><path d="M19 9v10"/><path d="M5 14h14"/>',
    "food-tray": '<path d="M4 10h16l-1.4 8.5a2 2 0 0 1-2 1.5H7.4a2 2 0 0 1-2-1.5z"/><path d="M4 10 6 4h12l2 6"/><path d="M9 14h6"/>',
    "plastic-goblet": '<path d="M8 3h8l-1 7a3 3 0 0 1-6 0z"/><path d="M12 13v7"/><path d="M9 20h6"/>',
    "disposable-bib": '<path d="M8 3c0 2 1.5 3 4 3s4-1 4-3"/><path d="M6 6c2 0 3 2 6 2s4-2 6-2v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2z"/><circle cx="12" cy="13" r="2"/>',
}


def cat_icon(slug, size=18):
    path = CAT_ICONS.get(slug, CAT_ICONS["paper-cup"])
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
            f'stroke-linejoin="round">{path}</svg>')


def icon(name, size=14):
    paths = {
        "pin": '<path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
        "mail": '<path d="M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/><polyline points="22,6 12,13 2,6"/>',
        "phone": '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07A19.5 19.5 0 0 1 4.69 12a19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 3.6 1.27h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L7.91 8.91A16 16 0 0 0 16 17l.91-.91a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 23.73 18z"/>',
        "clock": '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
        "check": '<polyline points="20 6 9 17 4 12"/>',
        "globe": '<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15 15 0 0 1 0 20 15 15 0 0 1 0-20z"/>',
        "factory": '<path d="M3 21h18"/><path d="M4 21V10l5 3V10l5 3V7l6-3v17"/>',
        "box": '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="M3 8l9 5 9-5"/><path d="M12 13v8"/>',
    }
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round">{paths.get(name, "")}</svg>')


# ── 共用頁面外框 ────────────────────────────────────────

NAV = [
    ("Home", "/"),
    ("Factory", "/factory/"),
    ("Products", "/products/"),
    ("About", "/about/"),
    ("Contact", "/contact/"),
    ("Articles", "/articles/"),
]


def nav_links(active_url=""):
    items = []
    for label, url in NAV:
        cls = ' class="active"' if url == active_url else ""
        link = f'<a href="{url}"{cls}>{esc(label)}</a>'
        if label == "Products":
            drop = "".join(f'<a href="/category/{c["slug"]}/">{esc(c["name"])}</a>'
                           for c in CATEGORIES)
            items.append('<div class="intro-nav-item">'
                         f'{link}<div class="intro-nav-drop">{drop}</div></div>')
        else:
            items.append(f'<div class="intro-nav-item">{link}</div>')
    return "\n        ".join(items)


def page_header(active_url=""):
    email = SETTINGS.get("email", "")
    phone = SETTINGS.get("phone", "")
    email_html = ""
    if email:
        email_html = (f'<a href="mailto:{esc(email)}">{icon("mail", 13)} {esc(email)}</a>')
    phone_html = ""
    if phone:
        tel = re.sub(r"[^\d+]", "", phone)
        phone_html = (f'<a href="tel:{esc(tel)}">{icon("phone", 13)} {esc(phone)}</a>')

    nav_mobile = "\n    ".join(
        f'<a href="{url}" onclick="closeMobileNav()">{esc(label)}</a>'
        for label, url in NAV)
    cat_mobile = "\n    ".join(
        f'<a class="intro-nav-mobile-cat" href="/category/{c["slug"]}/" '
        f'onclick="closeMobileNav()">{esc(c["name"])}</a>'
        for c in CATEGORIES)
    mobile = (f'<button type="button" class="intro-nav-mobile-close" '
              f'aria-label="Close menu">×</button>\n    '
              + nav_mobile
              + '\n    <div class="intro-nav-mobile-label">Product categories</div>\n    '
              + cat_mobile)

    return f"""  <header class="intro-header">
    <div class="intro-header-inner">
      <a href="/" class="intro-logo" aria-label="{esc(SETTINGS['short_name'])} — home">
        <img src="/{LOGO}" alt="{esc(SETTINGS['short_name'])}" width="40" height="40">
        <div>
          <div class="intro-logo-name">{esc(SETTINGS['short_name'])}</div>
          <div class="intro-logo-sub">{esc(SETTINGS['tagline'])}</div>
        </div>
      </a>
      <nav class="intro-nav" aria-label="Main navigation">
        {nav_links(active_url)}
      </nav>
      <button class="intro-hamburger" id="hamburger" aria-label="Open menu" aria-expanded="false">
        <span></span><span></span><span></span>
      </button>
    </div>
    <div class="intro-infobar">
      <div class="intro-infobar-inner">
        <a class="intro-infobar-loc" href="/contact/">{icon("pin", 13)}
          Quanzhou, Fujian, China
        </a>
        {phone_html}
        {email_html}
        <span class="intro-infobar-hours"><strong>OEM / ODM · Global export</strong></span>
      </div>
    </div>
  </header>

  <nav class="intro-nav-mobile" id="mobile-nav" aria-label="Mobile navigation">
    {mobile}
  </nav>
"""


def page_footer():
    year = datetime.now(TAIPEI).year
    email = SETTINGS.get("email", "")
    phone = SETTINGS.get("phone", "")
    contact_rows = []
    if SETTINGS.get("company_address"):
        contact_rows.append(
            f'<li>{icon("pin", 13)}<span>{esc(SETTINGS["company_address"])}</span></li>')
    if SETTINGS.get("factory_address"):
        contact_rows.append(
            f'<li>{icon("factory", 13)}<span>{esc(SETTINGS["factory_address"])}</span></li>')
    if email:
        contact_rows.append(
            f'<li>{icon("mail", 13)}<a href="mailto:{esc(email)}">{esc(email)}</a></li>')
    if phone:
        tel = re.sub(r"[^\d+]", "", phone)
        contact_rows.append(
            f'<li>{icon("phone", 13)}<a href="tel:{esc(tel)}">{esc(phone)}</a></li>')
    if SETTINGS.get("whatsapp_qr"):
        contact_rows.append(
            f'<li>{icon("globe", 13)}<a href="/contact/#whatsapp">WhatsApp (scan QR)</a></li>')

    product_links = "".join(
        f'<li><a href="/category/{c["slug"]}/">{esc(c["name"])}</a></li>'
        for c in CATEGORIES)
    contact_html = "".join(contact_rows)

    wa_block = ""
    if SETTINGS.get("whatsapp_qr") and (ROOT / "assets" / "images" / "whatsapp-qr-square.png").is_file():
        wa_block = f"""        <a class="intro-footer-wa" href="/contact/#whatsapp">
          <img src="/assets/images/whatsapp-qr-square.png"
               alt="WhatsApp QR code — scan to chat with {esc(SETTINGS['short_name'])}"
               width="108" height="108" loading="lazy">
          <span>Scan to chat<br>on WhatsApp</span>
        </a>
"""

    return f"""  <footer class="intro-footer">
    <div class="intro-footer-inner">
      <div class="intro-footer-col intro-footer-brand-col">
        <div class="intro-footer-brand">
          <img src="/{LOGO}" alt="{esc(SETTINGS['short_name'])}" loading="lazy" width="36" height="36">
          <span class="intro-footer-brand-name">{esc(SETTINGS['short_name'])}</span>
        </div>
        <p class="intro-footer-about-text">
          {esc(COMPANY_NAME)} — disposable tableware and catering packaging,
          produced in our own factories and exported worldwide.
        </p>
{wa_block}      </div>
      <div class="intro-footer-col">
        <h4>Products</h4>
        <ul>{product_links}</ul>
      </div>
      <div class="intro-footer-col">
        <h4>Company</h4>
        <ul>
          <li><a href="/factory/">Factory</a></li>
          <li><a href="/about/">About us</a></li>
          <li><a href="/contact/">Contact</a></li>
          <li><a href="/articles/">Articles</a></li>
        </ul>
      </div>
      <div class="intro-footer-col">
        <h4>Contact</h4>
        <ul>{contact_html}</ul>
      </div>
    </div>
    <div class="intro-footer-bottom">
      <span>© {year} {esc(COMPANY_NAME)}. All rights reserved.</span>
      <a class="intro-footer-staff" href="/admin/" rel="nofollow">Staff login</a>
    </div>
  </footer>
"""


NAV_JS = """  <script>
    var hamburger = document.getElementById('hamburger');
    var mobileNav = document.getElementById('mobile-nav');
    hamburger.addEventListener('click', function () {
      var isOpen = mobileNav.classList.toggle('open');
      hamburger.setAttribute('aria-expanded', isOpen);
    });
    function closeMobileNav() {
      mobileNav.classList.remove('open');
      hamburger.setAttribute('aria-expanded', 'false');
    }
    var mobileClose = document.querySelector('.intro-nav-mobile-close');
    if (mobileClose) mobileClose.addEventListener('click', closeMobileNav);
    document.addEventListener('click', function (e) {
      if (!hamburger.contains(e.target) && !mobileNav.contains(e.target)) closeMobileNav();
    });
    mobileNav.addEventListener('click', function (e) {
      if (e.target === mobileNav) closeMobileNav();
    });

    /* Hide the header when scrolling down, show it when scrolling up */
    var siteHeader = document.querySelector('.intro-header');
    var lastScrollY = window.scrollY;
    window.addEventListener('scroll', function () {
      var y = window.scrollY;
      if (mobileNav.classList.contains('open')) { lastScrollY = y; return; }
      if (y > lastScrollY && y > 140) {
        siteHeader.classList.add('header-hidden');
      } else if (y < lastScrollY - 2 || y <= 140) {
        siteHeader.classList.remove('header-hidden');
      }
      lastScrollY = y;
    }, { passive: true });
  </script>
"""


def render_page(*, title, description, path, main_html, active_url="",
                og_type="website", og_image=None, jsonld=None, extra_head="",
                extra_js="", noindex=False):
    canonical = BASE_URL + url_path(path)
    og_image = og_image or f"{BASE_URL}/{LOGO}"
    robots = ('\n  <meta name="robots" content="noindex">' if noindex else "")
    jsonld_tag = ""
    if jsonld:
        jsonld_tag = ('  <script type="application/ld+json">\n'
                      + json.dumps(jsonld, ensure_ascii=False, indent=2)
                      + "\n  </script>\n")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  <link rel="canonical" href="{canonical}">{robots}{extra_head}

  <meta property="og:type" content="{og_type}">
  <meta property="og:site_name" content="{esc(COMPANY_NAME)}">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(description)}">
  <meta property="og:image" content="{og_image}">
  <meta property="og:url" content="{canonical}">

  <link rel="icon" href="/favicon.ico?v={ICON_VERSION}" sizes="any">
  <link rel="icon" type="image/png" sizes="96x96" href="/icon-96.png?v={ICON_VERSION}">
  <link rel="icon" type="image/png" sizes="192x192" href="/icon-192.png?v={ICON_VERSION}">
  <link rel="apple-touch-icon" href="/apple-touch-icon.png?v={ICON_VERSION}">
{jsonld_tag}  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="/assets/css/design-system.css?v={CSS_VERSION}">
  <link rel="stylesheet" href="/assets/css/intro.css?v={CSS_VERSION}">
  <link rel="stylesheet" href="/assets/css/catalog.css?v={CSS_VERSION}">
</head>
<body>

{page_header(active_url)}
  <main class="cat-main">
{main_html}
  </main>

{page_footer()}
{NAV_JS}{extra_js}</body>
</html>
"""


# ── 共用片段 ────────────────────────────────────────────

def breadcrumb(items):
    parts = []
    for i, (text, url) in enumerate(items):
        if i:
            parts.append('<span class="cat-bc-sep">/</span>')
        if url:
            parts.append(f'<a href="{url}">{esc(text)}</a>')
        else:
            parts.append(f'<span class="cat-bc-current">{esc(text)}</span>')
    return f'  <nav class="cat-breadcrumb" aria-label="Breadcrumb">{"".join(parts)}</nav>'


def thumb_path(img_path):
    name = Path(img_path).stem + ".webp"
    return f"/assets/thumbs/{name}" if (ROOT / "assets" / "thumbs" / name).is_file() else None


def product_card(product):
    cover = product["images"][0] if product["images"] else PLACEHOLDER
    thumb = thumb_path(cover)
    img = (f'<img src="{url_path(cover)}" alt="{esc(product["name"])}" '
           f'loading="lazy" decoding="async" width="400" height="300">')
    photo = (f'<picture><source srcset="{thumb}" type="image/webp">{img}</picture>'
             if thumb else img)
    moq = product["moq"]
    summary = product["summary"]
    if len(summary) > 96:
        summary = summary[:93].rsplit(" ", 1)[0] + "…"
    return f"""<a class="cat-card" href="{product['url']}">
  <div class="cat-card-photo">{photo}</div>
  <div class="cat-card-body">
    <h3>{esc(product['name'])}</h3>
    <div class="cat-card-brand">{esc(product['category_name'])}</div>
    <p class="cat-card-summary">{esc(summary)}</p>
    <span class="cat-card-more">View details →</span>
  </div>
</a>"""


def category_card(cat, count=0):
    count_html = (f'<span class="intro-cat-count">{count}</span>' if count else "")
    return f"""<a class="intro-cat-card" href="/category/{cat['slug']}/">
  <h3><span class="intro-cat-ic-sm">{cat_icon(cat['slug'])}</span>{esc(cat['name'])}{count_html}</h3>
  <p>{esc(cat['description'])}</p>
  <span class="intro-cat-chip-more">View range →</span>
</a>"""


def category_chips(active=""):
    """產品頁與分類頁共用的篩選列：All + 每個分類，目前頁面高亮。"""
    items = [f'<a class="cat-chip{" active" if not active else ""}" href="/products/">All</a>']
    for c in CATEGORIES:
        cls = "cat-chip active" if c["slug"] == active else "cat-chip"
        items.append(f'<a class="{cls}" href="/category/{c["slug"]}/">{esc(c["name"])}</a>')
    return f'<div class="cat-chips">{"".join(items)}</div>'


def section_heading(label, title, text=""):
    p = f"<p>{esc(text)}</p>" if text else ""
    return (f'  <div class="intro-heading">\n'
            f'    <span class="intro-heading-label">{esc(label)}</span>\n'
            f'    <h2>{esc(title)}</h2>\n{p and "    " + p}\n'
            f'  </div>')


def quote_button(label="Request a quote", href="/contact/", primary=True):
    cls = "btn-hero-primary" if primary else "btn-hero-outline"
    return f'<a class="{cls}" href="{href}">{esc(label)}</a>'


# ── 首頁 ────────────────────────────────────────────────

def factory_video_block(item):
    """單支影片 + 封面 + 說明。item 是 factory.yml videos 清單的一項。"""
    video = str(item.get("video", "") or "").strip().lstrip("/")
    if not video or not (ROOT / video).is_file():
        return ""
    poster = str(item.get("poster", "") or "").strip().lstrip("/")
    poster_attr = ""
    if poster and (ROOT / poster).is_file():
        poster_attr = f'\n             poster="{url_path(poster)}"'
    caption = str(item.get("caption", "") or "").strip()
    caption_html = (f'\n      <p class="cat-photo-note">{esc(caption)}</p>'
                    if caption else "")
    return f"""<div class="factory-video">
      <video controls playsinline preload="none" width="960" height="540"{poster_attr}>
        <source src="{url_path(video)}" type="video/mp4">
        Your browser does not support the video tag.
        <a href="{url_path(video)}">Download the factory video</a>.
      </video>{caption_html}
    </div>"""


def factory_video_html(only_first=False):
    """全部工廠影片；only_first=True 時只取第一支（關於頁用）。"""
    blocks = [factory_video_block(item) for item in (FACTORY.get("videos") or [])]
    blocks = [b for b in blocks if b]
    if not blocks:
        return ""
    if only_first:
        return blocks[0]
    return '<div class="factory-videos">' + "".join(blocks) + "</div>"


def factory_section(section_class="intro-section intro-section-alt"):
    """關於頁用的工廠影片區塊；標題、簡介、影片都來自 factory.yml。"""
    video = factory_video_html(only_first=True)
    if not video:
        return ""
    title = str(FACTORY.get("title", "") or "Inside our factory")
    intro = str(FACTORY.get("intro", "") or "")
    return f"""<section class="{section_class}" id="factory">
  <div class="intro-container">
    {section_heading("FACTORY", title, intro)}
    {video}
  </div>
</section>

"""


def build_home_page(products):
    cats_html = "\n".join(category_card(c) for c in CATEGORIES)

    email = SETTINGS.get("email", "")
    enquiry_text = (
        f'Email <a href="mailto:{esc(email)}">{esc(email)}</a> or scan our WhatsApp QR code. '
        'We reply within one working day.' if email else
        'Send your specification through the contact page. We reply within one working day.')

    stats = [("16", "Product lines"), ("QC", "Food-contact standards"),
             ("OEM", "Custom orders welcome"), ("FOB", "Export terms")]
    stats_html = "".join(
        f'<div class="intro-stat-card"><span class="intro-stat-num">{esc(n)}</span>'
        f'<span class="intro-stat-label">{esc(l)}</span></div>' for n, l in stats)

    # 首頁精選：後台勾「首頁推薦」的先列，沒有推薦時列出全部（最多 6 筆）。
    # 一筆商品都還沒有時整段不出現，版面不會空一塊。
    featured = [p for p in products if p["featured"]] or products
    featured = featured[:6]
    featured_section = ""
    if featured:
        cards = "\n".join(product_card(p) for p in featured)
        featured_section = f"""<section class="intro-section" id="featured">
  <div class="intro-container">
    {section_heading("FEATURED", "Featured products",
                     "A selection of what we produce and export. Every item can be customized.")}
    <div class="cat-grid">
{cards}
    </div>
  </div>
</section>

"""

    main = f"""<section class="intro-hero">
  <div class="intro-hero-inner">
    <span class="intro-hero-badge">OEM / ODM · Food-contact compliant</span>
    <h1>Disposable Tableware, Sourced Direct from the Factory</h1>
    <p class="intro-hero-sub">
      Centor integrates R&amp;D, production and global export of catering packaging:
      paper cups and bowls, plastic cups, takeout boxes, cutlery, straws and more.
      Custom sizes, printing and packaging are welcome.
    </p>
    <div class="intro-hero-values">
      <span>Factory-direct pricing</span>
      <span>Custom printing</span>
      <span>Food-contact compliant</span>
    </div>
    <div class="intro-hero-actions">
      {quote_button("View products", "/products/")}
      {quote_button("Request a quote", "/contact/", primary=False)}
    </div>
  </div>
</section>

{featured_section}<section class="intro-section intro-section-alt" id="products">
  <div class="intro-container">
    {section_heading("PRODUCT RANGE", "One-stop catering packaging",
                     "Sixteen product lines for takeaway, food service and retail, from plastic cup and paper cup to foil containers, trays and gloves.")}
    <div class="intro-cat-grid home-cats-grid">
{cats_html}
    </div>
  </div>
</section>

<section class="intro-section" id="about">
  <div class="intro-container">
    <div class="home-about-compact">
      <div class="home-about-copy">
        <span class="intro-about-label">ABOUT CENTOR</span>
        <h2>A trusted supplier that runs its own production</h2>
        <p>
          {esc(COMPANY_NAME)} integrates R&amp;D, production and global export of
          disposable tableware — paper cups, bowls and bags, plastic cups, takeout boxes,
          trash bags and more — with custom sizes, printing and packing from our factory
          in Quanzhou, Fujian.
        </p>
        <p class="home-about-note">
          Serving wholesale distributors, chain restaurants and importers in different
          countries with safe, cost-effective, one-stop catering packaging.
        </p>
        <div class="intro-hero-actions" style="justify-content:flex-start;margin-top:10px;">
          {quote_button("More about us", "/about/", primary=False)}
        </div>
      </div>
      <div class="intro-stats">
{stats_html}
      </div>
    </div>
  </div>
</section>

<section class="intro-section intro-section-alt" id="contact">
  <div class="intro-container">
    {section_heading("CONTACT", "Tell us what you need",
                     "Send the item, size, printing and quantity — we will reply with a quotation.")}
    <div class="intro-cat-grid home-contact-grid">
      <div class="intro-cat-card">
        <h3>{icon("pin", 18)} Company</h3>
        <p>{esc(SETTINGS['company_address'])}</p>
      </div>
      <div class="intro-cat-card">
        <h3>{icon("factory", 18)} Factory</h3>
        <p>{esc(SETTINGS['factory_address'])}</p>
      </div>
      <div class="intro-cat-card">
        <h3>{icon("mail", 18)} Enquiries</h3>
        <p>{enquiry_text}</p>
        <div class="intro-hero-actions" style="justify-content:flex-start;">
          {quote_button("Contact us", "/contact/")}
        </div>
      </div>
    </div>
  </div>
</section>"""

    jsonld = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "name": COMPANY_NAME,
                "alternateName": SETTINGS["short_name"],
                "url": BASE_URL + "/",
                "logo": f"{BASE_URL}/{LOGO}",
                "description": ("Disposable tableware supplier integrating R&D, production "
                                "and global export of paper cups, bowls, bags, plastic cups, "
                                "takeout boxes and trash bags."),
                "address": [
                    {"@type": "PostalAddress",
                     "streetAddress": SETTINGS["company_address"],
                     "addressLocality": "Quanzhou",
                     "addressRegion": "Fujian",
                     "addressCountry": "CN"},
                    {"@type": "PostalAddress",
                     "streetAddress": SETTINGS["factory_address"],
                     "addressLocality": "Quanzhou",
                     "addressRegion": "Fujian",
                     "addressCountry": "CN"},
                ],
            },
            {"@type": "WebSite", "url": BASE_URL + "/", "name": SETTINGS["short_name"]},
        ],
    }
    return render_page(
        title=f"{SETTINGS['short_name']} — Disposable Tableware Supplier & Manufacturer",
        description=("Disposable tableware supplier integrating R&D, production and global "
                     "export: paper cups and bowls, plastic cups, takeout boxes, trash bags, "
                     "cutlery and straws. Custom sizes, printing and packaging."),
        path="", main_html=main, active_url="/", jsonld=jsonld,
    )


# ── 產品總覽 ────────────────────────────────────────────

def build_products_page(products):
    if products:
        grid = ('<div class="cat-grid">\n'
                + "\n".join(product_card(p) for p in products)
                + "\n</div>")
    else:
        grid = """<div class="cat-empty">
  <p>Product pages are being prepared. Tell us the item, size and quantity you need
     and we will send you a quotation within one working day.</p>
  <a href="/contact/">Request a quote →</a>
</div>"""

    main = f"""<section class="intro-subhero">
  <div class="intro-container">
    {breadcrumb([("Home", "/"), ("Products", None)])}
    <h1>Products</h1>
    <p>Product lines for takeaway and food service, produced in our own factories or by
       long-term partner plants. Every item can be customized in size, printing and packing.</p>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
    {category_chips()}
    <div class="cat-products" style="margin-top:26px;">
{grid}
    </div>
    <div class="home-cta">
      <p>Need a mix of items on one order? We quote the whole basket, not just one line.</p>
      {quote_button("Send your specification", "/contact/")}
    </div>
  </div>
</section>"""

    return render_page(
        title=f"Products — {SETTINGS['short_name']}",
        description=("Aluminum foil containers, cutlery kits, disposable gloves, plastic "
                     "tablecloths, paper napkins, paper cups, bowls, bags, ashtrays, plastic "
                     "cups, fast food boxes, trash bags and fresh-keeping bags."),
        path="products/", main_html=main, active_url="/products/",
    )


# ── 分類頁 ──────────────────────────────────────────────

def build_category_pages(products):
    for cat in CATEGORIES:
        items = [p for p in products if p["category"] == cat["slug"]]
        if items:
            grid = ('    <div class="cat-grid">\n'
                    + "\n".join(product_card(p) for p in items)
                    + "\n    </div>")
        else:
            grid = f"""    <div class="cat-empty">
      <p>Specifications for this range are quoted to order. Tell us the size, material,
         printing and packing you need and we will send a quotation within one working day.</p>
      <a href="/contact/">Request a quote →</a>
    </div>"""

        main = f"""<section class="cat-section">
  <div class="cat-container">
{breadcrumb([("Home", "/"), ("Products", "/products/"), (cat['name'], None)])}
    <div class="cat-page-head">
      <span class="intro-heading-label">PRODUCT CATEGORY</span>
      <h1>{esc(cat['name'])}</h1>
      <p>{esc(cat['description'])}</p>
    </div>
    {category_chips(cat['slug'])}
    <div class="cat-products" style="margin-top:26px;">
{grid}
    </div>
    <div class="home-cta">
      <p>Custom sizes, printing and packaging are available for every item in this range.</p>
      {quote_button("Request a quote", "/contact/")}
    </div>
  </div>
</section>"""

        jsonld = {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": f"{cat['name']} — {SETTINGS['short_name']}",
            "url": f"{BASE_URL}/category/{cat['slug']}/",
            "description": cat["description"],
        }
        path = f"category/{cat['slug']}/"
        html_out = render_page(
            title=f"{cat['name']} — {SETTINGS['short_name']}",
            description=cat["description"],
            path=path, main_html=main, active_url="/products/", jsonld=jsonld,
        )
        out = ROOT / "category" / cat["slug"] / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html_out, encoding="utf-8")


# ── 商品頁 ──────────────────────────────────────────────

# 商品相簿：點縮圖換主圖、點主圖開大圖（燈箱），Esc 關閉、左右鍵換圖。
GALLERY_JS = """  <script>
    (function () {
      var wrap = document.querySelector('.cat-gallery-main');
      var main = wrap && wrap.querySelector('img');
      var box = document.getElementById('cat-lightbox');
      var boxImg = document.getElementById('cat-lightbox-img');
      if (!wrap || !main || !box || !boxImg) return;

      var thumbs = Array.prototype.slice.call(
        document.querySelectorAll('.cat-gallery-thumbs button'));
      var sources = thumbs.length
        ? thumbs.map(function (b) { return b.querySelector('img').getAttribute('src'); })
        : [main.getAttribute('src')];
      var index = 0;

      if (sources.length < 2) box.classList.add('single');

      function show(i, inBox) {
        index = (i + sources.length) % sources.length;
        main.src = sources[index];
        thumbs.forEach(function (b, n) { b.classList.toggle('active', n === index); });
        if (inBox) boxImg.src = sources[index];
      }

      thumbs.forEach(function (b, i) {
        b.addEventListener('click', function () {
          show(i, box.classList.contains('open'));
        });
      });

      function open() {
        boxImg.src = sources[index];
        boxImg.alt = main.alt;
        box.classList.add('open');
        document.body.style.overflow = 'hidden';
      }

      function close() {
        box.classList.remove('open');
        document.body.style.overflow = '';
      }

      wrap.addEventListener('click', open);
      wrap.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); }
      });

      box.addEventListener('click', function (e) { if (e.target === box) close(); });
      box.querySelector('.cat-lightbox-close').addEventListener('click', close);
      box.querySelector('.cat-lightbox-prev').addEventListener('click', function (e) {
        e.stopPropagation(); show(index - 1, true);
      });
      box.querySelector('.cat-lightbox-next').addEventListener('click', function (e) {
        e.stopPropagation(); show(index + 1, true);
      });

      document.addEventListener('keydown', function (e) {
        if (!box.classList.contains('open')) return;
        if (e.key === 'Escape') close();
        if (e.key === 'ArrowLeft') show(index - 1, true);
        if (e.key === 'ArrowRight') show(index + 1, true);
      });

      // 桌機滑鼠移到主圖上時，顯示局部放大鏡（觸控裝置不啟用）
      var lens = wrap.querySelector('.cat-zoom-lens');
      var canHover = window.matchMedia('(hover: hover) and (pointer: fine)').matches;
      if (lens && canHover) {
        var ZOOM = 2.4;

        wrap.addEventListener('mousemove', function (e) {
          if (box.classList.contains('open') || !main.naturalWidth) return;
          var r = main.getBoundingClientRect();
          var scale = Math.min(r.width / main.naturalWidth, r.height / main.naturalHeight);
          var dw = main.naturalWidth * scale;
          var dh = main.naturalHeight * scale;
          var ox = r.left + (r.width - dw) / 2;
          var oy = r.top + (r.height - dh) / 2;
          var x = e.clientX - ox;
          var y = e.clientY - oy;
          if (x < 0 || y < 0 || x > dw || y > dh) { lens.style.display = 'none'; return; }

          var size = lens.offsetWidth || 190;
          var wr = wrap.getBoundingClientRect();
          var left = e.clientX - wr.left - size / 2;
          var top = e.clientY - wr.top - size / 2;
          left = Math.max(0, Math.min(left, wr.width - size));
          top = Math.max(0, Math.min(top, wr.height - size));

          lens.style.display = 'block';
          lens.style.left = left + 'px';
          lens.style.top = top + 'px';
          lens.style.backgroundImage = 'url("' + main.src + '")';
          lens.style.backgroundSize = (dw * ZOOM) + 'px ' + (dh * ZOOM) + 'px';
          lens.style.backgroundPosition = (-(x * ZOOM - size / 2)) + 'px '
            + (-(y * ZOOM - size / 2)) + 'px';
        });

        wrap.addEventListener('mouseleave', function () { lens.style.display = 'none'; });
      }
    })();
  </script>
"""


def build_product_pages(products):
    by_cat = {}
    for p in products:
        by_cat.setdefault(p["category"], []).append(p)
    for p in products:
        cat = CATEGORY_BY_SLUG[p["category"]]
        images = p["images"] or [PLACEHOLDER]
        cover = images[0]
        thumbs = ""
        if len(images) > 1:
            buttons = []
            for n, img_path in enumerate(images):
                cls = ' class="active"' if n == 0 else ""
                buttons.append(
                    f'<button type="button"{cls} aria-label="Photo {n + 1}">'
                    f'<img src="{url_path(img_path)}" alt="{esc(p["name"])} photo {n + 1}" '
                    f'loading="lazy"></button>')
            thumbs = "".join(buttons)
        specs = "".join(
            f'<tr><th>{esc(s["label"])}</th><td>{esc(s.get("value", ""))}</td></tr>'
            for s in p["specs"])
        spec_block = (f'<div class="cat-block"><h2>Specifications</h2>'
                      f'<div class="cat-spec-table"><table>{specs}</table></div></div>'
                      if specs else "")
        extra = ""
        if p["packaging"] or p["moq"]:
            rows = ""
            if p["moq"]:
                rows += f'<tr><th>MOQ</th><td>{esc(p["moq"])}</td></tr>'
            if p["packaging"]:
                rows += f'<tr><th>Packing</th><td>{esc(p["packaging"])}</td></tr>'
            extra = (f'<div class="cat-block"><h2>Ordering</h2>'
                     f'<div class="cat-spec-table"><table>{rows}</table></div></div>')

        related = [r for r in by_cat.get(p["category"], []) if r["slug"] != p["slug"]][:4]
        related_block = ""
        if related:
            cards = "\n".join(product_card(r) for r in related)
            related_block = (f'<div class="cat-related"><h2>More in {esc(cat["name"])}</h2>'
                             f'<div class="cat-grid">{cards}</div></div>')

        body = md_to_html(p["body"], min_heading=3)

        main = f"""<section class="cat-section">
  <div class="cat-container">
{breadcrumb([("Home", "/"), ("Products", "/products/"),
              (cat['name'], f"/category/{cat['slug']}/"), (p['name'], None)])}
    <div class="cat-product-layout">
      <div class="cat-gallery">
        <div class="cat-gallery-main" role="button" tabindex="0" aria-label="Enlarge product photo">
          <img src="{url_path(cover)}" alt="{esc(p['name'])}" width="800" height="600">
          <div class="cat-zoom-lens" aria-hidden="true"></div>
        </div>
        {f'<div class="cat-gallery-thumbs">{thumbs}</div>' if thumbs else ''}
        <p class="cat-photo-note">Click the photo to enlarge; use the thumbnails to switch.</p>
      </div>
      <div class="cat-product-info">
        <div class="cat-product-brand">Category: <strong><a href="/category/{cat['slug']}/">{esc(cat['name'])}</a></strong></div>
        <h1>{esc(p['name'])}</h1>
        <p class="cat-price-note">{esc(p['summary'])}</p>
        <div class="cat-cta">
          <p>Quoted to your size, printing and packing.</p>
          <div class="cat-cta-actions">
            <a class="cat-cta-call" href="/contact/">Request a quote</a>
          </div>
          <div class="cat-cta-sub">Custom sizes, printing and packaging available.</div>
        </div>
      </div>
    </div>
    <div class="cat-block"><h2>Description</h2><div class="cat-desc">{body}</div></div>
{spec_block}
{extra}
{related_block}
    <div class="home-cta">
      <p>Send us your target market, quantity and artwork — we will come back with a quotation.</p>
      {quote_button("Contact us", "/contact/")}
    </div>
  </div>
</section>

<div class="cat-lightbox" id="cat-lightbox" role="dialog" aria-modal="true" aria-label="Product photo">
  <button class="cat-lightbox-nav cat-lightbox-prev" type="button" aria-label="Previous photo">‹</button>
  <img id="cat-lightbox-img" src="" alt="">
  <button class="cat-lightbox-nav cat-lightbox-next" type="button" aria-label="Next photo">›</button>
  <button class="cat-lightbox-close" type="button" aria-label="Close photo">×</button>
</div>"""

        jsonld = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": p["name"],
            "category": cat["name"],
            "description": p["summary"],
            "image": f"{BASE_URL}{url_path(cover)}",
            "url": f"{BASE_URL}{p['url']}",
            "brand": {"@type": "Brand", "name": SETTINGS["short_name"]},
        }
        html_out = render_page(
            title=f"{p['name']} — {SETTINGS['short_name']}",
            description=p["summary"],
            path=f"product/{p['slug']}/",
            main_html=main, active_url="/products/", jsonld=jsonld,
            extra_js=GALLERY_JS,
        )
        out = ROOT / "product" / p["slug"] / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html_out, encoding="utf-8")


# ── 關於我們 ────────────────────────────────────────────

def build_about_page():
    values = [
        ("Our own production", "Two locations: the trading company in Yongchun and the factory in Nan'an, both in Quanzhou, Fujian."),
        ("Food-contact compliance", "Paper, plastic and coatings are selected and produced to international food-contact regulations."),
        ("Custom work as standard", "Sizes, printing, colours and packaging are made to the buyer's specification."),
        ("One point of contact", "Quotation, samples, production, documentation and shipping handled by the same team."),
    ]
    values_html = "".join(
        f'<div class="intro-value-item"><div class="intro-value-icon">{icon("check", 16)}</div>'
        f'<div class="intro-value-text"><strong>{esc(t)}</strong><span>{esc(d)}</span></div></div>'
        for t, d in values)

    services = [
        ("Custom manufacturing", "box",
         "Sizes, wall thickness, printing and packaging made to your specification, with samples before mass production."),
        ("Food-safe materials", "check",
         "Food-grade paper, PP and PET produced under international food-contact regulations, ready for your market."),
        ("Export-ready service", "globe",
         "Quotation, samples, documentation and shipping for wholesale distributors, chain restaurants and importers."),
    ]
    services_html = "".join(
        f'<div class="intro-service-card"><div class="intro-service-icon">{icon(i, 26)}</div>'
        f'<h3>{esc(t)}</h3><p>{esc(d)}</p></div>' for t, i, d in services)

    main = f"""<section class="intro-subhero">
  <div class="intro-container">
    {breadcrumb([("Home", "/"), ("About", None)])}
    <h1>About {esc(SETTINGS['short_name'])}</h1>
    <p>{esc(COMPANY_NAME)} — a disposable tableware supplier integrating R&amp;D, production
       and global export.</p>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
    <div class="intro-about-layout">
      <div class="intro-about-text">
        <span class="intro-about-label">WHO WE ARE</span>
        <h2>A trusted supplier that runs its own production</h2>
        <p>
          We are a trusted disposable tableware supplier integrating R&amp;D, production and
          global export. We supply a full line of catering products: paper cups and bowls,
          plastic cups and bowls, takeout boxes, aluminum foil containers, disposable cutlery,
          straws, paper napkins, paper bags, paper ashtrays, fresh-keeping bags, disposable
          gloves, disposable plastic tablecloths and trash bags.
        </p>
        <p>
          Our factory follows international food-contact regulations. Customized sizes,
          printing and packaging are welcome. Serving wholesale distributors, chain
          restaurants and importers from different countries, we aim to provide safe,
          cost-effective and sustainable one-stop catering packaging solutions.
        </p>
        <p>
          We have factories, and we also have a trading company for exporting different
          products with very reasonable prices and high quality. You are welcome to enquire
          at any time.
        </p>
        <div class="intro-values">
{values_html}
        </div>
      </div>
      <div>
        <div class="intro-stats">
          <div class="intro-stat-card"><span class="intro-stat-num">16</span><span class="intro-stat-label">Core product lines</span></div>
          <div class="intro-stat-card"><span class="intro-stat-num">QC</span><span class="intro-stat-label">Food-contact standards</span></div>
          <div class="intro-stat-card"><span class="intro-stat-num">OEM</span><span class="intro-stat-label">Custom orders welcome</span></div>
          <div class="intro-stat-card"><span class="intro-stat-num">FOB</span><span class="intro-stat-label">Export terms</span></div>
        </div>
        <p class="home-about-note">
          Every enquiry is answered with a specification sheet, a quotation and, where
          needed, a sample before the order is placed.
        </p>
      </div>
    </div>
  </div>
</section>

<section class="intro-section intro-section-alt">
  <div class="intro-container">
    {section_heading("OUR LOCATIONS", "Company office and factory",
                     "Both in Quanzhou, Fujian, within an hour of each other.")}
    <div class="intro-cat-grid home-contact-grid">
      <div class="intro-cat-card">
        <h3>{icon("pin", 18)} Company address</h3>
        <p>{esc(SETTINGS['company_address'])}</p>
      </div>
      <div class="intro-cat-card">
        <h3>{icon("factory", 18)} Factory address</h3>
        <p>{esc(SETTINGS['factory_address'])}</p>
      </div>
      <div class="intro-cat-card">
        <h3>{icon("box", 18)} What we make</h3>
        <p>Paper cups, bowls and bags, paper ashtrays, plastic cups, fast food boxes and
           trash bags, plus cutlery, straws, napkins and foil containers.</p>
        <div class="intro-hero-actions" style="justify-content:flex-start;">
          {quote_button("See products", "/products/", primary=False)}
        </div>
      </div>
    </div>
  </div>
</section>

{factory_section("intro-section")}<section class="intro-section intro-section-alt">
  <div class="intro-container">
    {section_heading("WHY CENTOR", "Built for buyers, not for a catalogue",
                     "What importers and chain buyers ask us for most often.")}
    <div class="intro-services-grid">
{services_html}
    </div>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
    {section_heading("WORK WITH US", "Send us your requirements",
                     "Sizes, printing, packing and quantity are all we need to start.")}
    <div class="home-cta">
      {quote_button("Request a quotation", "/contact/")}
      {quote_button("Browse products", "/products/", primary=False)}
    </div>
  </div>
</section>"""

    return render_page(
        title=f"About us — {SETTINGS['short_name']}",
        description=("Yongchun Centor Trading Co., Ltd is a disposable tableware supplier "
                     "integrating R&D, production and global export, with its own factory in "
                     "Quanzhou, Fujian, China."),
        path="about/", main_html=main, active_url="/about/",
    )


# ── 工廠頁面 ────────────────────────────────────────────

def build_factory_page():
    title = str(FACTORY.get("title", "") or "Inside our factory")
    intro = str(FACTORY.get("intro", "") or "")
    video = factory_video_html()
    body = md_to_html(str(FACTORY.get("body", "") or ""), min_heading=2)
    video_block = f"    {video}\n" if video else ""
    body_block = f'    <div class="cat-desc factory-copy">{body}</div>\n' if body else ""

    main = f"""<section class="intro-subhero">
  <div class="intro-container">
    {breadcrumb([("Home", "/"), ("Factory", None)])}
    <h1>{esc(title)}</h1>
    <p>{esc(intro)}</p>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
{video_block}{body_block}  </div>
</section>

<section class="intro-section intro-section-alt">
  <div class="intro-container">
    {section_heading("OUR LOCATIONS", "Company office and factory",
                     "Both in Quanzhou, Fujian, within an hour of each other.")}
    <div class="intro-cat-grid home-contact-grid">
      <div class="intro-cat-card">
        <h3>{icon("pin", 18)} Company address</h3>
        <p>{esc(SETTINGS['company_address'])}</p>
      </div>
      <div class="intro-cat-card">
        <h3>{icon("factory", 18)} Factory address</h3>
        <p>{esc(SETTINGS['factory_address'])}</p>
      </div>
      <div class="intro-cat-card">
        <h3>{icon("box", 18)} What we make</h3>
        <p>Paper cups, bowls and bags, plastic cups, fast food boxes, trash bags and more.</p>
        <div class="intro-hero-actions" style="justify-content:flex-start;">
          {quote_button("See products", "/products/", primary=False)}
        </div>
      </div>
    </div>
    <div class="home-cta">
      <p>Send us your requirement and we will quote within one working day.</p>
      {quote_button("Contact us", "/contact/")}
    </div>
  </div>
</section>"""

    return render_page(
        title=f"Factory — {SETTINGS['short_name']}",
        description=intro or "Inside our factory in Quanzhou, Fujian, China.",
        path="factory/", main_html=main, active_url="/factory/",
    )


# ── 聯絡我們 ────────────────────────────────────────────

def build_contact_page():
    rows = []
    if SETTINGS.get("company_address"):
        rows.append(("pin", "Company address", esc(SETTINGS["company_address"]), ""))
    if SETTINGS.get("factory_address"):
        rows.append(("factory", "Factory address", esc(SETTINGS["factory_address"]), ""))
    if SETTINGS.get("email"):
        rows.append(("mail", "Email", f'<a href="mailto:{esc(SETTINGS["email"])}">{esc(SETTINGS["email"])}</a>', ""))
    if SETTINGS.get("phone"):
        tel = re.sub(r"[^\d+]", "", SETTINGS["phone"])
        rows.append(("phone", "Phone", f'<a href="tel:{esc(tel)}">{esc(SETTINGS["phone"])}</a>', ""))
    if SETTINGS.get("whatsapp"):
        rows.append(("globe", "WhatsApp", esc(SETTINGS["whatsapp"]), ""))
    if SETTINGS.get("wechat"):
        rows.append(("globe", "WeChat", esc(SETTINGS["wechat"]), ""))
    if SETTINGS.get("hours"):
        rows.append(("clock", "Hours", esc(SETTINGS["hours"]), ""))

    cards = "".join(
        f'<div class="intro-cat-card"><h3>{icon(i, 18)} {esc(t)}</h3><p>{v}</p></div>'
        for i, t, v, _ in rows)

    qr_path = SETTINGS.get("whatsapp_qr", "").lstrip("/")
    qr_block = ""
    if qr_path and (ROOT / qr_path).is_file():
        email = SETTINGS.get("email", "")
        email_line = (f'<p>Prefer email? Write to '
                      f'<a href="mailto:{esc(email)}">{esc(email)}</a>.</p>' if email else "")
        qr_block = f"""    <div class="cat-block whatsapp-block" id="whatsapp">
      <h2>WhatsApp</h2>
      <div class="whatsapp-inner">
        <img src="{url_path(qr_path)}" alt="WhatsApp QR code — scan to chat with {esc(SETTINGS['short_name'])}" width="260" height="265">
        <div class="whatsapp-text">
          <p>Scan the QR code with WhatsApp to chat with our sales team about sizes,
             printing, packing and quantities.</p>
          {email_line}
        </div>
      </div>
    </div>
"""

    main = f"""<section class="intro-subhero">
  <div class="intro-container">
    {breadcrumb([("Home", "/"), ("Contact", None)])}
    <h1>Contact us</h1>
    <p>Send us the item, size, printing, packing and quantity. We reply with a quotation
       and, where needed, a sample.</p>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
    <div class="intro-cat-grid home-contact-grid">
{cards}
    </div>

{qr_block}
    <div class="cat-block" style="margin-top:24px;">
      <h2>What to send</h2>
      <div class="cat-desc">
        <ul>
          <li>Product and size (for example: 12 oz single-wall paper cup)</li>
          <li>Material or coating preference, if any</li>
          <li>Printing artwork, colours or a reference sample</li>
          <li>Packing requirement and quantity per order</li>
          <li>Destination port or country, and target price if you have one</li>
        </ul>
      </div>
    </div>

    <div class="home-cta">
      <p>We answer enquiries in English, usually within one working day.</p>
      {quote_button("See our products", "/products/", primary=False)}
    </div>
  </div>
</section>"""

    return render_page(
        title=f"Contact — {SETTINGS['short_name']}",
        description=("Contact Yongchun Centor Trading Co., Ltd for disposable tableware "
                     "quotations: company and factory addresses in Quanzhou, Fujian, China."),
        path="contact/", main_html=main, active_url="/contact/",
    )


# ── 文章 ────────────────────────────────────────────────

def article_date_html(article):
    d = article["updated"] or article["created"]
    return f'<span class="art-date">{d.strftime("%d %b %Y")}</span>' if d else ""


def article_card(article):
    cover = article["cover"] or PLACEHOLDER
    return f"""<a class="art-card" href="{article['url']}">
  <div class="art-card-cover"><img src="{url_path(cover)}" alt="{esc(article['title'])}" loading="lazy" width="1200" height="900"></div>
  <div class="art-card-body">
    {article_date_html(article)}
    <h2>{esc(article['title'])}</h2>
    <p>{esc(article['summary'])}</p>
  </div>
</a>"""


def build_articles_page(articles):
    if articles:
        body = f'    <div class="art-list">\n' + "\n".join(article_card(a) for a in articles) + "\n    </div>"
    else:
        body = """    <div class="cat-empty">
      <p>Articles and buying guides are on the way. In the meantime, send us your
         questions and we will answer them directly.</p>
      <a href="/contact/">Ask us a question →</a>
    </div>"""

    main = f"""<section class="intro-subhero">
  <div class="intro-container">
    {breadcrumb([("Home", "/"), ("Articles", None)])}
    <h1>Articles</h1>
    <p>Notes on materials, printing and sourcing disposable tableware for different markets.</p>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
{body}
  </div>
</section>"""

    return render_page(
        title=f"Articles — {SETTINGS['short_name']}",
        description=("Buying guides and notes on disposable tableware, food-contact "
                     "materials, printing and export packaging."),
        path="articles/", main_html=main, active_url="/articles/",
    )


def build_article_pages(articles):
    for article in articles:
        body = md_to_html(article["body"], min_heading=2)
        main = f"""<section class="intro-subhero">
  <div class="intro-container">
    {breadcrumb([("Home", "/"), ("Articles", "/articles/"), (article['title'], None)])}
    <h1>{esc(article['title'])}</h1>
    <p>{article_date_html(article)}</p>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
    <article class="art-page">
      <div class="art-body">
{body}
      </div>
      <p class="art-back"><a href="/articles/">← All articles</a></p>
    </article>
  </div>
</section>"""
        jsonld = {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": article["title"],
            "datePublished": article["created"].isoformat(),
            "dateModified": (article["updated"] or article["created"]).isoformat(),
            "author": {"@type": "Organization", "name": COMPANY_NAME},
            "publisher": {"@type": "Organization", "name": COMPANY_NAME},
            "mainEntityOfPage": f"{BASE_URL}{article['url']}",
        }
        html_out = render_page(
            title=f"{article['title']} — {SETTINGS['short_name']}",
            description=article["summary"] or article["title"],
            path=f"articles/{article['slug']}/",
            main_html=main, active_url="/articles/", og_type="article", jsonld=jsonld,
        )
        out = ROOT / "articles" / article["slug"] / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html_out, encoding="utf-8")


# ── 404 ────────────────────────────────────────────────

def build_404_page():
    main = """<section class="intro-subhero">
  <div class="intro-container">
    <h1>Page not found</h1>
    <p>The page you are looking for has moved or no longer exists.</p>
  </div>
</section>

<section class="intro-section">
  <div class="intro-container">
    <div class="home-cta">
      <a class="btn-hero-primary" href="/">Back to home</a>
      <a class="btn-hero-outline" href="/products/">Browse products</a>
    </div>
  </div>
</section>"""
    return render_page(
        title=f"Page not found — {SETTINGS['short_name']}",
        description="The page you are looking for could not be found.",
        path="404.html", main_html=main, noindex=True,
    )


# ── sitemap / robots ────────────────────────────────────

def build_sitemap(products, articles):
    today = datetime.now(TAIPEI).date().isoformat()
    urls = [("", "1.0"), ("factory/", "0.7"), ("products/", "0.9"), ("about/", "0.7"),
            ("contact/", "0.8"), ("articles/", "0.6")]
    urls += [(f"category/{c['slug']}/", "0.8") for c in CATEGORIES]
    urls += [(p["url"].lstrip("/"), "0.6") for p in products]
    urls += [(a["url"].lstrip("/"), "0.5") for a in articles]
    entries = "".join(
        f"  <url>\n    <loc>{BASE_URL}/{quote(u)}</loc>\n"
        f"    <lastmod>{today}</lastmod>\n    <priority>{p}</priority>\n  </url>\n"
        for u, p in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f'{entries}</urlset>\n')


def build_robots():
    return f"User-agent: *\nAllow: /\n\nSitemap: {BASE_URL}/sitemap.xml\n"


# ── 主流程 ──────────────────────────────────────────────

GENERATED_DIRS = ["category", "product", "products", "about", "contact",
                  "factory", "articles", "catalog", "brand", "rental", "subsidy"]


def main():
    products = load_products()
    articles = load_articles()

    for name in GENERATED_DIRS:
        path = ROOT / name
        if path.exists():
            shutil.rmtree(path)

    (ROOT / "index.html").write_text(build_home_page(products), encoding="utf-8")
    (ROOT / "products").mkdir(exist_ok=True)
    (ROOT / "products" / "index.html").write_text(build_products_page(products), encoding="utf-8")
    (ROOT / "about").mkdir(exist_ok=True)
    (ROOT / "about" / "index.html").write_text(build_about_page(), encoding="utf-8")
    (ROOT / "factory").mkdir(exist_ok=True)
    (ROOT / "factory" / "index.html").write_text(build_factory_page(), encoding="utf-8")
    (ROOT / "contact").mkdir(exist_ok=True)
    (ROOT / "contact" / "index.html").write_text(build_contact_page(), encoding="utf-8")
    (ROOT / "articles").mkdir(exist_ok=True)
    (ROOT / "articles" / "index.html").write_text(build_articles_page(articles), encoding="utf-8")
    (ROOT / "404.html").write_text(build_404_page(), encoding="utf-8")
    (ROOT / "sitemap.xml").write_text(build_sitemap(products, articles), encoding="utf-8")
    (ROOT / "robots.txt").write_text(build_robots(), encoding="utf-8")

    build_category_pages(products)
    build_product_pages(products)
    build_article_pages(articles)

    print(f"Built: {len(products)} product page(s), {len(articles)} article(s), "
          f"{len(CATEGORIES)} categories")


if __name__ == "__main__":
    main()
