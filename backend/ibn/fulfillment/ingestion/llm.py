import functools
import ipaddress
import json
import math
import os
import re
import socket
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from ...ssot import runtime
from . import entities
from .parser import (ACL_EXAMPLE, ALL_LINKS_WORDS, ALL_SITES_WORDS, APP_WORDS, BALANCE_WORDS, BRANCHES_WORDS, ERR_ALLOW,
                     ERR_MEASURE, ERR_QOS, ERR_UNKNOWN, ERR_VLAN_ISOLATE, EXAMPLES, FALLBACK_WORDS, HUB_WORDS, LAN_NAME_OK, MEASURE_WORDS, PRIO_WORDS,
                     QOS_EXAMPLE, QOS_WORDS,
                     ROUTE_EXAMPLE, SDWAN_EXAMPLE, SDWAN_WORDS, SERVICE_WORDS, SITE_RE, SLA_RE, SUBNET_RE, VLAN_TAG_RE, WAN_WORDS, NEW_SWITCH_RE,
                     IntentError, hosts_of, lan_name_of, left_paths, new_hosts_of, parse, plain, positions, qos_rates, seg_refs, service_of,
                     sla_of, switch_of)


def _ai_on(code):
    """Chức năng AI có bật không (cài đặt ở trang Hệ thống › Chức năng hệ thống); lỗi đọc cài đặt -> coi như bật."""
    try:
        from ...ai import settings as ai
        return ai.on(code)
    except Exception:
        return True


def _ai_get(code, key, default):
    """Đọc cài đặt chức năng AI, lỗi thì dùng mặc định"""
    try:
        from ...ai import settings as ai
        return ai.get(code, key, default)
    except Exception:
        return default

SETTINGS_KEY = "nlu_settings"
CONNECT_S = 4
MAX_TOKENS = 512
MAX_TOKENS_MANY = 1536
MAX_TOKENS_API = 4096
ANY_TRAFFIC_WORDS = ["luu luong", "traffic", "du lieu"]
PATH_WORDS = ["wan", "duong truyen", "chon duong", "duong nao", "duong tot nhat"]
_warm = {"mark": None}
PROVIDERS = {
    "local": {"label": "Cục bộ (Ollama / LM Studio)", "group": "local", "kind": "openai",
              "base_url": "http://127.0.0.1:11434/v1", "key": False, "env": None, "model": ""},
    "openai": {"label": "OpenAI (GPT)", "group": "api", "kind": "openai", "base_url": "https://api.openai.com/v1",
               "key": True, "env": "OPENAI_API_KEY", "model": ""},
    "gemini": {"label": "Google (Gemini)", "group": "api", "kind": "gemini",
               "base_url": "https://generativelanguage.googleapis.com/v1beta", "key": True, "env": "GEMINI_API_KEY",
               "model": ""},
    "compatible": {"label": "Dịch vụ tương thích OpenAI khác", "group": "api", "kind": "openai", "base_url": "",
                   "key": True, "env": None, "model": ""},
}
DEFAULT_TIMEOUT = 30
TYPES = ("vlan", "block", "lan", "lan_add", "lan_delete", "sdwan", "qos", "route", "acl", "unsupported", "unknown")
REASONS = {"vlan_isolate": ERR_VLAN_ISOLATE, "allow": ERR_ALLOW, "qos_other": ERR_QOS, "measure": ERR_MEASURE}
SUPPORTED = ("Hiện hỗ trợ: VLAN, LAN, chặn truy cập giữa 2 host, chọn đường WAN theo ứng dụng (SD-WAN), QoS của host "
             "(tối đa, bảo đảm tối thiểu, ưu tiên), định tuyến giữa các LAN / VLAN, ACL giữa các LAN / VLAN trên router "
             "gateway.")
ERR_BLOCK = 'Cần hai host khác nhau, ví dụ: "Chặn h1 truy cập h3".'
SERVICE_PORTS = {"web": ["80", "443", "8080"], "ssh": ["22"], "telnet": ["23"], "ping": [], "dns": ["53"], "ftp": ["20", "21"], "rdp": ["3389"],
                 "smb": ["139", "445"]}
REASON_WORDS = {
    "vlan_isolate": ["vlan", "cach ly", "tach", "isolate", "phan doan"],
    "allow": ["cho phep", "allow", "permit", "bo chan", "go chan", "mo", "thong", "lien lac", "truy cap", "ket noi", "thay nhau", "giao tiep"],
    "qos_other": [*QOS_WORDS, *PRIO_WORDS, "nhanh", "cham", "lag", "giat", "muot", "speed", "fast", "faster", "slow", "thong luong", "throughput"],
    "measure": [*MEASURE_WORDS, "bang thong", "toc do", "kiem tra", "thong luong", "throughput", "bandwidth", "speed", "test", "ping", "do tre"],
}
MEASURE_VERB = re.compile(r"(?<!\w)đo(?!\w)", re.IGNORECASE)
HOST_OK = re.compile(r"^h\d{1,6}$")
SWITCH_OK = re.compile(r"^[a-z][a-z0-9_-]*\d+$")
SITE_OK = re.compile(r"^[A-Z][A-Z0-9_-]{0,31}$")
ASK = {
    "vlan": {"vlan_id": "số VLAN", "hosts": "những máy nào thuộc VLAN{name}"},
    "block": {"src": "chặn máy nào truy cập máy nào", "dst": "chặn máy nào truy cập máy nào"},
    "lan": {"name": "tên LAN", "subnet": "dải IP của LAN{name}",
            "hosts": "những máy nào thuộc LAN{name} (máy có sẵn hoặc số host mới)"},
    "lan_add": {"name": "thêm vào LAN nào", "hosts": "thêm máy nào vào LAN{name} (hoặc mấy host mới)"},
    "lan_delete": {"name": "xóa LAN nào"},
    "sdwan": {"app": "ứng dụng nào (thoại, họp video, ERP, web, sao lưu hay mọi lưu lượng)",
              "preferred": "đi đường WAN nào (MPLS, Internet hay LTE)"},
    "qos": {"hosts": "áp QoS cho máy nào", "rate": "mức băng thông tối đa / bảo đảm (Mbps) hoặc mức ưu tiên"},
    "route": {"lans": "định tuyến giữa những LAN / VLAN nào (ít nhất hai)"},
    "acl": {"src": "chặn LAN / VLAN nào", "dst": "không cho truy cập LAN / VLAN nào"},
}
ASK_EXAMPLE = {"vlan": '"Tạo VLAN 20 tên {name} cho h3, h4"', "block": '"Chặn h1 truy cập h3"',
               "lan": '"Tạo LAN {name} 192.168.10.0/24 cho h1, h2"', "lan_add": '"Đưa h3 vào LAN {name}"',
               "lan_delete": '"Xóa LAN {name}"', "sdwan": SDWAN_EXAMPLE, "qos": QOS_EXAMPLE, "route": ROUTE_EXAMPLE,
               "acl": ACL_EXAMPLE}


class LLMError(Exception):
    def __init__(self, msg, status=None):
        """Lỗi khi gọi LLM, kèm mã HTTP nếu có"""
        super().__init__(msg)
        self.status = status


class LLMOutputError(LLMError):
    pass


class LLMTimeout(LLMError):
    pass


class NeedInfo(IntentError):
    def __init__(self, msg, type_, params, missing):
        """Câu hiểu được nhưng còn thiếu thông tin cần hỏi lại"""
        super().__init__(msg)
        self.type, self.params, self.missing = type_, params, missing


