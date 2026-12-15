import { useEffect, useState } from "react";

/** Phones: below 640 px. Keep in step with the `@media (max-width: 639.98px)` rules of the stylesheets. */
export const PHONE_QUERY = "(max-width: 639.98px)";

const read = () => (typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(PHONE_QUERY).matches : false);

/** True on a phone-width screen; follows rotation and window resizing. False where matchMedia does not exist (SSR, jsdom). */
export default function useIsPhone() {
  const [phone, setPhone] = useState(read);
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return undefined;
    const mq = window.matchMedia(PHONE_QUERY);
    const on = () => setPhone(mq.matches);
    on();
    if (mq.addEventListener) { mq.addEventListener("change", on); return () => mq.removeEventListener("change", on); }
    mq.addListener?.(on);
    return () => mq.removeListener?.(on);
  }, []);
  return phone;
}
