export const SITE_NAME = 'Quản trị mạng'

export const NAV = [
  { label: 'Tổng quan', icon: 'dashboard', path: '/' },
  {
    label: 'Giám sát',
    icon: 'navMonitor',
    items: [
      { label: 'Sơ đồ mạng', path: '/monitor/topology' },
      { label: 'Sức khỏe mạng', path: '/monitor/health' },
      { label: 'Cảnh báo', path: '/monitor/alerts', count: 'alerts' },
      { label: 'Sự cố', path: '/monitor/incidents' },
      { label: 'Băng thông', path: '/monitor/bandwidth' },
      { label: 'Luồng lưu lượng', path: '/monitor/flows' },
      { label: 'Nhật ký tập trung', path: '/monitor/syslog' },
      { label: 'Kiểm tra kết nối', path: '/monitor/diagnostics' },
    ],
  },
  {
    label: 'Hạ tầng',
    icon: 'navInfra',
    items: [
      { label: 'Chi nhánh', path: '/network/sites' },
      { label: 'Thiết bị', path: '/network/devices' },
      { label: 'Tiếp nhận thiết bị', path: '/network/onboarding' },
      { label: 'Thiết bị đầu cuối', path: '/network/endpoints' },
      { label: 'Địa chỉ IP', path: '/network/ipam' },
      { label: 'Định tuyến động', path: '/network/routing' },
      { label: 'Máy chủ & dịch vụ', path: '/network/services' },
      { label: 'Quản trị thiết bị', path: '/network/management' },
      { label: 'SDN Controller', path: '/network/controller' },
    ],
  },
  {
    label: 'Intent & chính sách',
    icon: 'navPolicy',
    items: [
      { label: 'Tạo intent', path: '/policy/create' },
      { label: 'Danh sách intent', path: '/policy/intents' },
      { label: 'Phân đoạn LAN/VLAN', path: '/policy/segments' },
      { label: 'Kiểm soát truy cập', path: '/policy/access' },
      { label: 'Bảo mật cổng', path: '/policy/port-security' },
    ],
  },
  {
    label: 'SD-WAN',
    icon: 'navSdwan',
    items: [
      { label: 'Tổng quan SD-WAN', path: '/sdwan/overview' },
      { label: 'Đường WAN', path: '/sdwan/links' },
      { label: 'Chính sách chọn đường', path: '/sdwan/policies' },
      { label: 'Mã hóa IPsec', path: '/sdwan/ipsec' },
      { label: 'QoS đường WAN', path: '/sdwan/qos' },
      { label: 'Sự kiện chuyển đường', path: '/sdwan/events' },
      { label: 'Dự đoán vi phạm SLA', path: '/sdwan/analytics' },
    ],
  },
  {
    label: 'Quản lý thay đổi',
    icon: 'navChanges',
    items: [
      { label: 'Yêu cầu thay đổi', path: '/changes/requests', count: 'approvals' },
      { label: 'Phiên bản cấu hình', path: '/changes/versions' },
      { label: 'Sao lưu cấu hình', path: '/changes/backups' },
      { label: 'Lịch bảo trì', path: '/changes/maintenance' },
    ],
  },
  {
    label: 'Người dùng & nhật ký',
    icon: 'navUsers',
    items: [
      { label: 'Người dùng', path: '/admin/users' },
      { label: 'Vai trò & phân quyền', path: '/admin/roles' },
      { label: 'Nhật ký kiểm toán', path: '/admin/audit' },
      { label: 'Phiên đăng nhập', path: '/admin/sessions' },
    ],
  },
  {
    label: 'Hệ thống',
    icon: 'gear',
    items: [
      { label: 'Cảnh báo & thông báo', path: '/system/notifications' },
      { label: 'Mô hình ngôn ngữ (LLM)', path: '/system/llm' },
      { label: 'Chức năng hệ thống', path: '/system/ai' },
      { label: 'Sao lưu & khôi phục', path: '/system/backup' },
      { label: 'Tùy chỉnh giao diện', path: '/system/branding', role: 'super_admin' },
      { label: 'Mạng mô phỏng', path: '/system/lab' },
    ],
  },
]

const EXTRA_TITLES = {
  '/account/profile': ['Tài khoản', 'Thông tin cá nhân'],
  '/account/security': ['Tài khoản', 'Bảo mật'],
  '/account/appearance': ['Tài khoản', 'Giao diện'],
}

const NETWORK_SCOPED = new Set([
  '/monitor/topology', '/monitor/bandwidth', '/monitor/flows', '/monitor/diagnostics', '/monitor/syslog', '/network/devices', '/network/onboarding', '/network/endpoints',
  '/network/ipam', '/network/routing', '/network/services', '/network/management', '/network/controller', '/policy/create', '/policy/intents', '/policy/segments',
  '/policy/access', '/policy/port-security', '/changes/requests',
  '/changes/versions', '/changes/backups', '/system/lab',
])

