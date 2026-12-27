import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import ProtectedRoute from './auth/ProtectedRoute'
import { useAuth } from './auth/useAuth'
import { GROUP_HOME, LEGACY_PATHS, legacyUrl } from './config/site'
import AppLayout from './layouts/AppLayout'
import AppearancePage from './pages/account/appearance/AppearancePage'
import ProfilePage from './pages/account/profile/ProfilePage'
import SecurityPage from './pages/account/security/SecurityPage'
import AuditPage from './pages/admin/audit/AuditPage'
import RolesPage from './pages/admin/roles/RolesPage'
import SessionsPage from './pages/admin/sessions/SessionsPage'
import UsersPage from './pages/admin/users/UsersPage'
import BackupsPage from './pages/changes/backups/BackupsPage'
import MaintenancePage from './pages/changes/maintenance/MaintenancePage'
import RequestsPage from './pages/changes/requests/RequestsPage'
import VersionsPage from './pages/changes/versions/VersionsPage'
import DashboardPage from './pages/dashboard/DashboardPage'
import LoginPage from './pages/login/LoginPage'
import AlertsPage from './pages/monitor/alerts/AlertsPage'
import DiagnosticsPage from './pages/monitor/diagnostics/DiagnosticsPage'
import BandwidthPage from './pages/monitor/bandwidth/BandwidthPage'
import FlowsPage from './pages/monitor/flows/FlowsPage'
import HealthPage from './pages/monitor/health/HealthPage'
import IncidentsPage from './pages/monitor/incidents/IncidentsPage'
import SyslogPage from './pages/monitor/syslog/SyslogPage'
import TopologyPage from './pages/monitor/topology/TopologyPage'
import ControllerPage from './pages/network/controller/ControllerPage'
import DevicesPage from './pages/network/devices/DevicesPage'
import OnboardingPage from './pages/network/onboarding/OnboardingPage'
import EndpointsPage from './pages/network/endpoints/EndpointsPage'
import IpamPage from './pages/network/ipam/IpamPage'
import ManagementPage from './pages/network/management/ManagementPage'
import RoutingPage from './pages/network/routing/RoutingPage'
import ServicesPage from './pages/network/services/ServicesPage'
import SitesPage from './pages/network/sites/SitesPage'
import NotFoundPage from './pages/not-found/NotFoundPage'
import AccessPage from './pages/policy/access/AccessPage'
import CreateIntentPage from './pages/policy/create/CreateIntentPage'
import IntentsPage from './pages/policy/intents/IntentsPage'
import PortSecurityPage from './pages/policy/port-security/PortSecurityPage'
import SegmentsPage from './pages/policy/segments/SegmentsPage'
import SdwanPage from './pages/sdwan/SdwanPage'
import AiFeaturesPage from './pages/system/ai/AiFeaturesPage'
import BackupRestorePage from './pages/system/backup/BackupRestorePage'
import BrandingPage from './pages/system/branding/BrandingPage'
import LabPage from './pages/system/lab/LabPage'
import LlmPage from './pages/system/llm/LlmPage'
import NotificationsPage from './pages/system/notifications/NotificationsPage'

const PAGES = [
  ['monitor/health', HealthPage],
  ['monitor/topology', TopologyPage],
  ['monitor/alerts', AlertsPage],
  ['monitor/incidents', IncidentsPage],
  ['monitor/bandwidth', BandwidthPage],
  ['monitor/flows', FlowsPage],
  ['monitor/diagnostics', DiagnosticsPage],
  ['monitor/syslog', SyslogPage],
  ['network/sites', SitesPage],
  ['network/devices', DevicesPage],
  ['network/onboarding', OnboardingPage],
  ['network/endpoints', EndpointsPage],
  ['network/ipam', IpamPage],
  ['network/routing', RoutingPage],
  ['network/services', ServicesPage],
  ['network/management', ManagementPage],
  ['network/controller', ControllerPage],
  ['policy/create', CreateIntentPage],
  ['policy/intents', IntentsPage],
  ['policy/segments', SegmentsPage],
  ['policy/access', AccessPage],
  ['policy/port-security', PortSecurityPage],
  ['sdwan/:view', SdwanPage],
  ['changes/requests', RequestsPage],
  ['changes/versions', VersionsPage],
  ['changes/backups', BackupsPage],
  ['changes/maintenance', MaintenancePage],
  ['admin/users', UsersPage],
  ['admin/roles', RolesPage],
  ['admin/audit', AuditPage],
  ['admin/sessions', SessionsPage],
  ['system/notifications', NotificationsPage],
  ['system/llm', LlmPage],
  ['system/ai', AiFeaturesPage],
  ['system/backup', BackupRestorePage],
  ['system/branding', BrandingPage],
  ['system/lab', LabPage],
  ['account/profile', ProfilePage],
  ['account/security', SecurityPage],
  ['account/appearance', AppearancePage],
]

// Chuyển đường dẫn cũ sang đường dẫn mới, giữ các tham số khác.
function Legacy() {
  const { pathname, search } = useLocation()
  return <Navigate to={legacyUrl(pathname, search)} replace />
}

// Mở một nhóm menu thì sang chức năng đầu tiên của nhóm.
function GroupHome({ to }) {
  const { search } = useLocation()
  return <Navigate to={to + search} replace />
}

// Bảng định tuyến: mỗi chức năng trong menu là một trang riêng.
export default function App() {
  const { user } = useAuth()

  return (
    <Routes>
      <Route path="/login" element={user ? <Navigate to="/" replace /> : <LoginPage />} />
      <Route element={<ProtectedRoute />}>
        <Route element={<AppLayout />}>
          <Route index element={<DashboardPage />} />
          {PAGES.map(([path, Page]) => <Route key={path} path={path} element={<Page />} />)}
          <Route path="account" element={<GroupHome to="/account/profile" />} />
          <Route path="account/*" element={<Navigate to="/account/profile" replace />} />
          <Route path="reports/*" element={<GroupHome to="/admin/audit" />} />
          <Route path="system/*" element={<Navigate to="/system/notifications" replace />} />
          {Object.entries(GROUP_HOME)
            .filter(([p]) => !LEGACY_PATHS.includes(p))
            .map(([p, to]) => <Route key={p} path={p.slice(1)} element={<GroupHome to={to} />} />)}
          {LEGACY_PATHS.map((p) => <Route key={p} path={p.slice(1)} element={<Legacy />} />)}
        </Route>
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
