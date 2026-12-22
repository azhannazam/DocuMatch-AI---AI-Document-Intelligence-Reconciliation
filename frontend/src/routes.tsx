import { Navigate, type RouteObject } from "react-router";
import { AppShell } from "./components/AppShell";
import { RequireAuth } from "./components/RequireAuth";
import { BatchOverviewPage } from "./pages/batch-overview/BatchOverviewPage";
import { BatchesPage } from "./pages/batches/BatchesPage";
import { DataPage } from "./pages/data/DataPage";
import { ExceptionPage } from "./pages/exceptions/ExceptionPage";
import { ExceptionsPage } from "./pages/exceptions/ExceptionsPage";
import { MatchByHandPage } from "./pages/match/MatchByHandPage";
import { DocumentsPage } from "./pages/documents/DocumentsPage";
import { LoginPage } from "./pages/login/LoginPage";
import { MappingPage } from "./pages/mapping/MappingPage";
import { CrashPage } from "./pages/not-found/CrashPage";
import { NotFoundPage } from "./pages/not-found/NotFoundPage";
import { ReconciliationPage } from "./pages/reconciliation/ReconciliationPage";
import { ReviewPage } from "./pages/review/ReviewPage";
import { SettingsPage } from "./pages/settings/SettingsPage";
import { SetupPage } from "./pages/setup/SetupPage";
import { UploadPage } from "./pages/upload/UploadPage";

export const routes: RouteObject[] = [
  {
    errorElement: <CrashPage />,
    children: [
      { path: "/setup", element: <SetupPage /> },
      { path: "/login", element: <LoginPage /> },
      {
        element: <RequireAuth />,
        children: [
          {
            element: <AppShell />,
            children: [
              { index: true, element: <Navigate to="/batches" replace /> },
              { path: "batches", element: <BatchesPage /> },
              { path: "batches/:id", element: <BatchOverviewPage /> },
              { path: "batches/:id/upload", element: <UploadPage /> },
              { path: "batches/:id/documents", element: <DocumentsPage /> },
              { path: "batches/:id/data", element: <DataPage /> },
              { path: "batches/:id/reconciliation", element: <ReconciliationPage /> },
              { path: "batches/:id/match/new", element: <MatchByHandPage /> },
              { path: "batches/:id/exceptions", element: <ExceptionsPage /> },
              { path: "exceptions/:id", element: <ExceptionPage /> },
              { path: "documents/:id", element: <ReviewPage /> },
              { path: "documents/:id/mapping", element: <MappingPage /> },
              { path: "settings", element: <SettingsPage /> },
              { path: "*", element: <NotFoundPage /> },
            ],
          },
        ],
      },
    ],
  },
];
