from ..adapters import agent


def observe(plan, timeout=60):
    """Đối chiếu cấu hình thật với kế hoạch (không thay đổi gì)"""
    return agent.call_agent({"op": "observe", "plan": plan}, timeout=timeout)


def probe(pairs, timeout=240):
    """Ping thật từng cặp (nguồn, đích, mong_đợi) trên mạng đang chạy -> {(nguồn, đích): liên lạc được?}."""
    resp = agent.call_agent({"op": "verify", "pairs": [list(p) for p in pairs]}, timeout=timeout)
    return {(r["src"], r["dst"]): r["reachable"] for r in resp.get("results", [])}


def bandwidth(pairs, seconds=3, timeout=120):
    """Đo băng thông thật nguồn -> đích bằng iperf -> {("bw", nguồn, đích): Mbps hoặc None (không đo được)}."""
    resp = agent.call_agent({"op": "bandwidth", "pairs": [list(p) for p in pairs], "seconds": seconds}, timeout=timeout)
    return {("bw", r["src"], r["dst"]): r["mbps"] for r in resp.get("results", [])}


def measure_wan(count=10, pairs=None, timeout=60):
    """Đo SLA mọi đường WAN cùng lúc (chi nhánh – trụ sở, và các cặp hai chi nhánh trong pairs [[a, b]])"""
    req = {"op": "measure_wan", "count": count}
    if pairs:
        req["pairs"] = [list(p) for p in pairs]
    return agent.call_agent(req, timeout=timeout)


def dia_check(count=3, timeout=30):
    """Ra Internet trực tiếp (DIA) tại từng site"""
    return agent.call_agent({"op": "dia_check", "count": count}, timeout=timeout)


def route_paths(queries, timeout=60):
    """Đường WAN thật của từng truy vấn {site, peer, proto?, port?}"""
    resp = agent.call_agent({"op": "route_get", "queries": queries}, timeout=timeout)
    return {("path", r["site"], r["peer"], r.get("proto"), r.get("port")): {"wan": r["wan"], "table": r.get("table")}
            for r in resp.get("results", [])}


def health_probe(pairs, count=5, timeout=60, flows=False):
    """Đo chủ động cho trang Sức khỏe mạng: ping cùng lúc từng cặp (nguồn, đích); flows: thử thêm luồng nghiệp vụ"""
    req = {"op": "health_probe", "pairs": [list(p) for p in pairs], "count": count}
    return agent.call_agent({**req, "flows": True} if flows else req, timeout=timeout)
