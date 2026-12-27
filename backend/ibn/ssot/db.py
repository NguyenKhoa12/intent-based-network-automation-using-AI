import sqlite3
from contextlib import contextmanager

from .. import config

SCHEMA = """
-- Phiên bản cấu hình intent của từng mạng
CREATE TABLE IF NOT EXISTS revisions (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    time      REAL NOT NULL,
    username  TEXT NOT NULL,
    sid       TEXT,              -- phiên đăng nhập đã tạo phiên bản này
    network   TEXT,              -- mạng mà cấu hình này thuộc về
    action    TEXT NOT NULL,     -- init | create | update | enable | disable | delete | rollback
    summary   TEXT NOT NULL,
    based_on  INTEGER,           -- phiên bản ngay trước đó
    snapshot  TEXT NOT NULL,     -- JSON: toàn bộ danh sách intent sau thay đổi
    approved_by TEXT,            -- người duyệt
    request_id  INTEGER          -- yêu cầu phê duyệt đã sinh ra phiên bản này
);

-- Chính sách và kế hoạch đã dịch của từng phiên bản
CREATE TABLE IF NOT EXISTS policies (
    revision_id INTEGER PRIMARY KEY,
    network     TEXT,
    time        REAL NOT NULL,
    version     INTEGER NOT NULL, -- phiên bản quy ước dịch (planner.PLAN_VERSION)
    digest      TEXT NOT NULL,    -- SHA-256 của kế hoạch
    policy      TEXT NOT NULL,    -- JSON: phân đoạn, luật chặn, chính sách chọn đường
    plan        TEXT NOT NULL,    -- JSON: kế hoạch thao tác
    backfilled  INTEGER NOT NULL DEFAULT 0  -- 1: dịch bù cho phiên bản chưa có chính sách
);

-- Yêu cầu thay đổi cấu hình chờ phê duyệt
CREATE TABLE IF NOT EXISTS change_requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    time        REAL NOT NULL,
    network     TEXT NOT NULL,
    username    TEXT NOT NULL,   -- người gửi
    role        TEXT,
    sid         TEXT,
    ip          TEXT,
    op          TEXT NOT NULL,   -- create | update | delete | copy | restore | rollback
    action      TEXT NOT NULL,   -- thao tác ghi vào phiên bản sẽ tạo
    args        TEXT NOT NULL,   -- JSON: tham số để chạy lại thao tác khi duyệt
    summary     TEXT NOT NULL,
    based_on    INTEGER,         -- phiên bản hiện tại của mạng lúc gửi
    signature   TEXT NOT NULL,   -- băm nội dung thay đổi mà người duyệt nhìn thấy
    proposal    TEXT NOT NULL,   -- JSON: thay đổi intent và kế hoạch để người duyệt xem
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected | failed
    reviewer    TEXT,
    reviewed_at REAL,
    note        TEXT,            -- lý do từ chối / lỗi khi duyệt
    revision_id INTEGER          -- phiên bản tạo ra khi duyệt
);
CREATE INDEX IF NOT EXISTS change_requests_status ON change_requests(network, status, id);

-- Kết quả mỗi lần kiểm chứng intent bằng ping / đường đi thật
CREATE TABLE IF NOT EXISTS verify_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    time        REAL NOT NULL,
    network     TEXT NOT NULL,
    run_id      TEXT,
    revision_id INTEGER,
    trigger     TEXT NOT NULL,   -- deploy | manual | periodic | sdwan | change
    intents     INTEGER NOT NULL,
    passed      INTEGER NOT NULL,
    total       INTEGER NOT NULL,
    duration_ms INTEGER,
    failed      TEXT             -- JSON: các phép thử không đạt
);
CREATE INDEX IF NOT EXISTS verify_runs_time ON verify_runs(network, time);

-- Trạng thái áp dụng intent lên mạng đang chạy
CREATE TABLE IF NOT EXISTS intent_runtime (
    intent_id  INTEGER PRIMARY KEY,
    run_id     TEXT,
    status     TEXT,             -- applied | failed
    message    TEXT,
    commands   TEXT,             -- JSON: lệnh đã chạy
    applied_at REAL,
    verify     TEXT              -- JSON: kết quả kiểm chứng gần nhất
);

-- Kết quả đối chiếu cấu hình thật của mạng đang chạy
CREATE TABLE IF NOT EXISTS assurance (
    network    TEXT PRIMARY KEY,
    run_id     TEXT,             -- lần chạy mạng
    deployed   INTEGER,          -- phiên bản đã triển khai lên lần chạy này
    checked_at REAL,             -- lần đối chiếu gần nhất
    drift      TEXT,             -- JSON: các điểm lệch ([] = khớp)
    error      TEXT,             -- lỗi của lần đối chiếu gần nhất
    streak     INTEGER NOT NULL DEFAULT 0,  -- số lần đối chiếu liên tiếp thấy lệch
    fixes      TEXT,             -- JSON: thời điểm các lần tự khắc phục
    alert      TEXT,             -- cảnh báo đang mở
    alert_at   REAL,
    verified_at     REAL,        -- lần kiểm chứng định kỳ gần nhất
    verify_streak   INTEGER NOT NULL DEFAULT 0,  -- số lần kiểm chứng định kỳ liên tiếp không đạt
    verify_alert    TEXT,        -- cảnh báo của kiểm chứng định kỳ
    verify_alert_at REAL
);

-- Nhật ký hoạt động
CREATE TABLE IF NOT EXISTS audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    time        REAL NOT NULL,
    username    TEXT,
    role        TEXT,
    sid         TEXT,
    ip          TEXT,
    category    TEXT NOT NULL,   -- auth | intent | config | network | assurance
    action      TEXT NOT NULL,
    detail      TEXT,
    result      TEXT NOT NULL DEFAULT 'ok',
    revision_id INTEGER
);
CREATE INDEX IF NOT EXISTS audit_time ON audit(time);
CREATE INDEX IF NOT EXISTS audit_sid ON audit(sid);

-- Phiên đăng nhập
CREATE TABLE IF NOT EXISTS sessions (
    sid        TEXT PRIMARY KEY,
    username   TEXT NOT NULL,
    role       TEXT,
    ip         TEXT,
    user_agent TEXT,
    started_at REAL NOT NULL,
    last_seen  REAL NOT NULL,
    ended_at   REAL,
    end_reason TEXT
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- Số đo SLA từng đường WAN theo thời gian
CREATE TABLE IF NOT EXISTS wan_samples (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     REAL NOT NULL,
    network  TEXT NOT NULL,
    run_id   TEXT,
    site     TEXT NOT NULL,
    wan      TEXT NOT NULL,      -- mpls | internet | lte
    up       INTEGER NOT NULL,   -- còn nhận được gói
    latency  REAL,               -- RTT trung bình (ms)
    jitter   REAL,               -- mdev của RTT (ms)
    loss     REAL NOT NULL,      -- % mất gói
    sent     INTEGER,
    shaping  TEXT                -- JSON: thông số netem đang đặt trên đường
);
CREATE INDEX IF NOT EXISTS wan_samples_link ON wan_samples(network, run_id, site, wan, time);
-- Tra số đo một đường qua mọi lần chạy mạng
CREATE INDEX IF NOT EXISTS wan_samples_site ON wan_samples(network, site, wan, time);

-- Đường WAN đang dùng của từng (intent, chi nhánh)
CREATE TABLE IF NOT EXISTS sdwan_paths (
    network   TEXT NOT NULL,
    intent_id INTEGER NOT NULL,
    site      TEXT NOT NULL,
    run_id    TEXT,
    wan       TEXT NOT NULL,
    reason    TEXT,
    since     REAL NOT NULL,     -- thời điểm bắt đầu dùng đường này
    PRIMARY KEY (network, intent_id, site)
);

-- Các lần chuyển đường WAN
CREATE TABLE IF NOT EXISTS wan_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    time        REAL NOT NULL,   -- lúc chuyển xong
    network     TEXT NOT NULL,
    run_id      TEXT,
    intent_id   INTEGER,
    app         TEXT,
    site        TEXT,
    from_wan    TEXT,
    to_wan      TEXT,
    reason      TEXT,
    detected_at REAL,            -- lần đo đầu tiên thấy đường cũ có sự cố
    apply_ms    INTEGER,         -- thời gian áp dụng luật mới lên router
    result      TEXT NOT NULL DEFAULT 'ok',
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS wan_events_time ON wan_events(network, time);

-- Điểm sức khỏe mạng theo từng lần chấm
CREATE TABLE IF NOT EXISTS health_samples (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     REAL NOT NULL,
    network  TEXT NOT NULL,
    run_id   TEXT,
    score    REAL,               -- điểm chung 0–100
    metrics  TEXT NOT NULL,      -- JSON: {tiêu chí: [giá trị, điểm]}
    detail   TEXT                -- JSON: chi tiết của lần đo
);
CREATE INDEX IF NOT EXISTS health_samples_time ON health_samples(network, time);

-- Bố cục sơ đồ mạng do người dùng sắp xếp
CREATE TABLE IF NOT EXISTS diagram_layouts (
    network  TEXT PRIMARY KEY,
    time     REAL NOT NULL,
    username TEXT NOT NULL,
    layout   TEXT NOT NULL       -- JSON: {"positions", "frames", "notes"}
);

-- Các đề xuất sửa intent đã hiện và đề xuất được chọn (BL01)
CREATE TABLE IF NOT EXISTS fix_choices (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     REAL NOT NULL,
    network  TEXT,
    username TEXT,
    shown    TEXT NOT NULL,      -- JSON: các đề xuất theo thứ tự đã hiện
    chosen   INTEGER NOT NULL    -- vị trí đề xuất được chọn trong shown
);

-- Câu người dùng gõ và intent cuối cùng đã lưu (SL06)
CREATE TABLE IF NOT EXISTS nlu_feedback (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    time          REAL NOT NULL,
    network       TEXT,
    username      TEXT,
    text          TEXT NOT NULL,     -- câu người dùng gõ đầu tiên
    origin_type   TEXT,              -- loại intent hệ thống hiểu lần đầu
    origin_params TEXT,
    final_text    TEXT,              -- câu đã lưu
    final_type    TEXT NOT NULL,
    final_params  TEXT NOT NULL,
    accepted      INTEGER NOT NULL,  -- 1: lưu đúng như hệ thống hiểu; 0: người dùng đã sửa
    source        TEXT,              -- typed | form | fix | choose | linked | decompose | voice
    parser        TEXT,
    confidence    REAL,
    status        TEXT NOT NULL DEFAULT 'new',  -- new | approved | rejected | testset
    note          TEXT
);
CREATE INDEX IF NOT EXISTS nlu_feedback_status ON nlu_feedback(status, id);

-- Cảnh báo tập trung, gom thành sự cố (BL05)
CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    time        REAL NOT NULL,
    network     TEXT,
    run_id      TEXT,
    source      TEXT NOT NULL,       -- monitor | browser | assurance | verify | sdwan | health | anomaly | forecast | unmanaged
    kind        TEXT NOT NULL,       -- link_down | node_down | net_stopped | traffic | drift | verify | sdwan | anomaly | ...
    severity    TEXT NOT NULL DEFAULT 'warning',  -- critical | warning | info
    device      TEXT,                -- thiết bị liên quan
    link        TEXT,                -- liên kết "a|b"
    akey        TEXT NOT NULL,       -- khóa chống trùng cảnh báo đang mở
    message     TEXT NOT NULL,
    detail      TEXT,                -- JSON
    resolved_at REAL
);
CREATE INDEX IF NOT EXISTS alerts_time ON alerts(network, time);
CREATE INDEX IF NOT EXISTS alerts_open ON alerts(akey, resolved_at);

-- Lưu lượng từng host và từng liên kết theo thời gian
CREATE TABLE IF NOT EXISTS traffic_samples (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     REAL NOT NULL,
    network  TEXT NOT NULL,
    run_id   TEXT,
    data     TEXT NOT NULL       -- JSON: {"h": {host: [gửi, nhận]}, "l": {"a|b": [Mbps, % dùng]}}
);
CREATE INDEX IF NOT EXISTS traffic_samples_time ON traffic_samples(network, time);

-- Lịch sử lệch cấu hình (KP02)
CREATE TABLE IF NOT EXISTS drift_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    time       REAL NOT NULL,
    network    TEXT NOT NULL,
    run_id     TEXT,
    revision   INTEGER,
    n          INTEGER NOT NULL,
    signature  TEXT NOT NULL,     -- băm tập điểm lệch
    kinds      TEXT NOT NULL,     -- JSON: {loại: số điểm}
    switches   TEXT,              -- JSON: các thiết bị bị lệch
    sample     TEXT,              -- JSON: vài điểm lệch đầu
    cause      TEXT,              -- nguyên nhân phân loại được
    action     TEXT,              -- fix_now | wait | alert
    confidence REAL
);
CREATE INDEX IF NOT EXISTS drift_events_time ON drift_events(network, time);

-- Quyết định chọn đường của mô hình học máy (SW01)
CREATE TABLE IF NOT EXISTS sdwan_shadow (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    time      REAL NOT NULL,
    network   TEXT NOT NULL,
    run_id    TEXT,
    intent_id INTEGER,
    site      TEXT,
    current   TEXT,
    rule_wan  TEXT,
    ml_wan    TEXT,
    prob      REAL,               -- xác suất đường đang dùng vi phạm SLA trong vài lần đo tới
    reason    TEXT,
    outcome   TEXT                -- diễn biến thật sau quyết định
);
CREATE INDEX IF NOT EXISTS sdwan_shadow_time ON sdwan_shadow(network, time);

-- Nhãn sự cố của kịch bản thử, dùng để huấn luyện và đánh giá (DT02)
CREATE TABLE IF NOT EXISTS fault_labels (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    time      REAL NOT NULL,
    start     REAL NOT NULL,
    end       REAL,
    network   TEXT,
    scenario  TEXT,
    fault     TEXT NOT NULL,
    component TEXT,
    params    TEXT,
    source    TEXT
);
CREATE INDEX IF NOT EXISTS fault_labels_time ON fault_labels(start);

-- Thông báo lỗi chưa khớp mục nào của kho tri thức lỗi (BL02)
CREATE TABLE IF NOT EXISTS errkb_unknown (
    masked    TEXT PRIMARY KEY,
    text      TEXT NOT NULL,
    context   TEXT,
    count     INTEGER NOT NULL DEFAULT 1,
    first_time REAL NOT NULL,
    last_time  REAL NOT NULL
);

-- Trạng thái học trực tuyến của các mô hình nhỏ
CREATE TABLE IF NOT EXISTS ai_state (
    key   TEXT PRIMARY KEY,
    time  REAL NOT NULL,
    value TEXT NOT NULL
);

-- Người dùng của hệ thống quản trị
CREATE TABLE IF NOT EXISTS users (
    username    TEXT PRIMARY KEY COLLATE NOCASE,
    full_name   TEXT,
    email       TEXT,              -- nơi nhận thông báo cảnh báo được giao
    role        TEXT NOT NULL,     -- super_admin | network_admin | operator | viewer
    status      TEXT NOT NULL DEFAULT 'active',  -- active | locked
    permissions TEXT,              -- JSON: quyền riêng của tài khoản (NULL = theo vai trò)
    pw_salt     TEXT NOT NULL,     -- muối của PBKDF2-HMAC-SHA256
    pw_hash     TEXT NOT NULL,
    pw_iter     INTEGER NOT NULL,
    pw_changed  REAL,
    weak_pw     INTEGER NOT NULL DEFAULT 0,      -- 1: mật khẩu yếu / mặc định
    created_at  REAL NOT NULL,
    created_by  TEXT,
    updated_at  REAL,
    last_login  REAL
);

-- API token cho hệ thống khác, chỉ lưu SHA-256
CREATE TABLE IF NOT EXISTS api_tokens (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    username   TEXT NOT NULL,      -- tài khoản sở hữu token
    prefix     TEXT NOT NULL,      -- vài ký tự đầu để nhận ra token
    token_hash TEXT NOT NULL UNIQUE,
    read_only  INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    expires_at REAL,
    last_used  REAL,
    last_ip    TEXT,
    revoked_at REAL
);

CREATE TABLE IF NOT EXISTS user_avatars (
    username   TEXT PRIMARY KEY COLLATE NOCASE,
    mime       TEXT NOT NULL,
    data       BLOB NOT NULL,
    updated_at REAL NOT NULL
);

-- Logo và ảnh bìa trang đăng nhập do Super Admin tải lên
CREATE TABLE IF NOT EXISTS branding (
    kind       TEXT PRIMARY KEY,
    mime       TEXT NOT NULL,
    data       BLOB NOT NULL,
    updated_at REAL NOT NULL,
    username   TEXT
);

-- Lịch bảo trì
CREATE TABLE IF NOT EXISTS maintenance (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    network      TEXT,             -- NULL = mọi mạng
    start        REAL NOT NULL,
    end          REAL NOT NULL,
    reason       TEXT NOT NULL,
    mute         INTEGER NOT NULL DEFAULT 1,  -- không gửi thông báo ra ngoài
    pause_fix    INTEGER NOT NULL DEFAULT 1,  -- tạm dừng tự khắc phục lệch cấu hình
    created_by   TEXT,
    created_at   REAL NOT NULL,
    cancelled_at REAL,
    cancelled_by TEXT
);
CREATE INDEX IF NOT EXISTS maintenance_time ON maintenance(start, end);

-- Thông báo đã gửi ra ngoài (email, webhook)
CREATE TABLE IF NOT EXISTS notify_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     REAL NOT NULL,
    channel  TEXT NOT NULL,        -- id kênh thông báo
    alert_id INTEGER,
    event    TEXT NOT NULL,        -- open | resolve | repeat | assign | test | schedule
    ok       INTEGER NOT NULL,
    detail   TEXT
);
CREATE INDEX IF NOT EXISTS notify_log_time ON notify_log(time);

-- Bản sao lưu cấu hình của từng thiết bị
CREATE TABLE IF NOT EXISTS config_backups (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     REAL NOT NULL,
    network  TEXT NOT NULL,
    run_id   TEXT,
    device   TEXT NOT NULL,
    kind     TEXT NOT NULL,        -- switch | router | host
    digest   TEXT NOT NULL,        -- SHA-256 của cấu hình đã chuẩn hóa
    config   TEXT NOT NULL,
    trigger  TEXT NOT NULL,        -- periodic | manual | deploy
    username TEXT,                 -- người bấm sao lưu (NULL = hệ thống)
    cause    TEXT,                 -- first | new_run | system | unknown
    added    INTEGER,
    removed  INTEGER,
    note     TEXT
);
CREATE INDEX IF NOT EXISTS config_backups_dev ON config_backups(network, device, id);

-- Thiết bị đầu cuối: MAC học được trên switch, IP, cổng và VLAN
CREATE TABLE IF NOT EXISTS endpoints (
    network    TEXT NOT NULL,
    mac        TEXT NOT NULL,
    ip         TEXT,
    node       TEXT,
    switch     TEXT,
    port       TEXT,
    vlan       INTEGER,
    status     TEXT,               -- ok | unknown | moved
    first_seen REAL NOT NULL,
    last_seen  REAL NOT NULL,
    PRIMARY KEY (network, mac)
);

CREATE TABLE IF NOT EXISTS unregistered_devices (
    network    TEXT NOT NULL,
    device     TEXT NOT NULL,
    info       TEXT,
    first_seen REAL NOT NULL,
    last_seen  REAL NOT NULL,
    PRIMARY KEY (network, device)
);

-- Tiếp nhận thiết bị mới
CREATE TABLE IF NOT EXISTS onboarding (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    network     TEXT NOT NULL,
    serial      TEXT NOT NULL,
    status      TEXT NOT NULL,     -- planned | pending | active | rejected | removed
    name        TEXT,
    label       TEXT,
    plan_parent TEXT,              -- switch cha ghi lúc khai báo trước
    parent      TEXT,              -- switch cha thiết bị thật sự cắm vào
    port        TEXT,
    site        TEXT,
    model       TEXT,
    sdn         INTEGER NOT NULL DEFAULT 0,
    hosts       TEXT,              -- JSON: máy phía sau switch
    vlan        INTEGER,           -- VLAN của máy phía sau
    note        TEXT,
    auto        INTEGER NOT NULL DEFAULT 0,  -- 1: tự cấu hình vì khớp khai báo trước
    created_by  TEXT,
    created_at  REAL NOT NULL,
    seen_at     REAL,
    decided_by  TEXT,
    decided_at  REAL,
    UNIQUE (network, serial)
);

-- Mở / đóng chi nhánh khi mạng đang chạy
CREATE TABLE IF NOT EXISTS branches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    network     TEXT NOT NULL,
    code        TEXT NOT NULL,
    k           INTEGER NOT NULL,
    status      TEXT NOT NULL,
    spec        TEXT NOT NULL,
    layout      TEXT,
    profile     TEXT,
    note        TEXT,
    created_by  TEXT,
    created_at  REAL NOT NULL,
    decided_by  TEXT,
    decided_at  REAL,
    built_at    REAL,
    removed_by  TEXT,
    removed_at  REAL
);

-- Phương án đã đưa ra và phương án được chọn cho câu nêu mục tiêu
CREATE TABLE IF NOT EXISTS goal_choices (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     REAL NOT NULL,
    network  TEXT,
    username TEXT,
    goal     TEXT NOT NULL,      -- JSON: {goal, zone, app, sites}
    shown    TEXT NOT NULL,      -- JSON: các phương án theo thứ tự đã hiện
    chosen   INTEGER NOT NULL    -- vị trí phương án được chọn trong shown
);

-- Phiên trò chuyện ở trang Tạo intent, riêng từng tài khoản
CREATE TABLE IF NOT EXISTS chat_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    network     TEXT NOT NULL,
    title       TEXT NOT NULL,
    started_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_sessions_user ON chat_sessions(user_id, network, updated_at);

CREATE TABLE IF NOT EXISTS chat_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL,
    time        REAL NOT NULL,
    role        TEXT NOT NULL,     -- user | bot
    client_id   TEXT UNIQUE,       -- mã tin do trình duyệt đặt, chống ghi trùng
    body        TEXT NOT NULL      -- JSON: nội dung tin
);
CREATE INDEX IF NOT EXISTS chat_messages_session ON chat_messages(session_id, id);
"""

