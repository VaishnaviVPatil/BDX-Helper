import Workbench from "@/components/Workbench";

export default function Home() {
  return (
    <main className="mx-auto w-full max-w-6xl px-6 py-10">
      <header className="mb-8">
        <h1 className="text-2xl font-semibold tracking-tight">BDX Copilot</h1>
        <p className="mt-1 text-sm text-stone-600">
          Upload a bordereau. Columns are matched to the standard schema, every row is checked against the critical
          data element rules, and you get a plain-English list of what to fix. Claude AI is optional.
        </p>
      </header>
      <Workbench />
    </main>
  );
}