_RULES = """Bạn là bộ hiểu câu của một hệ thống mạng dựa trên intent (IBN). Đọc MỘT câu intent quản trị mạng (tiếng Việt
hoặc tiếng Anh) và trả về DUY NHẤT một đối tượng JSON, không giải thích. Trường không dùng thì để null (mảng để []).

Các loại ("type") và trường cần điền:
- vlan: gán host vào một VLAN. vlan_id (số), name (tên VLAN, "" nếu không nói), hosts.
- block: chặn host nguồn truy cập host đích. src, dst.
- lan: tạo LAN có dải IP riêng. name (viết liền, giữ hoa thường), subnet ("a.b.c.d/n"), vlan_id (null nếu không nói),
  hosts (host có sẵn đưa vào LAN), new_hosts (số host mới, 0 nếu không có), new_switch (true nếu nói tạo switch mới),
  switch (switch để nối vào, vd "core1", null nếu không nói).
- lan_add: thêm vào LAN đã có. name, hosts, new_hosts, switch.
- lan_delete: xóa LAN. name.
- sdwan: chọn đường WAN cho một ứng dụng. app (voip = thoại, video = họp video, erp, web, backup = sao lưu, all = mọi
  lưu lượng), site (chi nhánh: "CN1", "CN2"..., hoặc tên site viết HOA; null = mọi chi nhánh), peer (site đầu kia:
  null = trụ sở; "CN3" khi câu nói giữa hai site "giữa CN2 và CN3"; "branches" khi nói giữa các chi nhánh với nhau;
  "all" khi nói giữa mọi site / toàn mạng), preferred (đường ưu tiên: mpls | internet | lte; 4G/5G/di động = lte,
  băng rộng = internet), balance (các đường CHIA TẢI cùng đường ưu tiên khi câu nói chia tải / cân bằng tải / dùng
  đồng thời, vd "chia tải MPLS và Internet" -> preferred mpls, balance ["internet"]; "chia tải mọi đường" -> preferred
  mpls, balance ["internet", "lte"]; không nói chia tải thì []), fallback (đường dự phòng hoặc null), latency (ms),
  jitter (ms), loss (%) nếu câu nêu ngưỡng SLA.
- qos: QoS của host. hosts; rate = băng thông TỐI ĐA (Mbps; 1 Gbps = 1000); min = băng thông BẢO ĐẢM tối thiểu (Mbps);
  priority = "high" (ưu tiên, ưu tiên cao) | "low" (ưu tiên thấp, hạ ưu tiên). Điền đúng trường câu nói, còn lại null.
- route: định tuyến / cho liên lạc giữa các LAN hoặc VLAN. lans (tên LAN), vlans (DANH SÁCH số VLAN, vd [10, 20]) —
  tổng cộng ít nhất hai.
- acl: chặn một LAN / VLAN truy cập một LAN / VLAN khác (lọc trên router gateway). Phía nguồn: src (tên LAN) hoặc
  src_vlan (số VLAN); phía đích: dst (tên LAN) hoặc dst_vlan (số VLAN); service (web | ssh | telnet | ping | dns | ftp
  | rdp | smb) nếu câu chỉ chặn một dịch vụ, null = mọi lưu lượng. Chặn giữa hai HOST (h1, h3) là block, không phải acl.
- unsupported: câu về mạng nhưng hệ thống chưa làm. reason: vlan_isolate (cách ly các VLAN — vốn đã cách ly),
  allow (cho phép hai host liên lạc), qos_other (tăng tốc, QoS theo ứng dụng / cả LAN), measure (đo / kiểm tra
  băng thông), other (việc khác).
- unknown: không phải intent cấu hình mạng.

Quy tắc:
- Host luôn viết dạng hN: "máy 4", "host 4", "PC4" -> h4; "tất cả máy" -> mọi host trong ngữ cảnh mạng.
- CHỈ điền giá trị CÓ TRONG CÂU: host, số VLAN, dải IP, con số, tên switch / chi nhánh. Câu không nêu thì để null / []
  và vẫn trả đúng loại (hệ thống sẽ hỏi lại người dùng) — không tự chọn, không chép host / số / dải IP từ ví dụ.
- Số viết bằng chữ đổi ra số ("ba host mới" -> new_hosts 3). Tên LAN / VLAN giữ như người dùng viết; tên suy từ mô tả
  ("phòng kế toán") thì viết liền, không dấu: KeToan.
- lan_add chỉ khi thêm vào LAN ĐÃ CÓ; câu nêu dải IP cho một nhóm máy là lan.
- "Cho h1 và h3 liên lạc", "mở chặn" là allow (unsupported), không phải block.
- sdwan: câu nêu hai đường mà không nói chia tải hay dự phòng ("đi MPLS và Internet") thì để balance [] và fallback null
  với đường thứ hai — hệ thống sẽ hỏi lại; "trụ sở", "HQ" là đầu kia mặc định (peer null).

Ví dụ (câu -> các trường khác null / []):
"""


def _flat(type_, params):
    """(type, params) -> các trường JSON có giá trị, dùng để viết ví dụ trong lời nhắc"""
    out = {"type": type_}
    for k, v in params.items():
        if k == "sla":
            out.update({kk: vv for kk, vv in v.items() if vv is not None})
        elif v not in (None, "", [], 0, False) or k in ("name", "new_hosts"):
            out[k] = v
    return out


@functools.lru_cache(maxsize=1)
def system_prompt():
    """Lời nhắc hệ thống (cố định giữa các lần gọi: nhà cung cấp cache được phần đầu lời nhắc)."""
    lines = [_RULES]
    for text in EXAMPLES:
        lines.append(f'"{text}" -> {json.dumps(_flat(*parse(text)), ensure_ascii=False)}')
    for text, reason in (("Cách ly VLAN 10 và VLAN 20", "vlan_isolate"), ("Tăng tốc độ cho h1", "qos_other")):
        lines.append(f'"{text}" -> {json.dumps({"type": "unsupported", "reason": reason})}')
    for text, obj in (("Chặn máy 2 truy cập máy 5", {"type": "block", "src": "h2", "dst": "h5"}),
                      ("Cho phòng nhân sự một VLAN riêng", {"type": "vlan", "vlan_id": None, "name": "NhanSu", "hosts": []}),
                      ("Giới hạn băng thông phòng kỹ thuật", {"type": "qos", "hosts": [], "rate": None})):
        lines.append(f'"{text}" -> {json.dumps(obj, ensure_ascii=False)}')
    return "\n".join(lines)


def context_of(intents, topo):
    """Ngữ cảnh mạng gửi kèm câu (tên, không có cấu hình thiết bị): host, switch, LAN / VLAN đã có, site SD-WAN."""
    ctx = {}
    if topo:
        ctx["host"] = sorted(topo.get("hosts", {}), key=lambda h: (len(h), h))[:80]
        ctx["switch"] = list(topo.get("switches", []))[:40]
        labels = topo.get("labels") or {}
        shown = [f"{h} = {labels[h]}" for h in ctx["host"] if labels.get(h) and labels[h] != h]
        if shown:
            ctx["tên hiển thị"] = shown[:80]
        if topo.get("sdwan"):
            ctx["site SD-WAN"] = [f"{s} ({v.get('label') or s}{', trụ sở' if v.get('hub') else ''})"
                                  for s, v in topo["sdwan"]["sites"].items()]
    lans = [f"{i['params']['name']} (VLAN {i['params'].get('vlan_id')}, {i['params'].get('subnet')})"
            for i in intents or [] if i["type"] == "lan"]
    vlans = [f"VLAN {i['params']['vlan_id']}" + (f" {i['params']['name']}" if i["params"].get("name") else "")
             for i in intents or [] if i["type"] == "vlan"]
    if lans:
        ctx["LAN đã có"] = lans[:40]
    if vlans:
        ctx["VLAN đã có"] = vlans[:40]
    return ctx


