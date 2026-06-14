import { Dashboard } from "../components/dashboard";
import { DataErrorState } from "../components/states";
import { loadDashboardData } from "../lib/dashboard-data";

export const dynamic = "force-dynamic";

export default async function DashboardPage() {
  try {
    const data = await loadDashboardData();
    return <Dashboard data={data} />;
  } catch (error) {
    const message =
      error instanceof Error ? error.message : "알 수 없는 조회 오류입니다.";
    return <DataErrorState message={message} />;
  }
}
