"use client";

import { useRouter } from "next/navigation";
import { logout } from "@/lib/api";
import { buttonClass } from "./ui";

export function SignOutButton() {
  const router = useRouter();
  return (
    <button
      type="button"
      className={buttonClass("secondary")}
      onClick={async () => {
        await logout();
        router.replace("/login");
        router.refresh();
      }}
    >
      Sign out
    </button>
  );
}
