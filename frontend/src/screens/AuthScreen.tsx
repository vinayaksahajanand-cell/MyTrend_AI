import { useState } from "react";
import { signIn, signUp } from "../auth.ts";

export function AuthScreen() {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [adult, setAdult] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null); setBusy(true);
    try { mode === "register" ? await signUp(email, password, adult) : await signIn(email, password); }
    catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }
  return (
    <div className="auth">
      <h1>Mytrend<span>AI</span></h1>
      <p className="muted">Put yourself into trending videos.</p>
      <form onSubmit={submit} className="card">
        <h2>{mode === "login" ? "Sign in" : "Create your account"}</h2>
        <label>Email<input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Password<input type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} required minLength={mode === "register" ? 8 : 1} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        {mode === "register" && (
          <label className="check"><input type="checkbox" checked={adult} onChange={(e) => setAdult(e.target.checked)} /> I am 18 or older. Mytrend AI is for adults only.</label>
        )}
        {error && <p role="alert" className="error">{error}</p>}
        <button className="primary" disabled={busy || (mode === "register" && !adult)}>{busy ? "Please wait..." : mode === "login" ? "Sign in" : "Create account"}</button>
        <button type="button" className="link" onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(null); }}>
          {mode === "login" ? "New here? Create an account" : "I already have an account"}
        </button>
      </form>
      <p className="muted small">Development build: accounts exist only on this computer.</p>
    </div>
  );
}
