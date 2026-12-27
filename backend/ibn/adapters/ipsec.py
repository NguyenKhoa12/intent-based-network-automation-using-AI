import re
import secrets
import threading
import time

from . import pki, router, services

AEAD = "rfc4106(gcm(aes))"
KEY_BYTES, ICV_BITS = 20, 128
REKEY_S, GRACE_S = 600, 5
TUNNEL_MTU = 1400
REQID_BASE = 100
REPLAY = (["replay-window", "1024", "flag", "esn"], ["replay-window", "32"])
_STATE_HEAD = re.compile(r"^src (\S+) dst (\S+)")
_SPI = re.compile(r"\bproto esp spi (0x[0-9a-f]+)")
_CURRENT = re.compile(r"(\d+)\(bytes\), (\d+)\(packets\)")


def pairs(model):
    """Các cặp đầu đường hầm GRE cần mã hóa trên cùng loại WAN (lưới đầy đủ): [{wan, a, a_ip, a_site, b, b_ip, b_site}]"""
    out = []
    for w in router.PREFERENCE:
        ends = [(router.owner(s, w), s["wans"][w]["ip"], code) for code, s in sorted(model.get("sites", {}).items())
                if s["wans"].get(w, {}).get("tun")]
        for i, a in enumerate(ends):
            for b in ends[i + 1:]:
                out.append({"wan": w, "a": a[0], "a_ip": a[1], "a_site": a[2], "b": b[0], "b_ip": b[1], "b_site": b[2]})
    return out


def pair_key(p):
    """Khóa nhận diện một cặp (loại WAN, IP hai đầu)"""
    return f"{p['wan']}:{p['a_ip']}-{p['b_ip']}"


def new_sa():
    """Một SA mới cho một chiều: SPI ngẫu nhiên (bỏ dải dành riêng 0–255) và khóa AES-GCM 128 bit kèm salt"""
    return {"spi": f"0x{secrets.randbelow(0xFFFFFF00) + 0x100:08x}", "key": "0x" + secrets.token_hex(KEY_BYTES)}


def state_argv(src, dst, sa, reqid, replay):
    """Lệnh thêm một SA (ESP chế độ transport, AES-GCM)"""
    return (["ip", "xfrm", "state", "add", "src", src, "dst", dst, "proto", "esp", "spi", sa["spi"], "reqid", str(reqid), "mode",
             "transport"] + list(replay) + ["aead", AEAD, sa["key"], str(ICV_BITS)])


def state_del_argv(src, dst, spi):
    """Lệnh xóa một SA theo SPI"""
    return ["ip", "xfrm", "state", "delete", "src", src, "dst", dst, "proto", "esp", "spi", spi]


def policy_argv(src, dst, direction, reqid):
    """Lệnh đặt chính sách bắt buộc ESP cho mọi gói giữa hai IP WAN (dir out: mã hóa khi gửi; dir in: chỉ nhận gói đã mã hóa)"""
    return ["ip", "xfrm", "policy", "update", "src", f"{src}/32", "dst", f"{dst}/32", "dir", direction, "tmpl", "src", src, "dst", dst,
            "proto", "esp", "reqid", str(reqid), "mode", "transport"]


def policy_commands(p, reqid):
    """{router: [argv]} chính sách hai chiều của một cặp ở cả hai đầu"""
    a, b = p["a_ip"], p["b_ip"]
    return {p["a"]: [policy_argv(a, b, "out", reqid), policy_argv(b, a, "in", reqid)],
            p["b"]: [policy_argv(b, a, "out", reqid), policy_argv(a, b, "in", reqid)]}


def policy_del_commands(p):
    """{router: [argv]} gỡ chính sách bắt buộc ESP của một cặp ở cả hai đầu"""
    a, b = p["a_ip"], p["b_ip"]

    def rm(src, dst, d):
        """Lệnh gỡ một chính sách"""
        return ["ip", "xfrm", "policy", "delete", "src", f"{src}/32", "dst", f"{dst}/32", "dir", d]

    return {p["a"]: [rm(a, b, "out"), rm(b, a, "in")], p["b"]: [rm(b, a, "out"), rm(a, b, "in")]}