def user_prompt(text, context=None, examples=None, original=None):
    """Lời nhắc cho một câu: ngữ cảnh mạng đứng đầu (giống nhau giữa các lần gọi), rồi câu ví dụ, rồi câu intent."""
    lines = []
    if context:
        lines.append("Ngữ cảnh mạng (chỉ để hiểu tên):")
        lines += [f"- {k}: {', '.join(map(str, v))}" for k, v in context.items() if v]
    if examples:
        lines.append("Ví dụ gần giống đã được người quản trị xác nhận (chỉ để hiểu cách nói, KHÔNG chép giá trị):")
        lines += [f"- {json.dumps(e['text'], ensure_ascii=False)} -> {json.dumps(e['json'], ensure_ascii=False)}" for e in examples]
    if original and original != text:
        lines.append(f"Câu intent: {json.dumps(text, ensure_ascii=False)} (câu gốc người dùng gõ: "
                     f"{json.dumps(original, ensure_ascii=False)})")
    else:
        lines.append(f"Câu intent: {json.dumps(text, ensure_ascii=False)}")
    return "\n".join(lines)


def _json_of(text):
    """Đối tượng JSON trong câu trả lời (bỏ khung ```json nếu model tự thêm)."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s)
    try:
        obj = json.loads(s)
    except ValueError:
        m = re.search(r"\{.*\}", s, re.S)
        try:
            obj = json.loads(m.group()) if m else None
        except ValueError:
            obj = None
    if not isinstance(obj, dict):
        raise LLMOutputError("LLM không trả về JSON hợp lệ")
    return obj


LIST_FIELDS = ("hosts", "lans", "vlans", "balance")
HOST_TYPES = ("vlan", "lan", "lan_add", "qos")


def _as_list(v):
    """Trường danh sách của câu trả lời LLM: None / rỗng -> [], một giá trị đơn ("h1", 10) -> [giá trị đó]."""
    if v is None or v == "":
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _hosts(v):
    """Danh sách tên máy LLM trả về đã kiểm tra hợp lệ, bỏ trùng"""
    out = []
    for h in _as_list(v):
        h = str(h).strip().lower()
        if not HOST_OK.match(h):
            raise LLMOutputError(f"tên host không hợp lệ: {h}")
        out.append(h)
    return list(dict.fromkeys(out))


def _int(v):
    """Giá trị số nguyên LLM trả về, sai thì LLMError"""
    if v is None or v == "":
        return None
    if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
        raise LLMOutputError(f"giá trị không phải số nguyên: {v}")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise LLMOutputError(f"giá trị không phải số nguyên: {v}") from None


def _num(v):
    """Giá trị số không âm LLM trả về, sai thì LLMError"""
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise LLMOutputError(f"giá trị không phải số: {v}") from None
    if not math.isfinite(x):
        raise LLMOutputError(f"giá trị không phải số: {v}")
    if x < 0:
        raise LLMOutputError(f"giá trị âm: {v}")
    return x


def _str(v):
    """Chuỗi đã bỏ khoảng trắng, rỗng thì None"""
    s = str(v).strip() if v is not None else ""
    return s or None


def _choice(v, table):
    """Giá trị thuộc bảng {khóa: [cách nói]}: nhận cả khóa lẫn cách nói đồng nghĩa ("4G" -> "lte")."""
    s = _str(v)
    if s is None:
        return None
    s = s.lower()
    if s in table:
        return s
    p = plain(s)
    hit = next((k for k, words in table.items() if p == k or p in words), None)
    if hit is None:
        raise LLMOutputError(f"giá trị không hợp lệ: {v}")
    return hit


def _lan_name(v):
    """Tên LAN hợp lệ hoặc None"""
    s = _str(v)
    return s if s and LAN_NAME_OK.match(s) else None


def _switch(v):
    """Tên switch hợp lệ (bỏ tiền tố switch / sw) hoặc None"""
    s = _str(v)
    s = re.sub(r"^(switch|sw)\s*", "", s.lower()) if s else None
    return s if s and SWITCH_OK.match(s) else None


def _subnet(v):
    """Dải IP hợp lệ dạng a.b.c.d/n hoặc None"""
    s = _str(v)
    m = SUBNET_RE.fullmatch(s.replace(" ", "")) if s else None
    if not m:
        return None
    try:
        ipaddress.ip_network(f"{m.group(1)}/{m.group(2)}", strict=False)
    except ValueError:
        return None
    return f"{m.group(1)}/{m.group(2)}"


_LIST_SEP = r"\s*(?:,|&|/|\+|\bva\b|\band\b|\bhoac\b|\bor\b)?\s*"
ALL_HOSTS_RE = re.compile(r"(?<![a-z0-9])(?:tat ca|toan bo|moi|all)\s+(?:cac\s+|nhung\s+|the\s+)?(?:may|host|pc|client)")
VLAN_REF_RE = re.compile(r"(?<![a-z0-9])(?:vlan|id)\s*(?:(?:id|so|la|moi|rieng|:|#|=)\s*)*(\d{1,4})(?!\d)"
                         rf"((?:{_LIST_SEP}(?:vlan\s*)?\d{{1,4}}(?!\d))*)")
NUM_WORDS = {"mot": 1, "hai": 2, "ba": 3, "bon": 4, "tu": 4, "nam": 5, "sau": 6, "bay": 7, "tam": 8, "chin": 9,
             "muoi": 10, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10}
_NUM_FIELDS = {"new_hosts": ("{:g} host mới", (1,)), "rate": ("{:g} Mbps", (1, 0.001)), "min": ("bảo đảm {:g} Mbps", (1, 0.001)),
               "latency": ("trễ {:g} ms", (1,)),
               "jitter": ("jitter {:g} ms", (1,)), "loss": ("mất gói {:g}%", (1,))}


def squash(s):
    """Chỉ còn chữ không dấu và số, để so tên với câu: "Kế toán" -> "ketoan"."""
    return re.sub(r"[^a-z0-9]", "", plain(s))


def _ascii(s):
    """Bỏ dấu tiếng Việt, giữ hoa thường: "KếToán" -> "KeToan"."""
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D")


def host_refs(t):
    """Host mà câu (đã bỏ dấu) nhắc tới: h4, máy 4, host 4, PC4, "máy 4, 5 và 6", "h1 đến h4" -> {"h4", ...}."""
    return set(hosts_of(t))


def vlan_refs(t):
    """Số VLAN câu nhắc tới: "VLAN 10", "vlan id 30", "VLAN số 20", "VLAN 10 và 20", "một VLAN, số 315"."""
    out = set()
    for m in VLAN_REF_RE.finditer(t):
        out.add(int(m.group(1)))
        out.update(int(x) for x in re.findall(r"\d+", m.group(2)))
    if not out and re.search(r"(?<![a-z])vlan(?![a-z])", t):
        out.update(int(x) for x in VLAN_TAG_RE.findall(t)[:1])
    return out


def numbers(t):
    """Mọi con số trong câu, kể cả số thập phân ("1,5 Gbps") và số viết bằng chữ ("ba host mới")."""
    out = {float(x) for x in re.findall(r"\d+", t)}
    out |= {float(x.replace(",", ".")) for x in re.findall(r"\d+[.,]\d+", t)}
    out |= {float(v) for w, v in NUM_WORDS.items() if re.search(rf"(?<![a-z]){w}(?![a-z])", t)}
    return out


def _num_or_none(v):
    """Ép số, sai thì None"""
    if isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _net(s):
    """Chuỗi -> dải IP, sai thì None"""
    try:
        return ipaddress.ip_network(str(s).replace(" ", ""), strict=False)
    except ValueError:
        return None


def _wan_key(v):
    """Tên đường LLM trả ("4G", "internet") -> loại WAN; không nhận ra -> None (bước to_intent báo lỗi định dạng)."""
    p = plain(str(v or ""))
    return next((k for k, words in WAN_WORDS.items() if p == k or p in words), None)


def _app_ok(app, t):
    """Ứng dụng LLM trả có được câu (đã bỏ dấu) nhắc tới không; giá trị ngoài danh mục để to_intent báo lỗi"""
    key = next((k for k, words in APP_WORDS.items() if plain(str(app)) == k or plain(str(app)) in words), None)
    if key == "all" and positions(t, ANY_TRAFFIC_WORDS):
        return True
    return key is None or bool(positions(t, APP_WORDS[key]))


def _service_ok(service, t):
    """Dịch vụ LLM trả cho luật chặn có được câu (đã bỏ dấu) nhắc tới bằng tên hoặc số cổng không; giá trị ngoài danh mục để to_intent báo lỗi"""
    words = SERVICE_WORDS.get(str(service))
    return words is None or any(w in t for w in words) or bool(positions(t, SERVICE_PORTS[service]))


def _reason_ok(reason, text, t):
    """Lý do từ chối LLM trả có khớp chữ nào trong câu không (t = câu đã bỏ dấu); không khớp thì chỉ báo chung là chưa hỗ trợ"""
    words = REASON_WORDS.get(reason)
    return words is None or bool(positions(t, words)) or (reason == "measure" and bool(MEASURE_VERB.search(text)))


def _says_path(t):
    """Câu (đã bỏ dấu) có nói tới đường WAN, SD-WAN hay chia tải không"""
    return any(positions(t, w) for w in (*WAN_WORDS.values(), SDWAN_WORDS, BALANCE_WORDS, ALL_LINKS_WORDS, PATH_WORDS))


def _site_ok(site, t, flat, context):
    """Chi nhánh có trong câu: "CN2" / "chi nhánh 2", tên site, hoặc nhãn của site trong ngữ cảnh ("Hà Nội" -> HN)."""
    q = squash(site)
    m = re.fullmatch(r"(?:cn|chinhanh|branch)(\d{1,3})", q)
    if m and int(m.group(1)) in {int(x) for x in SITE_RE.findall(t)}:
        return True
    if q in flat:
        return True
    for entry in (context or {}).get("site SD-WAN", []):
        name, _, label = str(entry).partition(" (")
        label = squash(label.split(",")[0].rstrip(")"))
        if squash(name) == q and label and label in flat:
            return True
    return False


def _fill_missing(out, kind, text, t):
    """Điền phần LLM bỏ trống hoặc gắn nhầm mà câu nói rõ (tên LAN, số máy mới, switch, ứng dụng, mức băng thông, ngưỡng SLA) -> loại intent"""
    if kind == "block" and not host_refs(t) and len(seg_refs(text)) >= 2:
        out["type"], out["src"], out["dst"], kind = "acl", None, None, "acl"
    if kind in ("lan", "lan_add", "lan_delete") and not out.get("name"):
        out["name"] = lan_name_of(text)
    if kind in ("lan", "lan_add") and not _num_or_none(out.get("new_hosts")):
        out["new_hosts"] = new_hosts_of(t, out["hosts"]) or out.get("new_hosts")
    if kind in ("lan", "lan_add") and not out.get("switch"):
        out["switch"] = switch_of(t)
    if kind == "qos" and any(qos_rates(t)):
        out["rate"], out["min"] = qos_rates(t)
    if kind == "sdwan":
        said = sla_of(t)
        if said:
            out.update({k: said.get(k) for k in SLA_RE})
        apps = [k for k, words in APP_WORDS.items() if positions(t, words)]
        if len(apps) == 1:
            out["app"] = apps[0]
        _said_paths(out, text, t)
    return kind


def _said_paths(out, text, t):
    """Sửa đường WAN khi LLM giữ đường mà câu nói sẽ rời đi, và điền đường dự phòng câu nói rõ mà LLM bỏ trống"""
    moved = bool(left_paths(t))
    if not moved and (out.get("fallback") or not positions(t, FALLBACK_WORDS)):
        return
    try:
        type_, said = parse(text)
    except IntentError:
        return
    if type_ != "sdwan":
        return
    if moved:
        out.update({k: said[k] for k in ("preferred", "fallback", "balance")})
    elif said["fallback"] and said["preferred"] == _wan_key(out.get("preferred")):
        out["fallback"] = said["fallback"]


def ground(obj, text, context=None, linked=None):
    """Đối chiếu câu trả lời của LLM với câu gốc: bỏ giá trị không có trong câu"""
    t, flat = plain(text), squash(text)
    out, dropped = dict(obj), []
    for k in LIST_FIELDS:
        out[k] = _as_list(out.get(k))
    for k in ("preferred", "fallback"):
        if isinstance(out.get(k), (list, tuple)):
            first, *rest = list(out[k]) or [None]
            out[k] = first
            rest = [x for x in rest if isinstance(x, str)]
            if k == "preferred" and rest:
                out["balance"] = list(dict.fromkeys([*rest, *(x for x in out["balance"] if isinstance(x, str))]))
    sl05 = linked is not None and _ai_on("SL05")
    min_link = _ai_get("SL05", "min_score", 0.75) if sl05 else 1.0
    labels = entities.labels_from_context(context) if sl05 else {}
    known = entities.lans_from_context(context) if sl05 else []

    def drop(key, empty, shown):
        """Bỏ một trường không khớp câu gốc, ghi lại để báo"""
        out[key] = empty
        dropped.append(shown)

    def keep_list(key, ok, shown):
        """Giữ các phần tử hợp lệ của danh sách, ghi lại phần bị bỏ"""
        if isinstance(out.get(key), list):
            kept = [x for x in out[key] if ok(x)]
            dropped.extend(shown(x) for x in out[key] if not ok(x))
            out[key] = kept

    def link_lan(n):
        """Gắn tên LAN LLM trả về với LAN có thật nhắc trong câu"""
        if not sl05 or not isinstance(n, str) or not n.strip():
            return None
        r = entities.resolve_name(n, text, known, min_link)
        if not r:
            return None
        exact = next(k for k in known if squash(k) == squash(n))
        linked.append({"kind": "lan", "mention": r[0], "entity": exact, "label": f"LAN {exact}", "score": r[1]})
        return exact

    def link_host(h):
        """Máy LLM trả về có được nhắc trong câu (qua tên hoặc nhãn) không"""
        if not sl05:
            return False
        r = entities.resolve_host(str(h).strip().lower(), text, labels, min_link)
        if r:
            linked.append({"kind": "host", "mention": r[0], "entity": str(h).strip().lower(),
                           "label": str(h).strip().lower(), "score": r[1]})
        return bool(r)

    def name_ok(n):
        """Tên có xuất hiện trong câu (đã bỏ dấu cách) không"""
        return isinstance(n, str) and bool(squash(n)) and squash(n) in flat

    def own_name(n):
        """Tên đúng như người dùng viết trong câu"""
        m = re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.IGNORECASE)
        return m.group() if m else _ascii(n)

    hosts, every = host_refs(t), bool(ALL_HOSTS_RE.search(t))
    keep_list("hosts", lambda h: every or str(h).strip().lower() in hosts or link_host(h), str)
    kind = str(out.get("type") or "").lower()
    if kind == "lan_add" and SUBNET_RE.search(t):
        out["type"] = kind = "lan"
    nets = {f"{a}/{b}" for a, b in SUBNET_RE.findall(t)}
    if kind == "lan" and not out.get("subnet") and len(nets) == 1:
        out["subnet"] = next(iter(nets))
    kind = _fill_missing(out, kind, text, t)
    if kind == "unsupported" and not _reason_ok(out.get("reason"), text, t):
        out["reason"] = "other"
    if kind == "sdwan":
        if out.get("app") and not _app_ok(out["app"], t):
            drop("app", None, f"ứng dụng {out['app']}")
        every_link = positions(t, BALANCE_WORDS) and positions(t, ALL_LINKS_WORDS)
        for k in ("preferred", "fallback"):
            w = _wan_key(out.get(k))
            if w and not every_link and not positions(t, WAN_WORDS[w]):
                drop(k, None, f"đường {out[k]}")
    if kind in HOST_TYPES and not out["hosts"] and hosts:
        out["hosts"] = sorted(hosts, key=lambda h: int(h[1:]))
    if str(out.get("type") or "").lower() == "acl":
        for k in ("src", "dst"):
            m = re.fullmatch(r"\s*vlan\s*[-#:]?\s*(\d{1,4})\s*", plain(str(out.get(k) or "")))
            if m:
                out[k], out[k + "_vlan"] = None, int(m.group(1))
        for k in ("src", "dst"):
            if out.get(k) and not name_ok(out[k]):
                exact = link_lan(out[k])
                if exact:
                    out[k] = exact
                else:
                    drop(k, None, f"LAN {out[k]}")
            elif out.get(k):
                out[k] = own_name(out[k])
    else:
        for k in ("src", "dst"):
            if out.get(k) and str(out[k]).strip().lower() not in hosts and not link_host(out[k]):
                drop(k, None, str(out[k]))

    vlans = vlan_refs(t)
    vid = _num_or_none(out.get("vlan_id"))
    if vid is not None and vid not in vlans:
        drop("vlan_id", None, f"VLAN {out['vlan_id']}")
    keep_list("vlans", lambda v: _num_or_none(v) in vlans, lambda v: f"VLAN {v}")
    for k in ("src_vlan", "dst_vlan"):
        v = _num_or_none(out.get(k))
        if v is not None and v not in vlans:
            drop(k, None, f"VLAN {out[k]}")
    if kind == "acl":
        have = [("lan", out[k]) if out.get(k) else ("vlan", _num_or_none(out.get(k + "_vlan"))) for k in ("src", "dst")]
        refs = [r for r in seg_refs(text) if r not in have]
        for i, k in enumerate(("src", "dst")):
            if have[i][1] is None and refs:
                kk, vv = refs.pop(0)
                out[k], out[k + "_vlan"] = (vv, None) if kk == "lan" else (None, vv)
        if out.get("service") and not _service_ok(out["service"], t):
            drop("service", None, f"dịch vụ {out['service']}")
        if not out.get("service"):
            out["service"] = service_of(t)
    if kind == "route" and not out["vlans"] and not out.get("lans") and len(vlans) >= 2:
        out["vlans"] = sorted(vlans)

    if out.get("subnet"):
        net = _net(out["subnet"])
        if net is not None and net not in {_net(f"{a}/{b}") for a, b in SUBNET_RE.findall(t)}:
            drop("subnet", None, str(out["subnet"]))

    if out.get("name"):
        if not name_ok(out["name"]):
            exact = link_lan(out["name"]) if kind in ("lan_add", "lan_delete") else None
            if exact:
                out["name"] = exact
            else:
                drop("name", None, f"tên {out['name']}")
        else:
            out["name"] = own_name(out["name"])
    if isinstance(out.get("lans"), list):
        lans = []
        for n in out["lans"]:
            if name_ok(n):
                lans.append(own_name(n))
            else:
                exact = link_lan(n)
                if exact:
                    lans.append(exact)
                else:
                    dropped.append(f"LAN {n}")
        out["lans"] = lans

    sw = _switch(out.get("switch")) if isinstance(out.get("switch"), str) else None
    if sw and squash(sw) not in flat:
        drop("switch", None, f"switch {sw}")
    if out.get("new_switch") is True and not NEW_SWITCH_RE.search(t):
        drop("new_switch", False, "switch mới")
    if isinstance(out.get("site"), str) and out["site"].strip() and not _site_ok(out["site"], t, flat, context):
        drop("site", None, f"chi nhánh {out['site']}")
    peer = out.get("peer")
    if isinstance(peer, str) and peer.strip():
        scope = peer.strip().lower()
        if scope == "branches" and not positions(t, BRANCHES_WORDS):
            drop("peer", None, "giữa các chi nhánh")
        elif scope == "all" and not positions(t, ALL_SITES_WORDS):
            drop("peer", None, "giữa mọi site")
        elif scope not in ("branches", "all") and not _site_ok(peer, t, flat, context) and not positions(t, HUB_WORDS):
            drop("peer", None, f"site {peer}")
    if out.get("balance"):
        if not positions(t, BALANCE_WORDS):
            dropped.extend(f"chia tải {x}" for x in out["balance"])
            out["balance"] = []
        elif not positions(t, ALL_LINKS_WORDS):
            said = {w for w, words in WAN_WORDS.items() if positions(t, words)}
            keep_list("balance", lambda w: _wan_key(w) in said, lambda w: f"đường {w}")

    nums = numbers(t) | {v for v in qos_rates(t) if v is not None} | set(sla_of(t).values())
    for k, (shown, scales) in _NUM_FIELDS.items():
        n = _num_or_none(out.get(k))
        if n and not any(round(n * s, 6) in nums for s in scales):
            drop(k, 0 if k == "new_hosts" else None, shown.format(n))
    return out, dropped


def _need(type_, params, missing):
    """(type, params) khi câu đủ thông tin; thiếu -> NeedInfo hỏi đúng phần thiếu"""
    if not missing:
        return type_, params
    name = f" {params['name']}" if params.get("name") else ""
    what = list(dict.fromkeys(ASK[type_][k].format(name=name) for k in missing))
    example = ASK_EXAMPLE[type_].format(name=params.get("name") or "KeToan")
    raise NeedInfo(f"Câu chưa nói {' và '.join(what)} — hệ thống không tự chọn thay bạn. Ví dụ: {example}.",
                   type_, params, missing)


def _site_name(v):
    """Tên site LLM trả -> dạng chuẩn ("chi nhánh 2" / "cn-2" -> CN2, tên khác viết HOA); None nếu không có"""
    site = _str(v)
    if not site:
        return None
    site = site.upper().replace(" ", "")
    m = re.fullmatch(r"(?:CN|CHINHANH|BRANCH)-?(\d{1,3})", site)
    site = f"CN{int(m.group(1))}" if m else site
    if not SITE_OK.match(site):
        raise LLMOutputError(f"tên site không hợp lệ: {v}")
    return site


def to_intent(obj):
    """Đối tượng JSON của LLM (đã qua ground()) -> (type, params) đúng định dạng parser quy tắc."""
    t = _str(obj.get("type"))
    t = t.lower() if t else "unknown"
    if t not in TYPES:
        raise LLMOutputError(f"loại intent không hợp lệ: {obj.get('type')}")
    if t == "unknown":
        raise IntentError(ERR_UNKNOWN)
    if t == "unsupported":
        raise IntentError(REASONS.get(_str(obj.get("reason")) or "", f"Câu này chưa thuộc loại intent nào đang hỗ trợ. {SUPPORTED}"))
    hosts = _hosts(obj.get("hosts"))
    if t == "vlan":
        p = {"vlan_id": _int(obj.get("vlan_id")), "name": _str(obj.get("name")) or "", "hosts": hosts}
        return _need(t, p, [k for k in ("vlan_id", "hosts") if p[k] in (None, [])])
    if t == "block":
        src, dst = _hosts([obj["src"]] if obj.get("src") else []), _hosts([obj["dst"]] if obj.get("dst") else [])
        if src and src == dst:
            raise IntentError(ERR_BLOCK)
        p = {"src": src[0] if src else None, "dst": dst[0] if dst else None}
        return _need(t, p, [k for k in ("src", "dst") if not p[k]])
    if t in ("lan", "lan_add", "lan_delete"):
        name = _lan_name(obj.get("name"))
        if t == "lan_delete":
            return _need(t, {"name": name}, [] if name else ["name"])
        new_hosts, switch = _int(obj.get("new_hosts")) or 0, _switch(obj.get("switch"))
        if new_hosts < 0:
            raise LLMOutputError("số host mới âm")
        no_hosts = not hosts and not new_hosts
        if t == "lan_add":
            p = {"name": name, "hosts": hosts, "new_hosts": new_hosts, "switch": switch}
            return _need(t, p, [k for k, bad in (("name", not name), ("hosts", no_hosts)) if bad])
        p = {"name": name, "subnet": _subnet(obj.get("subnet")), "vlan_id": _int(obj.get("vlan_id")), "hosts": hosts,
             "new_hosts": new_hosts, "new_switch": bool(obj.get("new_switch")), "switch": switch}
        return _need(t, p, [k for k, bad in (("name", not name), ("subnet", not p["subnet"]), ("hosts", no_hosts)) if bad])
    if t == "sdwan":
        app, preferred = _choice(obj.get("app"), APP_WORDS), _choice(obj.get("preferred"), WAN_WORDS)
        fallback = _choice(obj.get("fallback"), WAN_WORDS)
        site = _site_name(obj.get("site"))
        peer = _str(obj.get("peer"))
        if peer and peer.strip().lower() in ("branches", "all"):
            peer = peer.strip().lower()
        elif peer and peer.strip().upper() in ("HUB", "HQ", "TRỤ SỞ", "TRU SO", "TRUSO"):
            peer = None
        elif peer:
            peer = _site_name(peer)
        balance = [w for w in (_choice(x, WAN_WORDS) for x in _as_list(obj.get("balance"))) if w and w != preferred]
        balance = list(dict.fromkeys(balance))
        p = {"app": app, "site": site, "peer": peer, "preferred": preferred, "balance": balance,
             "fallback": fallback if fallback != preferred and fallback not in balance else None,
             "sla": {k: _num(obj.get(k)) for k in ("latency", "jitter", "loss")}}
        return _need(t, p, [k for k in ("app", "preferred") if not p[k]])
    if t == "qos":
        p = {"hosts": hosts, "rate": _num(obj.get("rate")) or None, "min": _num(obj.get("min")) or None,
             "priority": _choice(obj.get("priority"), {"high": ["cao", "high"], "low": ["thap", "low"]})}
        missing = [] if hosts else ["hosts"]
        if not (p["rate"] or p["min"] or p["priority"]):
            missing.append("rate")
        return _need(t, p, missing)
    if t == "acl":
        p = {"src": _lan_name(obj.get("src")), "src_vlan": _int(obj.get("src_vlan")), "dst": _lan_name(obj.get("dst")),
             "dst_vlan": _int(obj.get("dst_vlan")), "service": _choice(obj.get("service"), SERVICE_WORDS)}
        for k in ("src", "dst"):
            if p[k]:
                p[k + "_vlan"] = None
        return _need(t, p, [k for k in ("src", "dst") if not p[k] and p[k + "_vlan"] is None])
    lans = [n for n in (_lan_name(x) for x in _as_list(obj.get("lans"))) if n]
    lans = list({n.casefold(): n for n in lans}.values())
    vlans = list(dict.fromkeys(v for v in (_int(x) for x in _as_list(obj.get("vlans"))) if v is not None))
    return _need(t, {"lans": lans, "vlans": vlans}, [] if len(lans) + len(vlans) >= 2 else ["lans"])


def _defaults():
    """Cài đặt LLM mặc định"""
    return {"provider": "local", "timeout": DEFAULT_TIMEOUT,
            "providers": {k: {"base_url": p["base_url"], "model": p["model"], "api_key": ""} for k, p in PROVIDERS.items()}}


def settings():
    """Cài đặt đầy đủ (kể cả khóa API) — chỉ dùng trong backend."""
    s = _defaults()
    try:
        saved = json.loads(runtime.setting(SETTINGS_KEY, "{}") or "{}")
    except Exception:
        saved = {}
    for k in ("provider", "timeout"):
        if k in saved:
            s[k] = saved[k]
    for k, v in (saved.get("providers") or {}).items():
        if k in s["providers"] and isinstance(v, dict):
            s["providers"][k].update({kk: vv for kk, vv in v.items() if kk in ("base_url", "model", "api_key")})
    return s


def api_key(name, cfg):
    """Khóa API: lưu trong CSDL, không có thì lấy biến môi trường của nhà cung cấp -> (khóa, nguồn)."""
    if cfg.get("api_key"):
        return cfg["api_key"], "csdl"
    env = PROVIDERS[name]["env"]
    if env and os.environ.get(env):
        return os.environ[env], "env"
    if name == "gemini" and os.environ.get("GOOGLE_API_KEY"):
        return os.environ["GOOGLE_API_KEY"], "env"
    return "", None


def _mask(key):
    """Che khóa API để hiển thị"""
    return f"{key[:3]}…{key[-4:]}" if len(key) > 10 else "••••"


def public():
    """Cài đặt để hiện trên website: khóa API chỉ còn vài ký tự đầu / cuối."""
    s = settings()
    providers = {}
    for k, p in PROVIDERS.items():
        cfg = s["providers"][k]
        key, src = api_key(k, cfg)
        providers[k] = {"label": p["label"], "group": p["group"], "base_url": cfg["base_url"], "model": cfg["model"],
                        "needs_key": p["key"],
                        "key_set": bool(key), "key_source": src, "key_hint": _mask(key) if key else None,
                        "default_base_url": p["base_url"], "env": p["env"]}
    return {"provider": s["provider"], "timeout": s["timeout"], "providers": providers}


def _url(v):
    """Kiểm tra địa chỉ máy chủ LLM bắt đầu bằng http(s)://"""
    v = (v or "").strip().rstrip("/")
    if v and not re.match(r"^https?://[^\s/]+", v):
        raise ValueError("Địa chỉ máy chủ phải bắt đầu bằng http:// hoặc https://")
    return v


