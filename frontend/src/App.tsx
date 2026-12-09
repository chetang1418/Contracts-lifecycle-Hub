import { useCallback, useEffect, useMemo, useState } from "react";
import { BrowserRouter, Navigate, NavLink, Route, Routes } from "react-router-dom";
import { ApiProvider } from "./api/ApiContext";
import { createApi, localTokenStore } from "./api/client";
import type { User } from "./api/types";
import { ChatAssistant } from "./components/ChatAssistant";
import { humanize } from "./lib/format";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { ContractDetailPage } from "./pages/ContractDetailPage";
import { ContractListPage } from "./pages/ContractListPage";
import { DashboardPage } from "./pages/DashboardPage";
import { LoginPage } from "./pages/LoginPage";
import { NewContractPage } from "./pages/NewContractPage";
import { SowImportPage } from "./pages/SowImportPage";

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(true);

  const api = useMemo(
    () =>
      createApi({
        // Empty in dev (Vite proxy) and when the API is served on the same origin.
        baseUrl: import.meta.env.VITE_API_URL ?? "",
        tokens: localTokenStore(),
        onUnauthorized: () => setUser(null),
      }),
    [],
  );

  useEffect(() => {
    if (!api.tokens.get()) {
      setChecking(false);
      return;
    }
    api.me().then(setUser).catch(() => setUser(null)).finally(() => setChecking(false));
  }, [api]);

  const login = useCallback(
    async (email: string, password: string) => {
      await api.login(email, password);
      setUser(await api.me());
    },
    [api],
  );

  const logout = () => {
    api.logout();
    setUser(null);
  };

  if (checking) return null;
  if (!user) return <LoginPage onLogin={login} />;

  return (
    <ApiProvider api={api}>
      <BrowserRouter>
        <header className="topbar">
          <span className="brand">CLM</span>
          <nav>
            <NavLink to="/" end>Dashboard</NavLink>
            <NavLink to="/contracts">Contracts</NavLink>
            <NavLink to="/approvals">Approvals</NavLink>
          </nav>
          <span className="user">
            {user.full_name} <span className="muted">({humanize(user.role)})</span>
            <button className="link" onClick={logout}>Sign out</button>
          </span>
        </header>
        <main>
          <Routes>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/contracts" element={<ContractListPage />} />
            <Route path="/contracts/new" element={<NewContractPage />} />
            <Route path="/contracts/import-sow" element={<SowImportPage />} />
            <Route path="/contracts/:id" element={<ContractDetailPage user={user} />} />
            <Route path="/approvals" element={<ApprovalsPage />} />
            <Route path="*" element={<Navigate to="/" />} />
          </Routes>
        </main>
        <ChatAssistant user={user} />
      </BrowserRouter>
    </ApiProvider>
  );
}
