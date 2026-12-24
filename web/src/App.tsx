import { ThemeSwitcher } from "./theme/ThemeSwitcher";

export default function App() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-stack p-page">
      <h1 className="text-title font-semibold tracking-tight">finWorkHorse</h1>
      <p className="max-w-md text-center text-ink-muted">
        Nothing to show yet. Sign-in and the portfolio pages arrive in later sprints.
      </p>
      <ThemeSwitcher />
    </main>
  );
}
