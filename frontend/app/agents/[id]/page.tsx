import AgentDetail from "./AgentDetail";

// The id is only known per request and all data loads client-side after the auth check,
// so there's no static shell to prerender — let this route block instead.
export const instant = false;

// Server Component: reads the agent id from the route and hands it to the client UI.
export default async function AgentDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AgentDetail agentId={id} />;
}
