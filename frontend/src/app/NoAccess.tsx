import type { ReactNode } from "react";
import { useSession } from "./session";

// Shown to people who aren't signed in, or who are signed in but have no role yet.
export function NoAccess() {
  const { me, meError, devUsers } = useSession();
  const dev = me?.auth_mode === "dev";
  let text: ReactNode;
  if (!me?.email) {
    text = !dev ? (meError ?? "You're not signed in.")
      : devUsers.length ? <>Open the account menu at the top right (the button with your name) and pick who you are. These are the people an admin has added.</>
      : <>Nobody has been added yet. Put your email in <b>ADMIN_EMAILS</b> in the backend's .env file, restart it, then pick yourself from the account menu at the top right.</>;
  } else {
    text = <><b>{me.email}</b> hasn't been given a role yet. Ask an admin to add you under Admin portal, User management.</>;
  }
  return (
    <div className="card mx-auto mt-10 max-w-xl px-7 py-9 text-center">
      <h1 className="m-0 text-xl font-semibold">You can't see anything yet</h1>
      <p className="hint mt-2 mb-0 text-sm leading-relaxed">{text}</p>
    </div>
  );
}