def install_order(p, ab, ba, reqid, replay):
    """[(router, argv)] thêm SA của hai chiều: đầu nhận cài trước đầu gửi để đổi khóa không mất gói"""
    a, b = p["a_ip"], p["b_ip"]
    return [(p["b"], state_argv(a, b, ab, reqid, replay)), (p["a"], state_argv(b, a, ba, reqid, replay)),
            (p["a"], state_argv(a, b, ab, reqid, replay)), (p["b"], state_argv(b, a, ba, reqid, replay))]


def remove_order(p, ab_spi, ba_spi):
    """[(router, argv)] xóa SA cũ của hai chiều ở cả hai đầu"""
    a, b = p["a_ip"], p["b_ip"]
    return [(p["a"], state_del_argv(a, b, ab_spi)), (p["b"], state_del_argv(a, b, ab_spi)),
            (p["a"], state_del_argv(b, a, ba_spi)), (p["b"], state_del_argv(b, a, ba_spi))]


def parse_states(text):
    """Kết quả `ip -s xfrm state` -> {SPI: {src, dst, bytes, packets}} (không giữ khóa)"""
    out, cur = {}, None
    for line in (text or "").splitlines():
        m = _STATE_HEAD.match(line.strip()) if not line.startswith((" ", "\t")) else None
        if m:
            cur = {"src": m.group(1), "dst": m.group(2)}
            continue
        if cur is None:
            continue
        m = _SPI.search(line)
        if m:
            cur["spi"] = m.group(1)
            out[m.group(1)] = cur
            continue
        m = _CURRENT.search(line)
        if m and "spi" in cur and "bytes" not in cur:
            cur["bytes"], cur["packets"] = int(m.group(1)), int(m.group(2))
    return {k: {kk: vv for kk, vv in v.items() if kk != "spi"} for k, v in out.items()}


def router_names(model):
    """Router giữ đường hầm GRE (chính và dự phòng)"""
    names = set()
    for s in model.get("sites", {}).values():
        for w, v in s["wans"].items():
            if v.get("tun"):
                names.add(router.owner(s, w))
    return sorted(names, key=services._natural)


def wan_ips(model, name):
    """IP WAN có đường hầm của router name (đưa vào SAN của chứng thư)"""
    return [v["ip"] for s in model.get("sites", {}).values() for w, v in s["wans"].items()
            if v.get("tun") and router.owner(s, w) == name]


