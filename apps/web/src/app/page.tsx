import { CommandCenter } from "@/components/CommandCenter";
import type { HomeCommandCenterData } from "@/lib/api/types";

export const dynamic = "force-dynamic";

async function loadInitialLiveHome(): Promise<HomeCommandCenterData | null> {
  if (process.env.NEXT_PUBLIC_DATA_MODE !== "live") {
    return null;
  }
  const upstream = (
    process.env.API_UPSTREAM_URL ??
    process.env.NEXT_PUBLIC_API_BASE_URL ??
    "http://127.0.0.1:8000"
  ).replace(/\/+$/, "");
  const token = (
    process.env.CONTENTOS_API_TOKEN ??
    process.env.LABEL_TOKEN ??
    process.env.NEXT_PUBLIC_API_TOKEN ??
    ""
  ).trim();
  try {
    const resp = await fetch(`${upstream}/api/v1/home`, {
      headers: {
        Accept: "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      cache: "no-store",
    });
    if (!resp.ok) return null;
    return (await resp.json()) as HomeCommandCenterData;
  } catch {
    return null;
  }
}

export default async function HomePage() {
  const initialData = await loadInitialLiveHome();
  return <CommandCenter initialData={initialData} />;
}
