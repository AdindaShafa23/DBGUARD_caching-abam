import { Navigate, Route, Routes } from 'react-router-dom';
import AppLayout from './layouts/AppLayout';
import Alerts from './pages/Alerts';
import Monitoring from './pages/Monitoring';
import Overview from './pages/Overview';
import PerformanceTesting from './pages/PerformanceTesting';
import QueryAnalyzer from './pages/QueryAnalyzer';
import Reports from './pages/Reports';
import Settings from './pages/Settings';
import SimulationLab from './pages/SimulationLab';

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<Navigate to="/dashboard" replace />} />
        <Route path="/dashboard" element={<Overview />} />
        <Route path="/simulation" element={<SimulationLab />} />
        <Route path="/monitoring" element={<Monitoring />} />
        <Route path="/query-analyzer" element={<QueryAnalyzer />} />
        <Route path="/performance-testing" element={<PerformanceTesting />} />
        <Route path="/alerts" element={<Alerts />} />
        <Route path="/reports" element={<Reports />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="*" element={<div className="py-20 text-center text-muted">Page not found</div>} />
      </Route>
    </Routes>
  );
}