class Overlay:
    def __init__(self, model, run, base=pki.PKI_DIR, rekey_s=REKEY_S):
        """Bộ điều khiển mã hóa overlay: cấp chứng thư cho router, phát khóa cho cặp có chứng thư hợp lệ, đổi khóa định kỳ"""
        self.model, self.run, self.base, self.rekey_s = model, run, base, rekey_s
        self.lock = threading.Lock()
        self.sas, self.certs, self.errors, self.replay, self.policies = {}, {}, [], REPLAY[0], set()
        self.reqids = {pair_key(p): REQID_BASE + i for i, p in enumerate(pairs(model))}
        self.known = {}
        self.started = None

    def _exec(self, name, argv):
        """Chạy một lệnh trong namespace router; lỗi thì ghi lại -> True khi chạy được"""
        code, text = self.run(name, argv)
        if code != 0:
            self.errors = (self.errors + [f"{name}: {' '.join(argv[:4])}: {text[:200]}"])[-20:]
        return code == 0

    def enroll(self):
        """Cấp chứng thư (CA nội bộ ký) cho mọi router có đường hầm, kiểm tra lại từng chứng thư"""
        pki.ensure_ca(self.base)
        certs = {}
        for name in router_names(self.model):
            p = pki.issue(name, "router", dns=[f"{name}.{services.DOMAIN}"], ips=wan_ips(self.model, name), base=self.base)
            ok, text = pki.verify(p["cert"], self.base)
            certs[name] = {**pki.describe(p["cert"]), "cert": p["cert"], "valid": ok, "verify": text}
        self.certs = certs

    def trusted(self, name):
        """Router có chứng thư hợp lệ, chưa bị thu hồi"""
        c = self.certs.get(name)
        return bool(c and c.get("valid") and c.get("serial") not in pki.load_revoked(self.base))

    def start(self):
        """Cấp chứng thư (danh sách thu hồi làm mới theo lần dựng mạng), đặt MTU đường hầm, cài SA rồi chính sách bắt buộc ESP cho mọi cặp tin cậy -> số cặp đã mã hóa"""
        with self.lock:
            self.enroll()
            pki.save_revoked({}, self.base)
            for name in router_names(self.model):
                for s in self.model["sites"].values():
                    for w, v in s["wans"].items():
                        if v.get("tun") and router.owner(s, w) == name:
                            self._exec(name, ["ip", "link", "set", "dev", v["tun"], "mtu", str(TUNNEL_MTU)])
            self.started = time.time()
            return self._sync()

    def _reqid(self, k):
        """Mã reqid của cặp k (cặp mới khi mở chi nhánh lúc chạy được cấp mã tiếp theo)"""
        if k not in self.reqids:
            self.reqids[k] = max(self.reqids.values(), default=REQID_BASE - 1) + 1
        return self.reqids[k]

    def _install(self, p):
        """Cài SA mới cho một cặp (thử cửa sổ chống phát lại lớn có ESN trước, không được thì dùng cửa sổ 32); lỗi giữa chừng thì gỡ phần đã cài"""
        ab, ba, reqid = new_sa(), new_sa(), self._reqid(pair_key(p))
        for replay in [self.replay] + [r for r in REPLAY if r != self.replay]:
            steps = install_order(p, ab, ba, reqid, replay)
            if not self._exec(*steps[0]):
                continue
            self.replay = replay
            if all(self._exec(n, a) for n, a in steps[1:]):
                return {"ab": ab["spi"], "ba": ba["spi"], "since": time.time(), "rekeys": 0}
            for n, a in remove_order(p, ab["spi"], ba["spi"]):
                self.run(n, a)
            return None
        return None

    def _protect(self, p, k):
        """Cài chính sách bắt buộc ESP cho cặp đã có SA; lỗi thì gỡ cả chính sách lẫn SA để đường hầm vẫn chạy (không mã hóa) -> đạt?"""
        cmds = policy_commands(p, self._reqid(k))
        if all(self._exec(n, a) for n, argv in cmds.items() for a in argv):
            self.policies.add(k)
            return True
        for n, argv in policy_del_commands(p).items():
            for a in argv:
                self.run(n, a)
        sa = self.sas.pop(k, None)
        if sa:
            for n, a in remove_order(p, sa["ab"], sa["ba"]):
                self.run(n, a)
        return False

    def _sync(self):
        """Đưa các SA về đúng danh sách router tin cậy, gỡ SA của router bị thu hồi -> số cặp đang mã hóa"""
        count = 0
        for p in pairs(self.model):
            k = pair_key(p)
            ok = self.trusted(p["a"]) and self.trusted(p["b"])
            cur = self.sas.get(k)
            self.known[k] = p
            if ok and not cur:
                sa = self._install(p)
                if sa:
                    self.sas[k] = sa
                    if k not in self.policies:
                        self._protect(p, k)
            elif not ok and cur:
                for n, a in remove_order(p, cur["ab"], cur["ba"]):
                    self._exec(n, a)
                self.sas.pop(k, None)
            count += k in self.sas
        return count

    def refresh(self):
        """Mở / đóng chi nhánh lúc chạy: cặp không còn thì gỡ SA và chính sách ở đầu còn lại, cấp chứng thư cho router mới, cài SA cho cặp mới -> số cặp đang mã hóa"""
        with self.lock:
            current = {pair_key(p) for p in pairs(self.model)}
            for k in [k for k in self.known if k not in current]:
                p, sa = self.known.pop(k), self.sas.pop(k, None)
                if sa:
                    for n, a in remove_order(p, sa["ab"], sa["ba"]):
                        self.run(n, a)
                if k in self.policies:
                    self.policies.discard(k)
                    for n, argv in policy_del_commands(p).items():
                        for a in argv:
                            self.run(n, a)
            self.enroll()
            return self._sync()

    def rekey(self, force=False):
        """Đổi khóa các cặp đã quá hạn (hoặc mọi cặp khi force): cài SA mới, chờ GRACE_S giây rồi xóa SA cũ -> số cặp đã đổi"""
        with self.lock:
            now, old, done = time.time(), [], 0
            for p in pairs(self.model):
                k = pair_key(p)
                cur = self.sas.get(k)
                if not cur or (not force and now - cur.get("rekeyed", cur["since"]) < self.rekey_s):
                    continue
                sa = self._install(p)
                if not sa:
                    continue
                old.append((p, cur["ab"], cur["ba"]))
                self.sas[k] = {**sa, "since": cur["since"], "rekeyed": now, "rekeys": cur.get("rekeys", 0) + 1}
                done += 1
        if old:
            time.sleep(GRACE_S)
            with self.lock:
                for p, ab, ba in old:
                    for n, a in remove_order(p, ab, ba):
                        self._exec(n, a)
        return done

    def revoke(self, name):
        """Thu hồi chứng thư của router name: ghi vào danh sách thu hồi, gỡ SA của mọi cặp có nó"""
        with self.lock:
            c = self.certs.get(name)
            if not c:
                raise ValueError(f"{name} không có chứng thư overlay")
            data = pki.load_revoked(self.base)
            data[c["serial"]] = {"name": name, "time": time.time()}
            pki.save_revoked(data, self.base)
            return self._sync()

    def restore(self, name):
        """Bỏ thu hồi: router name được phát khóa lại"""
        with self.lock:
            c = self.certs.get(name)
            if not c:
                raise ValueError(f"{name} không có chứng thư overlay")
            data = pki.load_revoked(self.base)
            data.pop(c["serial"], None)
            pki.save_revoked(data, self.base)
            return self._sync()

    def view(self):
        """Trạng thái mã hóa overlay: chứng thư từng router, từng cặp (SPI, số lần đổi khóa, gói / byte đã mã hóa)"""
        with self.lock:
            counters = {}
            for name in router_names(self.model):
                code, text = self.run(name, ["ip", "-s", "xfrm", "state"])
                if code == 0:
                    counters[name] = parse_states(text)
            revoked = pki.load_revoked(self.base)
            rows = []
            for p in pairs(self.model):
                k = pair_key(p)
                sa = self.sas.get(k)
                row = {"wan": p["wan"], "a": p["a"], "a_site": p["a_site"], "a_ip": p["a_ip"], "b": p["b"], "b_site": p["b_site"],
                       "b_ip": p["b_ip"], "encrypted": bool(sa), "enforced": k in self.policies}
                if sa:
                    out_a = counters.get(p["a"], {}).get(sa["ab"], {})
                    out_b = counters.get(p["b"], {}).get(sa["ba"], {})
                    row.update(spi_ab=sa["ab"], spi_ba=sa["ba"], since=sa["since"], rekeys=sa.get("rekeys", 0),
                               rekeyed=sa.get("rekeyed"), packets_ab=out_a.get("packets"), bytes_ab=out_a.get("bytes"),
                               packets_ba=out_b.get("packets"), bytes_ba=out_b.get("bytes"))
                else:
                    row["blocked_by"] = [n for n in (p["a"], p["b"]) if not self.trusted(n)]
                rows.append(row)
            certs = [{"router": n, **{k: v for k, v in c.items() if k != "cert"},
                      "revoked": c.get("serial") in revoked} for n, c in sorted(self.certs.items(), key=lambda kv: services._natural(kv[0]))]
            return {"algorithm": f"ESP transport, AES-GCM-128 ({AEAD})", "rekey_s": self.rekey_s, "mtu": TUNNEL_MTU,
                    "replay": " ".join(self.replay), "started": self.started, "pairs": rows, "certs": certs,
                    "ca": pki.describe(pki.paths("ca", self.base)["cert"]), "errors": list(self.errors)}