def save(body):
    """Lưu cài đặt từ website."""
    s = settings()
    if body.get("provider") is not None:
        if body["provider"] not in PROVIDERS:
            raise ValueError("Nhà cung cấp LLM không hợp lệ")
        s["provider"] = body["provider"]
    if body.get("timeout") is not None:
        t = body["timeout"]
        if type(t) is not int or not 5 <= t <= 300:
            raise ValueError("Thời gian chờ phải từ 5 đến 300 giây")
        s["timeout"] = t
    for k, v in (body.get("providers") or {}).items():
        if k not in PROVIDERS or not isinstance(v, dict):
            raise ValueError("Nhà cung cấp LLM không hợp lệ")
        cfg = s["providers"][k]
        if "base_url" in v:
            cfg["base_url"] = _url(v["base_url"])
        if "model" in v:
            m = (v["model"] or "").strip()
            if len(m) > 120 or re.search(r"\s", m):
                raise ValueError("Tên model không hợp lệ")
            cfg["model"] = m
        if v.get("clear_key"):
            cfg["api_key"] = ""
        elif v.get("api_key"):
            key = str(v["api_key"]).strip()
            if len(key) > 400 or re.search(r"\s", key):
                raise ValueError("Khóa API không hợp lệ")
            cfg["api_key"] = key
    runtime.set_setting(SETTINGS_KEY, json.dumps(s))
    return s


