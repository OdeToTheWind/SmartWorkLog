import React from "react";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { AuthProvider, useAuth } from "./lib/auth";
import { I18nProvider } from "./lib/i18n";
import { ThemeProvider } from "./lib/theme";
import { WorkspaceProvider } from "./lib/workspace";
import Layout from "./components/Layout";
import CriticalBanner from "./components/CriticalBanner";
import BillingBanner from "./components/BillingBanner";
import InstallPwaBanner from "./components/InstallPwaBanner";
import Login from "./pages/Login";
import Dashboard from "./pages/Dashboard";
import Tasks from "./pages/Tasks";
import People from "./pages/People";
import Notifications from "./pages/Notifications";
import Leave from "./pages/Leave";
import AuditLog from "./pages/AuditLog";
import Leaderboard from "./pages/Leaderboard";
import DailyUpdate from "./pages/DailyUpdate";
import History from "./pages/History";
import Jarvis from "./pages/Jarvis";
import WorkLog from "./pages/WorkLog";
import Autopilot from "./pages/Autopilot";
import Workspace from "./pages/Workspace";
import Attendance from "./pages/Attendance";
import Projects from "./pages/Projects";
import Analytics from "./pages/Analytics";
import SsoCallback from "./pages/SsoCallback";
import Perks from "./pages/Perks";
import Roster from "./pages/Roster";
import Payroll from "./pages/Payroll";
import Reviews from "./pages/Reviews";
import Partner from "./pages/Partner";
import AccountDeletion from "./pages/AccountDeletion";
import Landing from "./pages/public/Landing";
import Pricing from "./pages/public/Pricing";
import Legal from "./pages/public/Legal";
import DemoStart from "./pages/public/DemoStart";
import { Toaster } from "./components/ui/sonner";
import "@/App.css";

const Protected = ({ children }) => {
  const { user } = useAuth();
  if (!user) return <Navigate to="/login" replace />;
  return (
    <Layout>
      <BillingBanner />
      <CriticalBanner user={user} />
      {children}
      <InstallPwaBanner />
    </Layout>
  );
};

const Home = () => {
  const { user } = useAuth();
  return user ? <Protected><Dashboard /></Protected> : <Landing />;
};

function App() {
  return (
    <ThemeProvider>
      <I18nProvider>
        <AuthProvider>
          <WorkspaceProvider>
          <BrowserRouter>
            <Toaster position="top-right" richColors />
            <Routes>
              <Route path="/login" element={<Login />} />
              <Route path="/sso" element={<SsoCallback />} />
              <Route path="/" element={<Home />} />
              <Route path="/welcome" element={<Landing />} />
              <Route path="/pricing" element={<Pricing />} />
              <Route path="/legal/:doc" element={<Legal />} />
              <Route path="/account-deletion" element={<AccountDeletion />} />
              <Route path="/demo" element={<DemoStart />} />
              <Route path="/tasks" element={<Protected><Tasks /></Protected>} />
              <Route path="/people" element={<Protected><People /></Protected>} />
              <Route path="/notifications" element={<Protected><Notifications /></Protected>} />
              <Route path="/leave" element={<Protected><Leave /></Protected>} />
              <Route path="/audit" element={<Protected><AuditLog /></Protected>} />
              <Route path="/leaderboard" element={<Protected><Leaderboard /></Protected>} />
              <Route path="/daily-update" element={<Protected><DailyUpdate /></Protected>} />
              <Route path="/history" element={<Protected><History /></Protected>} />
              <Route path="/jarvis" element={<Protected><Jarvis /></Protected>} />
              <Route path="/worklog" element={<Protected><WorkLog /></Protected>} />
              <Route path="/autopilot" element={<Protected><Autopilot /></Protected>} />
              <Route path="/workspace" element={<Protected><Workspace /></Protected>} />
              <Route path="/attendance" element={<Protected><Attendance /></Protected>} />
              <Route path="/projects" element={<Protected><Projects /></Protected>} />
              <Route path="/analytics" element={<Protected><Analytics /></Protected>} />
              <Route path="/perks" element={<Protected><Perks /></Protected>} />
              <Route path="/roster" element={<Protected><Roster /></Protected>} />
              <Route path="/payroll" element={<Protected><Payroll /></Protected>} />
              <Route path="/reviews" element={<Protected><Reviews /></Protected>} />
              <Route path="/partner" element={<Protected><Partner /></Protected>} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </BrowserRouter>
          </WorkspaceProvider>
        </AuthProvider>
      </I18nProvider>
    </ThemeProvider>
  );
}

export default App;
