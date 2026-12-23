import datetime
import email.mime.multipart
import email.mime.text
import html
import html.parser
import json
import os
import re
import smtplib
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
TURKEY_TZ = datetime.timezone(datetime.timedelta(hours=3))
HTTP_TIMEOUT = 30
GEMINI_TIMEOUT = 180
MAX_TOTAL_ITEMS = 60
MAX_DESC_LEN = 200
MAX_ARTICLE_CHARS = 1500


class ResmiGazeteParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fihrist_depth = 0
        self.in_link = False
        self.current_href = ""
        self.text_parts = []
        self.items = []

    def handle_starttag(self, tag, attrs):
        tag_lower = tag.lower()
        attr_dict = dict(attrs)
        if tag_lower == "div":
            classes = (attr_dict.get("class") or "").split()
            if self.fihrist_depth > 0:
                self.fihrist_depth += 1
            elif "fihrist-item" in classes:
                self.fihrist_depth = 1
        elif tag_lower == "a" and self.fihrist_depth > 0:
            href = (attr_dict.get("href") or "").strip()
            if href:
                self.in_link = True
                self.current_href = href
                self.text_parts = []

    def handle_endtag(self, tag):
        tag_lower = tag.lower()
        if tag_lower == "a" and self.in_link:
            raw_title = "".join(self.text_parts)
            clean_title = re.sub(r"\s+", " ", raw_title).strip()
            clean_title = re.sub(r"^[\s\u2013\u2014\-]+", "", clean_title).strip()
            if clean_title and self.current_href:
                full_url = urllib.parse.urljoin(
                    "https://www.resmigazete.gov.tr", self.current_href
                )
                self.items.append((clean_title, full_url))
            self.in_link = False
            self.current_href = ""
            self.text_parts = []
        elif tag_lower == "div" and self.fihrist_depth > 0:
            self.fihrist_depth -= 1

    def handle_data(self, data):
        if self.in_link:
            self.text_parts.append(data)


