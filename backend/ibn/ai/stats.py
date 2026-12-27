import math


class Ewma:
    def __init__(self, alpha=0.05, mean=None, var=0.0, n=0):
        """Trung bình và phương sai trượt mũ (EWMA)"""
        self.alpha, self.mean, self.var, self.n = alpha, mean, var, n

    def update(self, x):
        """Cập nhật trung bình / phương sai trượt bằng một mẫu mới"""
        if x is None:
            return
        x = float(x)
        if self.mean is None:
            self.mean, self.var = x, 0.0
        else:
            d = x - self.mean
            self.mean += self.alpha * d
            self.var = (1 - self.alpha) * (self.var + self.alpha * d * d)
        self.n += 1

    @property
    def std(self):
        """Độ lệch chuẩn hiện tại"""
        return math.sqrt(max(self.var, 0.0))

    def z(self, x, floor=1e-6):
        """Điểm z của giá trị so với trung bình trượt"""
        if self.mean is None or x is None:
            return 0.0
        return (float(x) - self.mean) / max(self.std, floor)

    def to_dict(self):
        """Trạng thái EWMA -> dict để lưu"""
        return {"a": self.alpha, "m": self.mean, "v": self.var, "n": self.n}

    @classmethod
    def from_dict(cls, d):
        """Tạo EWMA từ dict đã lưu"""
        d = d or {}
        return cls(d.get("a", 0.05), d.get("m"), d.get("v", 0.0), d.get("n", 0))


def median(vals):
    """Trung vị (bỏ None)"""
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    k = len(v) // 2
    return v[k] if len(v) % 2 else (v[k - 1] + v[k]) / 2


def percentile(vals, q):
    """Phân vị q (0–100) có nội suy (bỏ None)"""
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * q / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] if lo == hi else v[lo] + (v[hi] - v[lo]) * (k - lo)


def mean(vals):
    """Trung bình (bỏ None)"""
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def stdev(vals):
    """Độ lệch chuẩn mẫu (bỏ None)"""
    v = [x for x in vals if x is not None]
    if len(v) < 2:
        return 0.0
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def cusum(vals, k=0.5, h=5.0, warmup=10):
    """Vị trí (chỉ số) đầu tiên CUSUM hai phía vượt ngưỡng h trên chuỗi chuẩn hóa theo `warmup` điểm đầu"""
    v = [x for x in vals if x is not None]
    if len(v) <= warmup:
        return None
    base = v[:warmup]
    m, s = sum(base) / warmup, stdev(base) or (abs(sum(base) / warmup) * 0.05 + 1e-6)
    hi = lo = 0.0
    for i, x in enumerate(v[warmup:], start=warmup):
        z = (x - m) / s
        hi = max(0.0, hi + z - k)
        lo = max(0.0, lo - z - k)
        if hi > h or lo > h:
            return i
    return None


HOLT_ALPHAS = (0.1, 0.2, 0.3, 0.5, 0.7, 0.9)
HOLT_BETAS = (0.01, 0.05, 0.1, 0.2, 0.3)
HOLT_PHIS = (0.8, 0.9, 0.95, 0.98)


def holt_damped(vals, h=10):
    """Holt có xu hướng tắt dần ETS(A,Ad,N), α β φ chọn theo tổng bình phương sai số một bước -> (dự báo h bước, độ lệch chuẩn sai số từng bước, tham số)."""
    import numpy as np
    y = np.array([float(x) for x in vals if x is not None])
    n = len(y)
    if n < 10:
        return [], [], None
    a, b, p = (g.ravel() for g in np.meshgrid(HOLT_ALPHAS, HOLT_BETAS, HOLT_PHIS, indexing="ij"))
    k0 = min(4, n - 1)
    level = np.full(a.shape, y[0])
    trend = np.full(a.shape, (y[k0] - y[0]) / k0)
    sse = np.zeros(a.shape)
    for t in range(1, n):
        pred = level + p * trend
        e = y[t] - pred
        sse += e * e
        new = pred + a * e
        trend = p * trend + a * b * e
        level = new
    i = int(np.argmin(sse))
    al, be, ph = float(a[i]), float(b[i]), float(p[i])
    sigma = math.sqrt(float(sse[i]) / max(n - 6, 1))
    fc, damp = [], 0.0
    for j in range(1, h + 1):
        damp += ph ** j
        fc.append(float(level[i] + damp * trend[i]))
    sds, acc, v = [], 0.0, (al, al * be)
    for j in range(1, h + 1):
        sds.append(sigma * math.sqrt(1.0 + acc))
        c = v[0] + ph * v[1]
        acc += c * c
        v = (v[0] + ph * v[1], ph * v[1])
    return fc, sds, {"alpha": al, "beta": be, "phi": ph, "sigma": round(sigma, 3)}