def connect():
    """Mở kết nối SQLite"""
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

@contextmanager
def db():
    """Dùng: with db() as c: c.execute(...)."""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init():
    """Tạo / nâng cấp lược đồ cơ sở dữ liệu"""
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        cols = [r["name"] for r in c.execute("PRAGMA table_info(revisions)").fetchall()]
        if "network" not in cols:
            c.execute("ALTER TABLE revisions ADD COLUMN network TEXT")
        c.execute("UPDATE revisions SET network = 'legacy' WHERE network IS NULL")
        c.execute("CREATE INDEX IF NOT EXISTS revisions_network ON revisions(network, id)")
        _add_columns(c, "revisions", {"approved_by": "TEXT", "request_id": "INTEGER"})
        _add_columns(c, "assurance", {"verified_at": "REAL", "verify_streak": "INTEGER NOT NULL DEFAULT 0",
                                      "verify_alert": "TEXT", "verify_alert_at": "REAL", "clean_at": "REAL"})
        _add_columns(c, "drift_events", {"episode": "INTEGER"})
        _add_columns(c, "wan_events", {"chooser": "TEXT"})
        _add_columns(c, "alerts", {"ack_by": "TEXT", "ack_at": "REAL", "assignee": "TEXT", "notes": "TEXT",
                                   "resolved_by": "TEXT", "suppressed": "INTEGER NOT NULL DEFAULT 0",
                                   "notified": "INTEGER NOT NULL DEFAULT 0", "last_notified": "REAL"})
        _add_columns(c, "change_requests", {"scheduled_at": "REAL", "scheduled_by": "TEXT", "reason": "TEXT"})
        _add_columns(c, "alerts", {"site": "TEXT"})
        c.execute("CREATE INDEX IF NOT EXISTS alerts_site ON alerts(network, site, resolved_at)")
        _add_columns(c, "users", {"sites": "TEXT"})
        _add_columns(c, "users", {"view_sites": "TEXT"})
        _add_columns(c, "users", {"avatar_at": "REAL"})
        _add_columns(c, "users", {"uid": "INTEGER"})
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_uid ON users(uid)")
        assign_uids(c)
        _add_columns(c, "onboarding", {"vlan": "INTEGER"})