class PlainTextParser(html.parser.HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "svg", "head"}
    BLOCK_TAGS = {
        "p", "div", "br", "li", "tr", "td", "th",
        "h1", "h2", "h3", "h4", "h5", "h6",
        "article", "section", "header", "footer", "blockquote",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        tag_lower = tag.lower()
        if tag_lower in self.SKIP_TAGS:
            self.skip_depth += 1
        elif self.skip_depth == 0 and tag_lower in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag_lower = tag.lower()
        if tag_lower in self.SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
        elif self.skip_depth == 0 and tag_lower in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.skip_depth == 0:
            self.parts.append(data)

    def get_text(self):
        raw = "".join(self.parts)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        non_empty = [line for line in lines if line]
        return "\n".join(non_empty)


def strip_html(raw_html):
    if not raw_html:
        return ""
    parser = PlainTextParser()
    parser.feed(raw_html)
    parser.close()
    return re.sub(r"\s+", " ", parser.get_text()).strip()


def truncate_text(text, max_len):
    if not text:
        return ""
    if len(text) <= max_len:
        return text
    return text[: max_len - 3].rstrip() + "..."


def fetch_bytes(url, timeout=HTTP_TIMEOUT, retries=2, extra_headers=None):
    headers = {"User-Agent": USER_AGENT}
    if extra_headers:
        headers.update(extra_headers)
    last_error = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                content_type = resp.headers.get("Content-Type", "")
                return resp.read(), content_type
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(2)
    raise last_error


def decode_bytes(data, url="", force_windows_1254=False):
    is_rg_archive = "resmigazete.gov.tr" in url and "/eskiler/" in url
    if force_windows_1254 or is_rg_archive:
        return data.decode("windows-1254", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("windows-1254", errors="replace")


def read_lines_file(path):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def fetch_resmi_gazete(now_tr):
    date_iso = now_tr.strftime("%Y-%m-%d")
    date_display = now_tr.strftime("%d.%m.%Y")
    url = f"https://www.resmigazete.gov.tr/fihrist?tarih={date_iso}"
    print("Resmî Gazete okunuyor...", flush=True)
    try:
        raw_bytes, _ = fetch_bytes(url)
        html_text = decode_bytes(raw_bytes, url=url)
        parser = ResmiGazeteParser()
        parser.feed(html_text)
        parser.close()
        items = []
        for title, link in parser.items:
            items.append({
                "title": title,
                "link": link,
                "date": date_display,
                "source": "Resmî Gazete",
                "description": "",
            })
        print(f"Resmî Gazete: {len(items)} madde alındı.", flush=True)
        return items, f"Resmî Gazete: {len(items)} madde"
    except Exception as exc:
        msg = f"Resmî Gazete: Hata ({exc})"
        print(msg, flush=True)
        return [], msg


def get_local_tag(tag):
    return tag.split("}", 1)[-1].lower()


def find_child_text(element, tag_names):
    for child in element:
        if get_local_tag(child.tag) in tag_names:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def find_atom_link(element):
    fallback = ""
    for child in element:
        if get_local_tag(child.tag) == "link":
            href = (child.attrib.get("href") or "").strip()
            rel = (child.attrib.get("rel") or "alternate").strip().lower()
            if href:
                if rel == "alternate":
                    return href
                if not fallback:
                    fallback = href
            text = (child.text or "").strip()
            if text and not fallback:
                fallback = text
    return fallback


def parse_rss_items(xml_text, source_name, limit):
    cleaned = xml_text.lstrip("\ufeff \t\r\n")
    root = ET.fromstring(cleaned)
    root_tag = get_local_tag(root.tag)

    entries = []
    if root_tag == "feed":
        entries = [el for el in root if get_local_tag(el.tag) == "entry"]
    else:
        channel = None
        for child in root:
            if get_local_tag(child.tag) == "channel":
                channel = child
                break
        target = channel if channel is not None else root
        entries = [el for el in target if get_local_tag(el.tag) == "item"]

    items = []
    for entry in entries[:limit]:
        title = strip_html(find_child_text(entry, {"title"}))
        if root_tag == "feed":
            link = find_atom_link(entry)
            date_str = find_child_text(entry, {"published", "updated"})
            raw_desc = find_child_text(entry, {"summary", "content"})
        else:
            link = find_child_text(entry, {"link"}) or find_atom_link(entry)
            date_str = find_child_text(entry, {"pubdate", "date", "published", "updated"})
            raw_desc = find_child_text(entry, {"description", "summary", "encoded"})

        clean_desc = truncate_text(strip_html(raw_desc), MAX_DESC_LEN)
        if title and link:
            items.append({
                "title": title,
                "link": link.strip(),
                "date": date_str.strip() or "Tarih belirtilmedi",
                "source": source_name,
                "description": clean_desc,
            })
    return items


def fetch_rss_source(url, source_name, limit):
    raw_bytes, _ = fetch_bytes(url)
    xml_text = decode_bytes(raw_bytes, url=url)
    return parse_rss_items(xml_text, source_name, limit)


def fetch_ogm():
    url = "https://ogm.meb.gov.tr/meb_iys_dosyalar/xml/rss_duyurular.xml"
    print("MEB OGM duyuruları okunuyor...", flush=True)
    try:
        items = fetch_rss_source(url, "MEB OGM", 15)
        print(f"MEB OGM: {len(items)} madde alındı.", flush=True)
        return items, f"MEB OGM: {len(items)} madde"
    except Exception as exc:
        msg = f"MEB OGM: Hata ({exc})"
        print(msg, flush=True)
        return [], msg


def fetch_google_news(interests):
    if not interests:
        return [], "Google Haberler: İlgi alanı bulunmadığı için atlandı"
    print("Google Haberler okunuyor...", flush=True)
    all_items = []
    errors = []
    for interest in interests:
        encoded = urllib.parse.quote(interest, safe="")
        url = (
            f"https://news.google.com/rss/search?"
            f"q={encoded}+when:1d&hl=tr&gl=TR&ceid=TR:tr"
        )
        try:
            items = fetch_rss_source(url, f"Google Haberler ({interest})", 5)
            all_items.extend(items)
        except Exception as exc:
            errors.append(f"{interest}: {exc}")
    print(f"Google Haberler: {len(all_items)} madde alındı.", flush=True)
    if errors:
        status = f"Google Haberler: {len(all_items)} madde (kısmi hata: {'; '.join(errors)})"
    else:
        status = f"Google Haberler: {len(all_items)} madde"
    return all_items, status


def fetch_extra_rss(feed_urls):
    if not feed_urls:
        return [], []
    print("Ek RSS kaynakları okunuyor...", flush=True)
    source_lists = []
    statuses = []
    for url in feed_urls:
        parsed_host = urllib.parse.urlparse(url).netloc or url
        try:
            items = fetch_rss_source(url, parsed_host, 10)
            source_lists.append(items)
            print(f"{parsed_host}: {len(items)} madde alındı.", flush=True)
            statuses.append(f"{parsed_host}: {len(items)} madde")
        except Exception as exc:
            msg = f"{parsed_host}: Hata ({exc})"
            print(msg, flush=True)
            statuses.append(msg)
    return source_lists, statuses


def fetch_recent_issue_urls(repo, token):
    if not repo or not token:
        print("GitHub depo bilgisi bulunamadı, eski issue kontrolü atlandı.", flush=True)
        return set()
    print("Son 7 GitHub issue kontrol ediliyor...", flush=True)
    url = f"https://api.github.com/repos/{repo}/issues?state=all&per_page=7"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    try:
        raw_bytes, _ = fetch_bytes(url, extra_headers=headers)
        issues = json.loads(raw_bytes.decode("utf-8"))
        seen = set()
        for issue in issues:
            body = issue.get("body") or ""
            for found in re.findall(r"https?://[^\s\)\]\>\"\'<]+", body):
                seen.add(found.rstrip(".,;:"))
        print(f"Eski issue'lardan {len(seen)} bağlantı toplandı.", flush=True)
        return seen
    except Exception as exc:
        print(f"Eski issue'lar okunamadı: {exc}", flush=True)
        return set()


def deduplicate_and_limit(source_lists, seen_urls, max_items=MAX_TOTAL_ITEMS):
    seen_now = set(seen_urls)
    cleaned_lists = []
    for src_items in source_lists:
        unique_src = []
        for item in src_items:
            link = item["link"].strip()
            normalized = link.rstrip(".,;:")
            if link in seen_now or normalized in seen_now:
                continue
            seen_now.add(link)
            seen_now.add(normalized)
            unique_src.append(item)
        if unique_src:
            cleaned_lists.append(unique_src)

    combined = []
    idx = 0
    while len(combined) < max_items:
        added_in_round = False
        for src_items in cleaned_lists:
            if idx < len(src_items):
                combined.append(src_items[idx])
                added_in_round = True
                if len(combined) >= max_items:
                    break
        if not added_in_round:
            break
        idx += 1
    return combined


def call_gemini_single(prompt, api_key, model_name):
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{urllib.parse.quote(model_name, safe='')}:generateContent"
    )
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}]
    }).encode("utf-8")
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=GEMINI_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {exc.code}: {err_body or exc.reason}") from exc

    data = json.loads(raw)
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Boş Gemini yanıtı: {raw[:300]}")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts if "text" in part).strip()
    if not text:
        raise RuntimeError("Gemini yanıtında metin alanı bulunamadı.")
    return text


