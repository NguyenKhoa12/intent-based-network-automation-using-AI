import json
import time

from .db import db

FAULTS = ("link_down", "wan_degrade", "wan_down", "iperf_load", "port_tag", "flow_delete", "onos_restart", "host_ip", "other")


def add(network, fault, component=None, start=None, end=None, params=None, scenario=None, source="faults.py"):
    """Ghi nhãn một sự cố gây ra -> id"""
    if fault not in FAULTS:
        raise ValueError(f"Loại sự cố không hợp lệ: {fault}")
    with db() as c:
        return c.execute("INSERT INTO fault_labels(time, start, end, network, scenario, fault, component, params, source) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (time.time(), float(start or time.time()), float(end) if end else None, network, scenario, fault,
                          component, json.dumps(params or {}, ensure_ascii=False), source)).lastrowid


def close(fid, end=None):
    """Đánh dấu kết thúc một sự cố có nhãn"""
    with db() as c:
        return c.execute("UPDATE fault_labels SET end = ? WHERE id = ?", (end or time.time(), fid)).rowcount


def query(network=None, since=None, limit=1000):
    """Danh sách sự cố có nhãn theo mạng / thời gian"""
    where, args = [], []
    if network:
        where.append("network = ?")
        args.append(network)
    if since:
        where.append("start >= ?")
        args.append(since)
    sql = "SELECT * FROM fault_labels" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY start DESC LIMIT ?"
    args.append(limit)
    with db() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    for r in rows:
        r["params"] = json.loads(r["params"] or "{}")
    return rows