// Bỏ dấu / cuối đường dẫn
const clean = (pathname) => (pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname)

// Địa chỉ của một mục menu; search: địa chỉ đang mở (để giữ ?network=)
export function navHref(item, search = '') {
  const net = new URLSearchParams(search).get('network')
  return net && NETWORK_SCOPED.has(item.path) ? `${item.path}?network=${encodeURIComponent(net)}` : item.path
}

// Đường dẫn tới một chức năng xem theo mạng: networkKey = mạng đang xem nếu KHÁC mạng doanh nghiệp mặc định
export function netLink(path, networkKey, extra = {}) {
  const p = new URLSearchParams()
  if (networkKey) p.set('network', networkKey)
  Object.entries(extra).forEach(([k, v]) => v != null && v !== '' && p.set(k, v))
  const q = p.toString()
  return path + (q ? `?${q}` : '')
}

// Mục menu ứng với địa chỉ đang mở -> { group, item } (group = null với mục cấp 1); không thuộc menu -> null
export function findNav(pathname) {
  const path = clean(pathname)
  for (const e of NAV) {
    if (e.items) {
      const item = e.items.find((it) => it.path === path)
      if (item) return { group: e, item }
    } else if (e.path === path) {
      return { group: null, item: e }
    }
  }
  return null
}

// Tiêu đề trang ở thanh trên cùng: { group: tên nhóm hoặc null, label }
export function pageTitle(pathname) {
  const hit = findNav(pathname)
  if (hit) return { group: hit.group?.label ?? null, label: hit.item.label }
  const [group = null, label = ''] = EXTRA_TITLES[clean(pathname)] ?? []
  return { group, label }
}

export const GROUP_HOME = Object.fromEntries(
  NAV.filter((e) => e.items).map((e) => [`/${e.items[0].path.split('/')[1]}`, e.items[0].path]),
)

const LEGACY = {
  '/networks': { def: 'diagram', tabs: { diagram: '/monitor/topology', devices: '/network/devices', ipam: '/network/ipam', backups: '/changes/backups', tools: '/monitor/diagnostics', controller: '/network/controller' } },
  '/intents': { def: 'intents', tabs: { intents: '/policy/intents', segments: '/policy/segments', approvals: '/changes/requests', versions: '/changes/versions' } },
  '/logs': {
    def: 'alerts',
    tabs: {
      alerts: '/monitor/alerts', incidents: '/monitor/incidents', maintenance: '/changes/maintenance',
      audit: '/admin/audit', local: '/admin/audit', sessions: '/admin/sessions', revisions: '/changes/versions',
    },
  },
  '/settings': {
    def: 'home',
    tabs: {
      home: '/account/profile', account: '/account/profile', security: '/account/security',
      appearance: '/account/appearance', users: '/admin/users', roles: '/admin/roles', alerts: '/system/notifications',
      system: '/system/notifications', ai: '/system/llm', aifeatures: '/system/ai', data: '/system/backup',
    },
  },
  '/sdwan': { def: 'overview', tabs: { overview: '/sdwan/overview', links: '/sdwan/links', policies: '/sdwan/policies', events: '/sdwan/events', ml: '/sdwan/analytics' } },
  '/health': '/monitor/health',
  '/sites': '/network/sites',
  '/topology': '/monitor/topology',
  '/device-list': '/network/devices',
  '/deploy': '/system/lab',
  '/controller': '/network/controller',
  '/vlans': '/policy/segments',
  '/configs': '/changes/versions',
  '/alerts': '/monitor/alerts',
  '/users': '/admin/users',
  '/system/users': '/admin/users',
  '/system/roles': '/admin/roles',
  '/reports/sessions': '/admin/sessions',
  '/profile': '/account/profile',
}
export const LEGACY_PATHS = Object.keys(LEGACY)

// Địa chỉ mới của một đường dẫn cũ (pathname + search) -> chuỗi địa chỉ
export function legacyUrl(pathname, search = '') {
  const rule = LEGACY[clean(pathname)]
  const params = new URLSearchParams(search)
  let target = typeof rule === 'string' ? rule : null
  if (rule && typeof rule === 'object') {
    target = rule.tabs[params.get('tab')] ?? rule.tabs[rule.def]
    params.delete('tab')
  }
  if (!target) return '/'
  const [path, query = ''] = target.split('?')
  new URLSearchParams(query).forEach((v, k) => params.set(k, v))
  const q = params.toString()
  return path + (q ? `?${q}` : '')
}