def call_gemini(prompt, api_key, primary_model, fallback_model):
    if not api_key:
        return None, primary_model, "GEMINI_API_KEY tanımlı değil."

    errors = []
    for attempt in range(3):
        try:
            text = call_gemini_single(prompt, api_key, primary_model)
            note = "; ".join(errors) if errors else ""
            return text, primary_model, note
        except Exception as exc:
            errors.append(f"{primary_model} deneme {attempt + 1}: {exc}")
            print(f"Gemini ({primary_model}) hatası: {exc}", flush=True)
            if attempt < 2:
                print("20 saniye bekleniyor...", flush=True)
                time.sleep(20)

    if fallback_model and fallback_model != primary_model:
        print(f"Yedek model deneniyor ({fallback_model})...", flush=True)
        try:
            text = call_gemini_single(prompt, api_key, fallback_model)
            return text, fallback_model, "; ".join(errors)
        except Exception as exc:
            errors.append(f"{fallback_model} yedek: {exc}")
            print(f"Yedek model ({fallback_model}) hatası: {exc}", flush=True)

    return None, primary_model, "; ".join(errors)


def extract_json_array(raw_text):
    if not raw_text:
        return None
    start = raw_text.find("[")
    if start == -1:
        return None
    try:
        decoder = json.JSONDecoder()
        parsed, _ = decoder.raw_decode(raw_text, start)
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError:
        pass
    end = raw_text.rfind("]")
    if end != -1 and end > start:
        try:
            parsed = json.loads(raw_text[start : end + 1])
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


