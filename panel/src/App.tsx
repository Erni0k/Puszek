import { Navigate, Route, Routes } from "react-router";
import { RequireLevel } from "./components/RequireLevel";
import { Layout } from "./components/Layout";
import { LoginPage } from "./pages/LoginPage";
import { NoAccessPage } from "./pages/NoAccessPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PANEL_ROUTES } from "./routes";

const START_PAGE = `/${PANEL_ROUTES[0]?.path ?? ""}`;

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/no-access" element={<NoAccessPage />} />
      <Route element={<Layout />}>
        <Route index element={<Navigate to={START_PAGE} replace />} />
        {PANEL_ROUTES.map(({ path, level, Page }) => (
          <Route
            key={path}
            path={path}
            element={
              <RequireLevel level={level}>
                <Page />
              </RequireLevel>
            }
          />
        ))}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
