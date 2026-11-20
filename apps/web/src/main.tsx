import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { ChatPage } from "./pages/chat";
import { CommandsPage } from "./pages/commands";
import { KnowledgePage } from "./pages/knowledge";
import { MemoryPage } from "./pages/memory";
import { ManualPage } from "./pages/manual";
import { ApiDocsPage } from "./pages/apiDocs";
import { TasksPage } from "./pages/placeholders";
import { ToolsPage } from "./pages/tools";
import { TracePage } from "./pages/trace";
import { RulesPage } from "./pages/rules";
import { SidebarResizer } from "./components/SidebarResizer";
import { SessionSidebar } from "./pages/sessions";
import { LayoutProvider } from "./ui/layout";
import "./styles.css";

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});

function App() {
  return (
    <LayoutProvider>
      <div className="app">
        <SessionSidebar />
        <SidebarResizer />
        <main className="main">
          <Routes>
            <Route path="/chat/:sessionId" element={<ChatPage />} />
            <Route path="/rules" element={<RulesPage />} />
            <Route path="/commands" element={<CommandsPage />} />
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/knowledge" element={<KnowledgePage />} />
            <Route path="/memory" element={<MemoryPage />} />
            <Route path="/tools" element={<ToolsPage />} />
            <Route path="/manual/*" element={<ManualPage />} />
            <Route path="/api-docs" element={<ApiDocsPage />} />
            <Route path="/trace" element={<TracePage />} />
            <Route path="*" element={<Navigate to="/chat/new" replace />} />
          </Routes>
        </main>
      </div>
    </LayoutProvider>
  );
}

createRoot(document.getElementById("root") as HTMLElement).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