def validate_selection(parsed_json, total_items):
    if not isinstance(parsed_json, list):
        return None
    selections = []
    total_count = 0
    for entry in parsed_json:
        if not isinstance(entry, dict):
            return None
        interest = str(entry.get("ilgi_alani") or "").strip()
        raw_nums = entry.get("maddeler")
        if not isinstance(raw_nums, list):
            return None
        valid_nums = []
        for num in raw_nums:
            if isinstance(num, int) and 1 <= num <= total_items:
                if num not in valid_nums and total_count < 10 and len(valid_nums) < 3:
                    valid_nums.append(num)
                    total_count += 1
        selections.append({"ilgi_alani": interest, "maddeler": valid_nums})
    return selections


def build_selection_prompt(interests, items):
    interests_block = "\n".join(f"- {interest}" for interest in interests)
    items_lines = []
    for idx, item in enumerate(items, start=1):
        desc = item["description"] or "Yok"
        items_lines.append(
            f"{idx}. Başlık: {item['title']} | Kaynak: {item['source']} | "
            f"Tarih: {item['date']} | Açıklama: {desc}"
        )
    items_block = "\n".join(items_lines)
    return (
        "Sen bir eğitim ve mevzuat bülteni editörüsün. Aşağıdaki ilgi alanları için "
        "haber ve duyuru listesinden en ilgili maddeleri seç.\n\n"
        "Kurallar:\n"
        "- Her ilgi alanı için en fazla 3 madde seç.\n"
        "- Tüm ilgi alanları toplamında en fazla 10 madde seç.\n"
        "- Listede olmayan hiçbir madde numarası uydurma; yalnızca verilen numaraları kullan.\n"
        "- Bir ilgi alanı için uygun madde yoksa maddeler listesini [] bırak.\n"
        '- Cevabı YALNIZCA geçerli bir JSON dizisi olarak ver, başka metin ekleme:\n'
        '  [{"ilgi_alani": "...", "maddeler": [1, 2]}]\n\n'
        f"İlgi alanları:\n{interests_block}\n\n"
        f"Maddeler:\n{items_block}\n"
    )


def fetch_article_texts(selected_nums, items):
    texts = {}
    unique_nums = []
    for num in selected_nums:
        if num not in unique_nums:
            unique_nums.append(num)

    print(f"{len(unique_nums)} seçilen maddenin içeriği getiriliyor...", flush=True)
    for num in unique_nums:
        item = items[num - 1]
        fallback_text = item["title"]
        if item["description"]:
            fallback_text = f"{item['title']}\n{item['description']}"
        try:
            raw_bytes, content_type = fetch_bytes(item["link"])
            ct_lower = content_type.lower()
            if "pdf" in ct_lower or item["link"].lower().endswith(".pdf"):
                texts[num] = fallback_text
                continue
            html_str = decode_bytes(raw_bytes, url=item["link"])
            parser = PlainTextParser()
            parser.feed(html_str)
            parser.close()
            plain = parser.get_text().strip()
            if plain:
                texts[num] = plain[:MAX_ARTICLE_CHARS]
            else:
                texts[num] = fallback_text
        except Exception as exc:
            print(f"Madde {num} içeriği alınamadı ({exc}), kısa açıklamayla devam ediliyor.", flush=True)
            texts[num] = fallback_text
    return texts