def assign_uids(c):
    """Cấp mã định danh cho tài khoản chưa có; mã của tài khoản đã xóa không bao giờ cấp lại"""
    rows = c.execute("SELECT username FROM users WHERE uid IS NULL ORDER BY created_at, username").fetchall()
    if not rows:
        return
    saved = c.execute("SELECT value FROM meta WHERE key = 'user_uid_last'").fetchone()
    last = max(int(saved["value"]) if saved else 0, c.execute("SELECT COALESCE(MAX(uid), 0) AS n FROM users").fetchone()["n"])
    for r in rows:
        last += 1
        c.execute("UPDATE users SET uid = ? WHERE username = ?", (last, r["username"]))
    c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('user_uid_last', ?)", (str(last),))


def state_get(key, default=None):
    """Trạng thái học trực tuyến đã lưu (bảng ai_state) -> giá trị JSON, chưa có thì default."""
    import json
    with db() as c:
        row = c.execute("SELECT value FROM ai_state WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except ValueError:
        return default


def state_set(key, value):
    """Lưu trạng thái AI dạng JSON theo khóa"""
    import json
    import time
    with db() as c:
        c.execute("INSERT OR REPLACE INTO ai_state(key, time, value) VALUES (?, ?, ?)",
                  (key, time.time(), json.dumps(value, ensure_ascii=False, default=str)))


def _add_columns(c, table, cols):
    """Thêm cột còn thiếu vào bảng"""
    have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, kind in cols.items():
        if name not in have:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