def provider_config(name=None, override=None):
    """Cấu hình đầy đủ của một nhà cung cấp (đã lưu, ghi đè bằng giá trị website gửi khi thử / tải danh sách model)."""
    s = settings()
    name = name or s["provider"]
    if name not in PROVIDERS:
        raise LLMError("nhà cung cấp LLM không hợp lệ")
    cfg = dict(s["providers"][name])
    for k in ("base_url", "model", "api_key"):
        if override and override.get(k):
            cfg[k] = override[k].strip() if k != "base_url" else _url(override[k])
    cfg["api_key"] = api_key(name, cfg)[0]
    cfg.update(name=name, kind=PROVIDERS[name]["kind"], label=PROVIDERS[name]["label"], timeout=s["timeout"])
    if not cfg["base_url"]:
        raise LLMError("chưa nhập địa chỉ máy chủ LLM")
    if PROVIDERS[name]["key"] and not cfg["api_key"]:
        raise LLMError(f"chưa có khóa API {PROVIDERS[name]['label']}")
    return cfg


def _error_text(raw):
    """Thông báo lỗi ngắn từ nội dung trả về của máy chủ LLM"""
    try:
        data = json.loads(raw)
    except ValueError:
        return (raw or b"").decode("utf-8", "replace").strip()[:200]
    err = data.get("error", data) if isinstance(data, dict) else data
    if isinstance(err, dict):
        return str(err.get("message") or err)[:200]
    return str(err)[:200]


