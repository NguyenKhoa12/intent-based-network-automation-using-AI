class IBNError(Exception):
    def __init__(self, status_code, detail, extra=None):
        """Lỗi nghiệp vụ kèm mã HTTP"""
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.extra = extra or {}
