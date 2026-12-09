import { useEffect, useState } from "react";
import { MOCK_MODE } from "./api.ts";
import { signOut, useSession } from "./auth.ts";
import { AdminTemplates } from "./screens/AdminTemplates.tsx";
import { ProdAdmin } from "./screens/ProdAdmin.tsx";
import { adminPageEnabled } from "./adminApi.ts";
import { AuthScreen } from "./screens/AuthScreen.tsx";
import { CreateScreen } from "./screens/CreateScreen.tsx";
import { GalleryScreen } from "./screens/GalleryScreen.tsx";
import { HistoryScreen } from "./screens/HistoryScreen.tsx";
import { JobScreen } from "./screens/JobScreen.tsx";

/** A tiny hash router: #/ gallery, #/create/<template id>, #/job/<job id>, #/history. */
function useRoute(): string[] {
  const read = () => (location.hash.replace(/^#\/?/, "") || "").split("/").filter(Boolean).map(decodeURIComponent);
  const [route, setRoute] = useState(read);
  useEffect(() => { const f = () => setRoute(read()); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return route;
}
export const go = (path: string) => { location.hash = path; };

export function App() {
  const session = useSession();
  const route = useRoute();
  if (!session) return <AuthScreen />;
  const [page, id] = route;
  const prodAdmin = adminPageEnabled(import.meta.env as { VITE_ADMIN_PAGE?: string });
  return (
    <>
      <header className="bar">
        <a className="brand" href="#/">Mytrend<span>AI</span></a>
        <nav>
          <a href="#/" aria-current={!page ? "page" : undefined}>Templates</a>
          <a href="#/history" aria-current={page === "history" ? "page" : undefined}>My videos</a>
          {import.meta.env.DEV && <a href="#/admin" aria-current={page === "admin" ? "page" : undefined}>Admin (dev)</a>}
          {prodAdmin && <a href="#/prod-admin" aria-current={page === "prod-admin" ? "page" : undefined}>Template admin</a>}
        </nav>
        <span className="who">{session.email}</span>
        <button className="link" onClick={signOut}>Sign out</button>
      </header>
      <main>
        {page === "create" && id ? <CreateScreen key={id} templateId={id} />
          : page === "job" && id ? <JobScreen key={id} jobId={id} />
          : page === "history" ? <HistoryScreen />
          : prodAdmin && page === "prod-admin" ? <ProdAdmin />
          : import.meta.env.DEV && page === "admin" ? <AdminTemplates />
          : <GalleryScreen />}
      </main>
      <footer className="foot">
        {MOCK_MODE ? "Development build: videos are simulated and every result is the same sample clip. " : "Videos are created with AI from the photos you provide. "}
        You must be 18 or older, and every photo must show a person who confirmed that.
      </footer>
    </>
  );
}