def build_summary_prompt(interests, selections, items, article_texts):
    grouped_blocks = []
    selection_map = {}
    for entry in selections:
        key = entry["ilgi_alani"].strip().lower()
        selection_map[key] = entry["maddeler"]

    for interest in interests:
        nums = selection_map.get(interest.strip().lower(), [])
        if not nums:
            for entry in selections:
                if interest.lower() in entry["ilgi_alani"].lower() or entry["ilgi_alani"].lower() in interest.lower():
                    nums = entry["maddeler"]
                    break
        if not nums:
            grouped_blocks.append(f"İlgi alanı: {interest}\nSeçilen madde yok.")
            continue

        lines = [f"İlgi alanı: {interest}"]
        for num in nums:
            item = items[num - 1]
            content = article_texts.get(num, item["title"])
            lines.append(
                f"- Başlık: {item['title']}\n"
                f"  Bağlantı: {item['link']}\n"
                f"  Kaynak: {item['source']}\n"
                f"  Tarih: {item['date']}\n"
                f"  Metin:\n{content}"
            )
        grouped_blocks.append("\n".join(lines))

    all_data = "\n\n---\n\n".join(grouped_blocks)
    return (
        "Aşağıdaki seçilmiş maddeleri ve metinlerini kullanarak Türkçe bir günlük bülten (Markdown) yaz.\n\n"
        "Kesin kurallar:\n"
        "1. Her ilgi alanını tam olarak şu ara başlıkla yaz: ### <ilgi alanı>\n"
        "2. Seçilen maddesi olmayan ilgi alanının altına yalnızca şu cümleyi yaz: Bugün yeni bir şey yok.\n"
        "3. Her maddeyi tam olarak şu biçimde yaz:\n"
        "   *[Başlık](bağlantı)* [Kaynak adı] · tarih\n"
        "   Altına 2-3 cümlelik akıcı bir Türkçe özet yaz; son cümle 'bu neden benim için önemli' sorusuna cevap versin.\n"
        "4. Başlıkları ve bağlantıları harfi harfine aynen koru.\n"
        "5. Yalnızca aşağıda verilen metinlere dayan; dışarıdan bilgi veya yorum uydurma.\n"
        "6. Yabancı dildeki haberleri Türkçe özetle.\n"
        "7. Başka giriş veya kapanış cümlesi ekleme; doğrudan ilk ### başlığıyla başla.\n\n"
        f"Veriler:\n\n{all_data}\n"
    )


def build_source_status_section(statuses, gemini_info):
    lines = ["## Kaynak durumu", ""]
    for st in statuses:
        lines.append(f"- {st}")
    lines.append(f"- Gemini: {gemini_info}")
    return "\n".join(lines)


def build_failure_report(error_msg, statuses, items, gemini_info):
    lines = [
        "Gemini'ye ulaşılamadı veya geçerli bir yanıt alınamadı.",
        "",
        f"**Hata:** {error_msg}",
        "",
        build_source_status_section(statuses, gemini_info),
        "",
        "## Toplanan başlıklar (en fazla 20)",
        "",
    ]
    for item in items[:20]:
        lines.append(
            f"- [{item['title']}]({item['link']}) ({item['source']} · {item['date']})"
        )
    if not items:
        lines.append("- Hiç madde toplanamadı.")
    return "\n".join(lines)


def create_github_issue(repo, token, owner, title, body):
    if not repo or not token:
        print("GITHUB_REPOSITORY veya GITHUB_TOKEN eksik, issue açılamadı.", flush=True)
        return None
    print(f"GitHub issue açılıyor: {title}", flush=True)
    url = f"https://api.github.com/repos/{repo}/issues"
    payload_dict = {"title": title, "body": body}
    if not owner and "/" in repo:
        owner = repo.split("/", 1)[0]
    if owner:
        payload_dict["assignees"] = [owner]
    payload = json.dumps(payload_dict).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                issue_url = data.get("html_url")
                print(f"Issue oluşturuldu: {issue_url}", flush=True)
                return issue_url
        except Exception as exc:
            print(f"Issue açma hatası (deneme {attempt + 1}): {exc}", flush=True)
            if attempt < 2:
                time.sleep(2)
    return None


