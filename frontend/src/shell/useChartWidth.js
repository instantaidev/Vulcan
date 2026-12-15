import { useEffect, useRef, useState } from "react";
import useIsPhone from "./useIsPhone.js";

/**
 * Width for an SVG chart. On desktop it is `fallback` (the design's width, unchanged). On a phone it is the width of the
 * chart's container, so the chart is drawn at its true size: text stays 10 px or more and bars use the whole card.
 * Returns [ref, width, phone]; put `ref` on the chart's wrapper.
 */
export default function useChartWidth(fallback) {
  const phone = useIsPhone();
  const ref = useRef(null);
  const [measured, setMeasured] = useState(0);
  useEffect(() => {
    if (!phone || !ref.current || typeof ResizeObserver === "undefined") return undefined;
    const el = ref.current;
    const read = () => setMeasured(Math.round(el.getBoundingClientRect().width));
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, [phone]);
  return [ref, phone && measured >= 240 ? measured : fallback, phone];
}

/** With `slot` px per label, how many labels to skip so they do not overlap: 1 draws every label, 2 every second one. */
export const labelEvery = (slot, labelWidth = 36) => Math.max(1, Math.ceil(labelWidth / Math.max(slot, 1)));
