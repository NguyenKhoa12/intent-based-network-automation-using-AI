SERVICES = {
    "web": {"label": "Web (HTTP/HTTPS)", "match": [{"proto": "tcp", "port": "80"}, {"proto": "tcp", "port": "443"}]},
    "ssh": {"label": "SSH", "match": [{"proto": "tcp", "port": "22"}]},
    "telnet": {"label": "Telnet", "match": [{"proto": "tcp", "port": "23"}]},
    "ping": {"label": "Ping (ICMP)", "match": [{"proto": "icmp"}]},
    "dns": {"label": "DNS", "match": [{"proto": "udp", "port": "53"}, {"proto": "tcp", "port": "53"}]},
    "ftp": {"label": "FTP", "match": [{"proto": "tcp", "port": "20-21"}]},
    "rdp": {"label": "Remote Desktop", "match": [{"proto": "tcp", "port": "3389"}]},
    "smb": {"label": "Chia sẻ file (SMB)", "match": [{"proto": "tcp", "port": "445"}]},
}


def label(service):
    """Nhãn tiếng Việt của dịch vụ"""
    return SERVICES[service]["label"] if service in SERVICES else "mọi lưu lượng"


def match_of(service):
    """Bộ lọc của dịch vụ; None (mọi lưu lượng) -> []."""
    return [dict(m) for m in SERVICES[service]["match"]] if service else []
