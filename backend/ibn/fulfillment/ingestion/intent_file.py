import json

from ...errors import IBNError
from .llm import _as_list, _lan_name, _switch

MAX_BYTES = 200_000
MAX_ITEMS = 50
MAX_TEXT = 10
MODES = {"them": "them", "thêm": "them", "add": "them", "thay_the": "thay_the", "thay thế": "thay_the", "replace": "thay_the"}
MODE_LABELS = {"them": "thêm vào các intent đang có", "thay_the": "thay toàn bộ intent đang có của mạng"}
FIELDS = {"text", "type", "params", "enabled"}
PARAMS = {"vlan": ("vlan_id", "name", "hosts"),
          "block": ("src", "dst"),
          "lan": ("name", "subnet", "vlan_id", "hosts", "new_hosts", "new_switch", "switch", "ips"),
          "sdwan": ("app", "site", "peer", "preferred", "balance", "fallback", "sla"),
          "qos": ("hosts", "rate", "min", "priority"),
          "route": ("lans", "vlans"),
          "acl": ("src", "src_vlan", "dst", "dst_vlan", "service"),
          "allow": ("src", "dst", "site", "service", "only", "deny")}
SLA = ("latency", "jitter", "loss")
LAN_NAMES = {"lan": ("name",), "route": ("lans",), "acl": ("src", "dst")}

SAMPLE = """# File khai báo intent (Intent Engine) — mỗi mục là MỘT intent.
# Mỗi mục viết theo một trong hai cách:
#   - text: câu tiếng Việt như gõ ở ô intent (hệ thống tự hiểu câu; tối đa 10 câu mỗi file)
#   - type + params: khai báo đúng khuôn intent (không cần AI hiểu câu); text kèm theo là tùy chọn
# mode: them      = thêm vào các intent đang có của mạng
#       thay_the  = thay toàn bộ intent đang có bằng danh sách dưới đây
# Cả file được kiểm tra trước (đúng khuôn, máy / VLAN có thật, trùng hay mâu thuẫn) rồi thành MỘT yêu cầu thay đổi:
# bước phê duyệt đang bật thì chờ duyệt, duyệt xong mới lưu thành phiên bản, áp dụng và kiểm chứng.

network: enterprise6
mode: them

intents:
  - text: "Tạo VLAN 170 tên KhoHang cho h3, h4"

  - type: vlan
    params: {vlan_id: 180, name: BanHang, hosts: [h27, h28]}

  - type: lan
    params: {name: DuAn, subnet: 10.1.20.0/24, hosts: [h1, h2]}

  - type: sdwan
    text: "Thoại CN3 về trụ sở đi MPLS, dự phòng Internet"
    params:
      app: voip
      site: CN3
      preferred: mpls
      fallback: internet
      sla: {latency: 60, jitter: 10, loss: 2}

  - text: "Chặn h1 truy cập h2"
    enabled: false
"""


def has_yaml():
    """Máy chủ có thư viện đọc / ghi YAML (PyYAML) không"""
    try:
        import yaml  # noqa: F401
    except ImportError:
        return False
    return True


def _json(content):
    """Nội dung JSON -> đối tượng; sai cú pháp -> lỗi 400 kèm dòng, cột"""
    try:
        return json.loads(content)
    except json.JSONDecodeError as e:
        raise IBNError(400, f"File JSON sai cú pháp ở dòng {e.lineno}, cột {e.colno}: {e.msg}.") from None


def _yaml(content):
    """Nội dung YAML -> đối tượng (safe_load); sai cú pháp -> lỗi 400 kèm dòng, cột"""
    try:
        import yaml
    except ImportError:
        raise IBNError(400, "Máy chủ chưa có thư viện đọc YAML (cài gói python3-yaml trên máy chạy backend rồi khởi động lại "
                            "netlab-backend); tạm thời hãy dùng file .json cùng nội dung.") from None
    try:
        return yaml.safe_load(content)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" ở dòng {mark.line + 1}, cột {mark.column + 1}" if mark else ""
        raise IBNError(400, f"File YAML sai cú pháp{where}: {getattr(e, 'problem', None) or e}.") from None


def parse(content, filename=""):
    """Nội dung file khai báo (YAML hoặc JSON, theo đuôi file) -> dict; trống, quá lớn, sai cú pháp -> lỗi 400"""
    if not isinstance(content, str) or not content.strip():
        raise IBNError(400, "File trống.")
    content = content.lstrip("\ufeff")
    if len(content.encode("utf-8")) > MAX_BYTES:
        raise IBNError(400, f"File quá lớn (tối đa {MAX_BYTES // 1000} KB).")
    name = (filename or "").lower()
    if name.endswith(".json") or (not name.endswith((".yaml", ".yml")) and content.lstrip().startswith("{")):
        doc = _json(content)
    else:
        doc = _yaml(content)
    if not isinstance(doc, dict):
        raise IBNError(400, 'File phải là một bảng khai báo có mục "intents" (danh sách intent).')
    return doc


