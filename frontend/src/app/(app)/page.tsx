import { NewRunForm } from "@/components/new-run-form";
import { AdminOnly } from "@/components/role-context";
import { RunList } from "@/components/run-list";
import { SpendPanel } from "@/components/spend-panel";

export default function DashboardPage() {
  return (
    <>
      <h1 className="mb-6 font-display text-2xl font-medium tracking-tight sm:text-3xl">Research runs</h1>
      <div className="grid gap-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="space-y-6">
          <NewRunForm />
          <AdminOnly>
            <SpendPanel />
          </AdminOnly>
        </div>
        <RunList />
      </div>
    </>
  );
}