def markdown_to_simple_html(md_text):
    tokens = []

    def replace_link(match):
        label = html.escape(match.group(1))
        href = html.escape(match.group(2), quote=True)
        token = f"@@LINK{len(tokens)}@@"
        tokens.append(f'<a href="{href}">{label}</a>')
        return token

    escaped_lines = []
    for raw_line in md_text.splitlines():
        line = raw_line.strip()
        if not line:
            escaped_lines.append("")
            continue
        heading_level = 0
        if line.startswith("### "):
            heading_level = 3
            line = line[4:]
        elif line.startswith("## "):
            heading_level = 2
            line = line[3:]
        elif line.startswith("# "):
            heading_level = 1
            line = line[2:]

        is_list = False
        if not heading_level and line.startswith("- "):
            is_list = True
            line = line[2:]

        line = re.sub(r"\[([^\]]+)\]\((https?://[^\s\)]+)\)", replace_link, line)
        line = html.escape(line)
        line = re.sub(r"\*\*([^\*]+)\*\*", r"<strong>\1</strong>", line)
        line = re.sub(r"\*([^\*]+)\*", r"<em>\1</em>", line)

        for idx, anchor in enumerate(tokens):
            line = line.replace(f"@@LINK{idx}@@", anchor)

        if heading_level:
            escaped_lines.append(f"<h{heading_level}>{line}</h{heading_level}>")
        elif is_list:
            escaped_lines.append(f"<li>{line}</li>")
        else:
            escaped_lines.append(f"<p>{line}</p>")

    html_parts = []
    in_ul = False
    for part in escaped_lines:
        if part.startswith("<li>"):
            if not in_ul:
                html_parts.append("<ul>")
                in_ul = True
            html_parts.append(part)
        else:
            if in_ul:
                html_parts.append("</ul>")
                in_ul = False
            if part:
                html_parts.append(part)
    if in_ul:
        html_parts.append("</ul>")

    return (
        "<html><body style='font-family: Arial, sans-serif; line-height: 1.5; color: #222;'>"
        + "\n".join(html_parts)
        + "</body></html>"
    )


