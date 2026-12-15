import { Navigate, Route, Routes, useLocation, useSearchParams } from "react-router-dom";
import { AgentRegistryProvider } from "./agent/AgentRegistry.jsx";
import { AuthProvider, RequirePersona, useAuth, usePersona } from "./auth/AuthContext.jsx";
import DemoLoginPage from "./auth/DemoLoginPage.jsx";
import { safeReturnTo } from "./auth/returnTo.js";
import ForgotPasswordScreen from "./auth/screens/ForgotPasswordScreen.jsx";
import LoginScreen from "./auth/screens/LoginScreen.jsx";
import NewPasswordScreen from "./auth/screens/NewPasswordScreen.jsx";
import OtpScreen from "./auth/screens/OtpScreen.jsx";
import PasswordUpdatedScreen from "./auth/screens/PasswordUpdatedScreen.jsx";
import { ResetFlowProvider } from "./auth/useResetFlow.js";
import EmployeeShell from "./employee/EmployeeShell.jsx";
import ManagementShell, { isManagementPortal } from "./management/ManagementShell.jsx";
import CustomerDelaysPage from "./management/pages/DelaysByCustomerPage.jsx";
import ManagementSettings from "./management/pages/ManagementSettings.jsx";
import UsersDepartmentsPage from "./management/pages/UsersDepartmentsPage.jsx";
import SalesOverviewPage from "./management/pages/SalesOverviewPage.jsx";
import FrozenPlanPage from "./management/pages/FrozenPlanPage.jsx";
import EmpDelayReportPage from "./employee/pages/DelayReportPage.jsx";
import EmpOpeningSheetPage from "./employee/pages/OpeningSheetPage.jsx";
import EmpPlanningWeekPage from "./employee/pages/PlanningWeekPage.jsx";
import EmpSettingsPage from "./employee/pages/SettingsPage.jsx";
import VulcanShell from "./shell/VulcanShell.jsx";
import DelaysPage from "./planning/pages/DelaysPage.jsx";
import SalesPlanPage from "./planning/pages/SalesPlanPage.jsx";
import { BillingDocuments, RevenueOverview } from "./views/FinanceViews.jsx";
import { ProductionOrders, ProductionOverview } from "./views/ProductionViews.jsx";
import { SalesCustomers, SalesOrders, SalesOverview } from "./views/SalesViews.jsx";

/** Sales Summary for a management user (its old management version is removed, 10 Dec 2026): go to their home page, or
 * their first other page when the home is this one (an older role setting), never back here. */
function ToHome() {
  const { profile } = usePersona();
  const here = "/planning/sales-summary";
  const other = (profile?.views ?? []).map((v) => v.path).find((p) => p && p !== here);
  const to = profile?.home && profile.home !== here ? profile.home : other || "/planning/sales-overview";
  return <Navigate to={to} replace />;
}

/** One route, two designs: the Employee page for audience `employee`, the other for management. */
function forAudience(Management, Employee) {
  return function AudiencePage() {
    const { profile } = usePersona();
    return profile?.audience === "employee" ? <Employee /> : <Management />;
  };
}

/** The Reports page is gone from management (change management-layout-v2-and-user-admin): an old link opens Sales Overview. */
function ReportsRedirect() {
  const { profile } = usePersona();
  const { search } = useLocation();
  return <Navigate to={`${profile?.home || "/login"}${search}`} replace />;
}

/** The shell follows the audience: the Employee portal's own shell; the Management portal for management personas whose
 * views are the management pages (Sales Overview, Delays by Customer, Settings); else the VULCAN shell. */
function ShellByAudience() {
  const { profile } = usePersona();
  if (profile?.audience === "employee") return <EmployeeShell />;
  return isManagementPortal(profile) ? <ManagementShell /> : <VulcanShell />;
}

// Every possible route. AppShell redirects a persona away from routes it is not allowed to open.
const ROUTES = [
  ["/sales/overview", SalesOverview], ["/sales/orders", SalesOrders], ["/sales/customers", SalesCustomers],
  ["/finance/revenue", RevenueOverview], ["/finance/billing", BillingDocuments],
  ["/production/overview", ProductionOverview], ["/production/orders", ProductionOrders],
  // planning pages; paths come from the persona catalog (backend/app/personas_catalog.py). Sales Overview, Customer delays and
  // Sales Overview and Customer delays are the Management portal's pages (src/management); Reports redirects there
  // the three planning sheets have a second design for employee users (src/employee); management keeps the first
  // Sales Summary exists only in the Employee design (10 Dec 2026: the old management version, with the old efficiency rule,
  // is removed); a management user who lands here goes to their home page
  ["/planning/sales-summary", forAudience(ToHome, EmpOpeningSheetPage)], ["/planning/sales-overview", SalesOverviewPage],
  ["/planning/sales-overview/frozen-plan", FrozenPlanPage],
  ["/planning/sales-plan", forAudience(SalesPlanPage, EmpPlanningWeekPage)],
  ["/planning/delays", forAudience(DelaysPage, EmpDelayReportPage)], ["/planning/customer-delays", CustomerDelaysPage], ["/planning/reports", ReportsRedirect],
  ["/settings", forAudience(ManagementSettings, EmpSettingsPage)], ["/settings/users", UsersDepartmentsPage],
];

function Fallback() {
  const { profile } = usePersona();
  return <Navigate to={profile?.home || "/login"} replace />;
}

/** /login: the new screen in local mode, the old persona picker in demo mode. */
function LoginRoute() {
  const { ready, authMode, authenticated, profile, configError, retryConfig } = useAuth();
  const [params] = useSearchParams();
  if (configError) {
    return <div className="center-note" role="alert">Could not reach the backend. <button className="ghost" onClick={retryConfig}>Try again</button></div>;
  }
  if (!ready) return <div className="center-note">Loading…</div>;
  if (authMode === "demo") return <DemoLoginPage />;
  if (authenticated && profile) return <Navigate to={safeReturnTo(params.get("returnTo")) || profile.home} replace />;
  return <LoginScreen />;
}

/** The reset screens exist only with real login. */
function LocalOnly({ children }) {
  const { ready, authMode } = useAuth();
  if (!ready) return <div className="center-note">Loading…</div>;
  return authMode === "local" ? children : <Navigate to="/login" replace />;
}

export default function App() {
  return (
    <AuthProvider>
      <ResetFlowProvider>
        <AgentRegistryProvider>
          <Routes>
            <Route path="/login" element={<LoginRoute />} />
            <Route path="/forgot-password" element={<LocalOnly><ForgotPasswordScreen /></LocalOnly>} />
            <Route path="/forgot-password/verify" element={<LocalOnly><OtpScreen /></LocalOnly>} />
            <Route path="/reset-password" element={<LocalOnly><NewPasswordScreen /></LocalOnly>} />
            <Route path="/password-updated" element={<LocalOnly><PasswordUpdatedScreen /></LocalOnly>} />
            <Route element={<RequirePersona><ShellByAudience /></RequirePersona>}>
              {ROUTES.map(([path, View]) => <Route key={path} path={path} element={<View />} />)}
              <Route path="*" element={<Fallback />} />
            </Route>
          </Routes>
        </AgentRegistryProvider>
      </ResetFlowProvider>
    </AuthProvider>
  );
}