def params_error(type_, params):
    """Tham số của một mục sai khuôn (tên lạ, giá trị sai kiểu, tên LAN / switch viết sai) -> câu báo lỗi; None khi dùng được hết"""
    t = type_.strip().lower()
    known = PARAMS.get(t)
    if not known:
        return None
    sla = params.get("sla") or {}
    extra = [str(k) for k in params if k not in known and not (t == "sdwan" and k in SLA)]
    extra += [f"sla.{k}" for k in sla if k not in SLA] if t == "sdwan" and isinstance(sla, dict) else []
    if extra:
        names = ", ".join(f"sla ({', '.join(SLA)})" if k == "sla" else k for k in known)
        return f"Tham số không hỗ trợ: {', '.join(extra)} (loại {t} chỉ nhận {names})."
    if not isinstance(sla, dict):
        return "Tham số sla phải là một bảng, ví dụ {latency: 60, jitter: 10, loss: 2}."
    ips = params.get("ips")
    if ips is not None and not (isinstance(ips, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in ips.items())):
        return "Tham số ips phải là một bảng máy: IP, ví dụ {h1: 10.1.20.11, h2: 10.1.20.12}."
    for k in ("new_switch", "only", "deny"):
        if not isinstance(params.get(k) or False, bool):
            return f"Tham số {k} chỉ nhận true hoặc false."
    bad = [str(n) for k in LAN_NAMES.get(t, ()) for n in _as_list(params.get(k)) if not _lan_name(n)]
    if bad:
        return f"Tên LAN không hợp lệ: {', '.join(bad)} (viết liền, bắt đầu bằng chữ, tối đa 30 ký tự)."
    if params.get("switch") and not _switch(params["switch"]):
        return f"Tên switch không hợp lệ: {params['switch']} (ví dụ đúng: c1sw1)."
    return None


def _entry(it):
    """Một mục của danh sách intents -> {kind: text | struct, ...} hoặc {error}"""
    if isinstance(it, str):
        it = {"text": it}
    if not isinstance(it, dict):
        return {"error": "Mỗi mục phải là một câu intent hoặc một khai báo có type và params."}
    text = it.get("text")
    if text is not None and not isinstance(text, str):
        return {"error": '"text" phải là một câu.'}
    text = (text or "").strip() or None
    unknown = sorted(set(map(str, it)) - FIELDS)
    if unknown:
        return {"error": f"Trường không hỗ trợ: {', '.join(unknown)} (chỉ nhận text, type, params, enabled).", "text": text}
    enabled = it.get("enabled", True)
    if not isinstance(enabled, bool):
        return {"error": '"enabled" chỉ nhận true hoặc false.', "text": text}
    if it.get("type") is not None or it.get("params") is not None:
        if not isinstance(it.get("type"), str) or not isinstance(it.get("params"), dict):
            return {"error": '"type" phải là tên loại intent và "params" là một bảng tham số.', "text": text}
        bad = params_error(it["type"], it["params"])
        if bad:
            return {"error": bad, "text": text}
        return {"kind": "struct", "type": it["type"].strip(), "params": it["params"], "text": text, "enabled": enabled}
    if not text:
        return {"error": 'Mục thiếu "text" (câu intent) hoặc "type" + "params".'}
    return {"kind": "text", "text": text, "enabled": enabled}


def entries(doc):
    """Bảng khai báo -> (chế độ them | thay_the, tên mạng ghi trong file, các mục đã tách); sai khuôn chung -> lỗi 400"""
    mode = MODES.get(str(doc.get("mode", "them")).strip().lower())
    if not mode:
        raise IBNError(400, 'Mục "mode" chỉ nhận "them" (thêm vào) hoặc "thay_the" (thay toàn bộ).')
    unknown = sorted(set(map(str, doc)) - {"network", "mode", "intents"})
    if unknown:
        raise IBNError(400, f"Mục không hỗ trợ ở đầu file: {', '.join(unknown)} (chỉ nhận network, mode, intents).")
    raw = doc.get("intents")
    if not isinstance(raw, list) or not raw:
        raise IBNError(400, 'File chưa có danh sách "intents" hoặc danh sách rỗng.')
    if len(raw) > MAX_ITEMS:
        raise IBNError(400, f"File có {len(raw)} intent, tối đa {MAX_ITEMS} intent mỗi lần nhập.")
    out = [_entry(it) for it in raw]
    n_text = sum(1 for x in out if x.get("kind") == "text")
    if n_text > MAX_TEXT:
        raise IBNError(400, f"File có {n_text} câu tiếng Việt cần hệ thống hiểu (mỗi câu mất vài giây tới vài chục giây); tối đa "
                            f"{MAX_TEXT} câu mỗi lần — các mục còn lại hãy viết dạng type + params.")
    return mode, doc.get("network"), out


def network_matches(value, key):
    """Tên mạng ghi trong file có khớp mạng đang chọn không (nhận mã đầy đủ, tên file topo hoặc tên mạng)"""
    if value in (None, ""):
        return True
    stem, _, topo = key.partition(":")
    return str(value).strip() in (key, stem, topo)


def dump(doc, fmt):
    """Bảng khai báo -> nội dung file YAML (khi máy chủ có PyYAML) hoặc JSON"""
    if fmt == "yaml" and has_yaml():
        import yaml
        return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, default_flow_style=None, width=120)
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
