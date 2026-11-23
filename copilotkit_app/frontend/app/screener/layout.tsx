"use client";

import { useMemo } from "react";
import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import { HttpAgent } from "@ag-ui/client";
import "@copilotkit/react-core/v2/styles.css";
import { VisualizationToolV2 } from "@/components/VisualizationToolV2";
import { BACKEND_URL } from "@/lib/screener";

/**
 * The Screener runs CopilotKit v2 so it can use the prebuilt `CopilotPopup`
 * and `useAgentContext`. v2 has its own provider and is a separate stack
 * from the v1 `CopilotKit` in components/Providers.tsx that the main chat
 * and trace panel use — scoping it to this route keeps the two apart.
 *
 * `selfManagedAgents` points an AG-UI `HttpAgent` straight at Test_backend,
 * so this route does not go through the Next.js /api/copilotkit proxy.
 */
export default function ScreenerLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const agents = useMemo(
    () => ({ deep_agent: new HttpAgent({ url: `${BACKEND_URL}/` }) }),
    []
  );

  return (
    <CopilotKitProvider selfManagedAgents={agents}>
      <VisualizationToolV2 />
      {children}
    </CopilotKitProvider>
  );
}