def _knock(url):
    """Mở thử cổng của máy chủ LLM trong vài giây: máy tắt hoặc bị tường lửa chặn thì báo lỗi ngay, không chờ hết thời gian trả lời"""
    part = urllib.parse.urlsplit(url)
    if not urllib.request.getproxies():
        socket.create_connection((part.hostname, part.port or (443 if part.scheme == "https" else 80)), CONNECT_S).close()


def _http(method, url, headers, body, timeout):
    """Gọi HTTP JSON tới máy chủ LLM, đổi lỗi thành LLMError"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    reached = False
    try:
        _knock(url)
        reached = True
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        msg = _error_text(e.read())
        hint = {401: "sai khóa API", 403: "khóa API không có quyền", 404: "không có model / đường dẫn này",
                429: "vượt giới hạn gọi API"}.get(e.code)
        raise LLMError(f"HTTP {e.code}" + (f" ({hint})" if hint else "") + (f": {msg}" if msg else ""), e.code) from None
    except (urllib.error.URLError, OSError) as e:
        why = getattr(e, "reason", e)
        if reached and isinstance(why, (TimeoutError, socket.timeout)):
            raise LLMTimeout(f"hết giờ chờ: LLM không trả lời xong trong {timeout:g} giây") from None
        part = urllib.parse.urlsplit(url)
        hint = (" — backend chạy trong máy ảo nên địa chỉ này là chính máy ảo; LLM chạy trên Windows thì nhập IP của "
                "Windows trong mạng máy ảo, vd. http://192.168.x.1:11434/v1") if part.hostname in ("127.0.0.1", "localhost", "::1") else ""
        raise LLMError(f"không kết nối được {part.netloc}: {why}{hint}") from None
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        raise LLMError("máy chủ LLM trả về dữ liệu không phải JSON") from None


def _too_long(limit):
    """Lỗi khi câu trả lời của LLM dài quá giới hạn"""
    return LLMOutputError(f"câu trả lời dài quá giới hạn {limit} token nên bị cắt")


def _call_openai(cfg, system, user):
    """Gọi LLM kiểu OpenAI (chat/completions, trả JSON)"""
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {}
    body = {"model": cfg["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"}}
    limit = cfg.get("max_tokens", MAX_TOKENS) if cfg["name"] == "local" else MAX_TOKENS_API
    body["max_completion_tokens" if cfg["name"] == "openai" else "max_tokens"] = limit
    if cfg["name"] == "local":
        body["temperature"] = cfg.get("temperature", 0)
    url = cfg["base_url"] + "/chat/completions"
    try:
        data = _http("POST", url, headers, body, cfg["timeout"])
    except LLMError as e:
        if e.status != 400 or "response_format" not in str(e):
            raise
        body.pop("response_format")
        data = _http("POST", url, headers, body, cfg["timeout"])
    try:
        if data["choices"][0].get("finish_reason") == "length":
            raise _too_long(limit)
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise LLMError("máy chủ LLM trả về không đúng dạng chat/completions") from None


def warm_up(context=None):
    """Cho LLM chạy tại chỗ đọc sẵn lời nhắc hệ thống và ngữ cảnh mạng để câu đầu tiên không phải chờ; đã đọc đúng bản này rồi thì thôi"""
    cfg = provider_config()
    if cfg["name"] != "local" or not cfg["model"]:
        return False
    user = user_prompt("", context)
    mark = (cfg["base_url"], cfg["model"], user)
    if _warm["mark"] == mark:
        return False
    body = {"model": cfg["model"], "max_tokens": 1, "temperature": 0,
            "messages": [{"role": "system", "content": system_prompt()}, {"role": "user", "content": user}]}
    _http("POST", cfg["base_url"] + "/chat/completions", {}, body, max(cfg["timeout"], 120))
    _warm["mark"] = mark
    return True


def _call_gemini(cfg, system, user):
    """Gọi Gemini (generateContent, trả JSON)"""
    model = cfg["model"].removeprefix("models/")
    url = f"{cfg['base_url']}/models/{urllib.parse.quote(model)}:generateContent"
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": MAX_TOKENS_API}}
    data = _http("POST", url, {"x-goog-api-key": cfg["api_key"]}, body, cfg["timeout"])
    cand = (data.get("candidates") or [{}])[0]
    if cand.get("finishReason") == "MAX_TOKENS":
        raise _too_long(MAX_TOKENS_API)
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
    if not text:
        raise LLMError(f"Gemini không trả lời (finishReason {cand.get('finishReason')}, {data.get('promptFeedback')})")
    return text


CALL = {"openai": _call_openai, "gemini": _call_gemini}


_BAD = (TypeError, AttributeError, KeyError, ValueError)


def _decode(obj, text, context, linked):
    """Một đối tượng JSON của LLM -> (type, params, [giá trị đã bỏ]) qua ground() + to_intent()."""
    try:
        obj, dropped = ground(obj, text, context, linked)
    except IntentError:
        raise
    except _BAD as e:
        raise LLMOutputError(f"LLM trả lời sai định dạng ({type(e).__name__}: {e})") from None
    gone = f"LLM đoán thêm {', '.join(dropped)} nhưng câu không nói nên đã bỏ" if dropped else ""
    try:
        type_, params = to_intent(obj)
    except NeedInfo as e:
        raise NeedInfo(f"{e} ({gone}.)" if gone else str(e), e.type, e.params, e.missing) from None
    except IntentError:
        raise
    except _BAD as e:
        raise LLMOutputError(f"LLM trả lời sai định dạng ({type(e).__name__}: {e})") from None
    return type_, params, dropped


HIGH_IMPACT = ("block", "acl", "lan_delete")


def high_impact(type_, params):
    """Loại thay đổi tác động lớn — chỉ những loại này mới bỏ phiếu nhiều lần (SL03)"""
    return type_ in HIGH_IMPACT or (type_ == "sdwan" and not (params or {}).get("site"))


def _sig(type_, params):
    """Chữ ký (loại, tham số) để so sánh kết quả"""
    return json.dumps([type_, params], sort_keys=True, ensure_ascii=False)


def _fewshot(text, k):
    """SL06: vài câu người quản trị đã xác nhận gần giống câu này nhất (đã duyệt, không thuộc tập kiểm tra)."""
    if k <= 0 or not _ai_on("SL06"):
        return []
    try:
        from ...ssot import nlu_feedback
        return nlu_feedback.examples(text, k)
    except Exception:
        return []


def understand(text, context=None, override=None, name=None, votes=1, examples=None):
    """Câu intent -> (type, params, info) bằng LLM đang chọn"""
    cfg = provider_config(name, override)
    if not cfg["model"]:
        raise LLMError(f"chưa chọn model của {cfg['label']}")
    norm, changes = text, []
    if _ai_on("SL08"):
        from . import normalize_text
        norm, changes = normalize_text.restore(text)
    if examples is None:
        examples = _fewshot(norm, int(_ai_get("SL06", "fewshot", 3)))
    prompt = user_prompt(norm, context, examples, original=text if changes else None)
    t0 = time.perf_counter()
    raw = CALL[cfg["kind"]](cfg, system_prompt(), prompt)
    ms = round((time.perf_counter() - t0) * 1000)
    linked = []
    type_, params, dropped = _decode(_json_of(raw), norm, context, linked)
    gone = f"LLM đoán thêm {', '.join(dropped)} nhưng câu không nói nên đã bỏ" if dropped else ""
    note = f"trả lời sau {ms / 1000:.1f} giây".replace(".", ",") + (f"; {gone}" if gone else "")
    info = {"parser": "llm", "label": f"LLM · {cfg['label']} ({cfg['model']})", "confidence": None, "note": note,
            "ms": ms, "provider": cfg["name"], "model": cfg["model"], "dropped": dropped}
    if changes:
        info["normalized"] = {"text": norm, "changes": changes}
        info["note"] += "; câu đã được khôi phục dấu / sửa lỗi gõ trước khi gửi"
    if linked:
        info["linked"] = linked
    if examples:
        info["examples"] = len(examples)
    if votes > 1 and high_impact(type_, params):
        tally = {_sig(type_, params): [type_, params, 1]}
        extra = {**cfg, "temperature": 0.7}
        for _ in range(votes - 1):
            try:
                t2, p2, _ = _decode(_json_of(CALL[cfg["kind"]](extra, system_prompt(), prompt)), norm, context, [])
            except (IntentError, LLMError):
                continue
            tally.setdefault(_sig(t2, p2), [t2, p2, 0])[2] += 1
        ranked = sorted(tally.values(), key=lambda x: -x[2])
        best = ranked[0]
        if best[2] > tally[_sig(type_, params)][2]:
            type_, params = best[0], best[1]
        info["confidence"] = round(tally[_sig(type_, params)][2] / votes, 3)
        info["votes"] = {"k": votes, "agree": tally[_sig(type_, params)][2]}
        info["alternatives"] = [{"type": t, "params": p, "votes": n, "source": "llm"} for t, p, n in ranked
                                if _sig(t, p) != _sig(type_, params)]
        info["ms"] = round((time.perf_counter() - t0) * 1000)
    return type_, params, info


_DECOMPOSE = """
NHIỆM VỤ KHÁC: câu dưới đây có thể là YÊU CẦU NGHIỆP VỤ gồm nhiều việc (vd. "Phòng kế toán tách riêng, chỉ được truy
cập máy chủ ERP, ưu tiên băng thông"). Tách thành DANH SÁCH intent kỹ thuật theo đúng định dạng ở trên, thứ tự phụ thuộc:
tạo LAN / VLAN trước, rồi định tuyến, rồi ACL / chặn, rồi QoS, rồi SD-WAN. Mỗi phần tử là một đối tượng như một câu
intent đơn. Vẫn CHỈ điền giá trị có trong câu (máy, số VLAN, dải IP không nói thì để trống — hệ thống sẽ hỏi lại).
Trả về DUY NHẤT {"intents": [ ... ]}."""


def decompose(text, context=None):
    """Tách một câu yêu cầu nghiệp vụ thành danh sách intent (CD01)"""
    from . import only
    cfg = provider_config()
    if not cfg["model"]:
        raise LLMError(f"chưa chọn model của {cfg['label']}")
    norm = text
    if _ai_on("SL08"):
        from . import normalize_text
        norm, _ = normalize_text.restore(text)
    _warm["mark"] = None
    raw = CALL[cfg["kind"]]({**cfg, "max_tokens": MAX_TOKENS_MANY}, system_prompt() + _DECOMPOSE, user_prompt(norm, context))
    obj = _json_of(raw)
    items = obj.get("intents") if isinstance(obj.get("intents"), list) else ([obj] if obj.get("type") else [])
    out, path, extra, wrong = [], _says_path(plain(norm)), False, False
    for it in items[:8]:
        if not isinstance(it, dict):
            continue
        if it.get("type") == "sdwan" and not path:
            extra = True
            continue
        try:
            t, p, _ = _decode(it, norm, context, [])
            if only.flipped(norm, t, p):
                wrong = True
                continue
            out.append({"type": t, "params": p})
        except NeedInfo as e:
            if only.flipped(norm, e.type, e.params):
                wrong = True
                continue
            out.append({"type": e.type, "params": e.params, "missing": e.missing, "message": str(e)})
        except IntentError as e:
            out.append({"error": str(e)})
        except LLMError as e:
            if only.flipped(norm, it.get("type"), {}):
                wrong = True
                continue
            out.append({"error": f"LLM trả lời sai định dạng: {e}"})
    if wrong:
        out.append({"error": only.ERR_ONLY})
    if extra and not out:
        out.append({"error": "LLM chỉ đoán ra chính sách đường WAN mà câu không nói tới nên đã bỏ. Hãy viết rõ hơn hoặc nhập từng việc một."})
    return out


def list_models(name, override=None):
    """Danh sách model của nhà cung cấp (đọc từ API của họ) -> [tên model]."""
    cfg = provider_config(name, override)
    if cfg["kind"] == "gemini":
        data = _http("GET", f"{cfg['base_url']}/models?pageSize=1000", {"x-goog-api-key": cfg["api_key"]}, None, cfg["timeout"])
        return [m["name"].removeprefix("models/") for m in data.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {}
    data = _http("GET", cfg["base_url"] + "/models", headers, None, cfg["timeout"])
    return sorted(m["id"] for m in data.get("data", []) if isinstance(m, dict) and m.get("id"))