def send_gmail(subject, md_body, issue_url):
    gmail_addr = (os.environ.get("GMAIL_ADDRESS") or "").strip()
    gmail_pass = (os.environ.get("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    if not gmail_addr or not gmail_pass:
        print("Gmail bilgileri tanımlı değil, e-posta gönderimi atlandı.", flush=True)
        return

    print("E-posta gönderiliyor...", flush=True)
    plain_body = md_body
    if issue_url:
        plain_body += f"\n\nGitHub Issue bağlantısı: {issue_url}\n"

    html_body = markdown_to_simple_html(md_body)
    if issue_url:
        safe_url = html.escape(issue_url, quote=True)
        html_body = html_body.replace(
            "</body></html>",
            f'<hr><p>GitHub Issue: <a href="{safe_url}">{safe_url}</a></p></body></html>',
        )

    msg = email.mime.multipart.MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_addr
    msg["To"] = gmail_addr
    msg.attach(email.mime.text.MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(email.mime.text.MIMEText(html_body, "html", "utf-8"))

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=HTTP_TIMEOUT, context=context) as server:
            server.login(gmail_addr, gmail_pass)
            server.sendmail(gmail_addr, [gmail_addr], msg.as_string())
        print("E-posta başarıyla gönderildi.", flush=True)
    except Exception as exc:
        print(f"E-posta gönderilemedi: {exc}", flush=True)


def main():
    now_tr = datetime.datetime.now(TURKEY_TZ)
    today_display = now_tr.strftime("%d.%m.%Y")
    print(f"Gece ajanı başlatıldı ({today_display}).", flush=True)

    interests = read_lines_file("ilgi_alanlari.txt")
    print(f"{len(interests)} ilgi alanı okundu.", flush=True)
    extra_feeds = read_lines_file("kaynaklar.txt")

    rg_items, rg_status = fetch_resmi_gazete(now_tr)
    ogm_items, ogm_status = fetch_ogm()
    gnews_items, gnews_status = fetch_google_news(interests)
    extra_lists, extra_statuses = fetch_extra_rss(extra_feeds)

    statuses = [rg_status, ogm_status, gnews_status] + extra_statuses
    all_source_lists = [rg_items, ogm_items, gnews_items] + extra_lists

    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    owner = (os.environ.get("GITHUB_REPOSITORY_OWNER") or "").strip()

    seen_urls = fetch_recent_issue_urls(repo, token)
    items = deduplicate_and_limit(all_source_lists, seen_urls, MAX_TOTAL_ITEMS)
    print(f"Tekilleştirme sonrası toplam {len(items)} madde hazır.", flush=True)

    gemini_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    primary_model = (os.environ.get("GEMINI_MODEL") or "gemini-4-hydrogen").strip()
    fallback_model = (os.environ.get("GEMINI_FALLBACK_MODEL") or "gemini-3.8-flash").strip()

    issue_title = f"Günlük bülten - {today_display}"
    bulletin_body = ""

    if not items:
        print("Yeni madde bulunamadı, boş bülten hazırlanıyor.", flush=True)
        sections = [f"### {interest}\n\nBugün yeni bir şey yok." for interest in interests]
        gemini_info = "Yeni madde olmadığı için çağrı yapılmadı"
        bulletin_body = "\n\n".join(sections) + "\n\n" + build_source_status_section(statuses, gemini_info)
    else:
        print("Gemini seçim yapıyor...", flush=True)
        sel_prompt = build_selection_prompt(interests, items)
        sel_raw, sel_model, sel_err = call_gemini(
            sel_prompt, gemini_key, primary_model, fallback_model
        )
        print("Gemini seçim çağrısı tamamlandı, 5 saniye bekleniyor...", flush=True)
        time.sleep(5)

        parsed_sel = extract_json_array(sel_raw) if sel_raw else None
        validated_sel = validate_selection(parsed_sel, len(items)) if parsed_sel is not None else None

        if validated_sel is None:
            err_detail = sel_err or "Geçerli JSON seçimi alınamadı."
            if sel_raw:
                err_detail += f" (Ham yanıt başlangıcı: {sel_raw[:150]})"
            gemini_info = f"Model: {sel_model}, Hata: {err_detail}"
            issue_title = "Gemini'ye ulaşılamadı"
            bulletin_body = build_failure_report(err_detail, statuses, items, gemini_info)
        else:
            selected_nums = [num for entry in validated_sel for num in entry["maddeler"]]
            if not selected_nums:
                print("Seçilecek madde bulunmadı, 2. Gemini çağrısı atlanıyor.", flush=True)
                sections = [f"### {interest}\n\nBugün yeni bir şey yok." for interest in interests]
                gemini_info = f"Seçim modeli: {sel_model} (seçilen madde: 0)"
                if sel_err:
                    gemini_info += f" | Not: {sel_err}"
                bulletin_body = "\n\n".join(sections) + "\n\n" + build_source_status_section(statuses, gemini_info)
            else:
                article_texts = fetch_article_texts(selected_nums, items)
                print("Gemini bülten özetini yazıyor...", flush=True)
                sum_prompt = build_summary_prompt(interests, validated_sel, items, article_texts)
                sum_raw, sum_model, sum_err = call_gemini(
                    sum_prompt, gemini_key, primary_model, fallback_model
                )
                if not sum_raw:
                    err_detail = sum_err or "Özet çağrısından yanıt alınamadı."
                    gemini_info = f"Seçim: {sel_model}, Özet: {sum_model}, Hata: {err_detail}"
                    issue_title = "Gemini'ye ulaşılamadı"
                    bulletin_body = build_failure_report(err_detail, statuses, items, gemini_info)
                else:
                    gemini_info = f"Seçim modeli: {sel_model}, Özet modeli: {sum_model}"
                    all_notes = [n for n in (sel_err, sum_err) if n]
                    if all_notes:
                        gemini_info += f" | Uyarılar: {' ; '.join(all_notes)}"
                    bulletin_body = (
                        sum_raw.strip()
                        + "\n\n"
                        + build_source_status_section(statuses, gemini_info)
                    )

    issue_url = create_github_issue(repo, token, owner, issue_title, bulletin_body)
    send_gmail(issue_title, bulletin_body, issue_url)
    print("Gece ajanı görevini tamamladı.", flush=True)


if __name__ == "__main__":
    main()
