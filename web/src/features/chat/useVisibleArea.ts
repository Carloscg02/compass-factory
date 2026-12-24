import { useEffect, useState, type CSSProperties } from "react";

/**
 * Size of what the keyboard leaves free, as CSS variables. iOS does not shrink the page when the
 * keyboard opens, only the visual viewport.
 */
export function useVisibleArea(): CSSProperties {
  const [area, setArea] = useState<{ height: number; top: number } | null>(null);
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const update = () => {
      // Pinch zoom also shrinks it; that must not move the layout.
      if (viewport.scale > 1.01) return;
      setArea({
        height: Math.round(viewport.height),
        top: Math.max(0, Math.round(viewport.offsetTop)),
      });
    };
    update();
    viewport.addEventListener("resize", update);
    viewport.addEventListener("scroll", update);
    return () => {
      viewport.removeEventListener("resize", update);
      viewport.removeEventListener("scroll", update);
    };
  }, []);
  return {
    "--chat-height": area ? `${area.height}px` : "100dvh",
    "--chat-top": area ? `${area.top}px` : "0px",
  } as CSSProperties;
}
