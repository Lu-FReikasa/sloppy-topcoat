import { useCallback, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { TRUSTED_CSS } from "./trustedStyle";

/**
 * A part of the trusted shell (D113) drawn where it stands in a view, but out of a theme's reach
 * (#856): its content lives in a shadow root of its own, so the theme's rules (nested under
 * `.dt-root`, element selectors such as `dl`, `button` or `*` included) cannot match it, and the
 * shadow root's own stylesheet resets everything the host could inherit or be given
 * (`trustedStyle.ts`). React renders the content through a portal, so events, context and state
 * work as anywhere else.
 *
 * What a theme can still reach: the boxes around the host (a window it hides, clips or makes
 * transparent hides the card with it, as it hides the whole view) and other elements drawn on top
 * of it. It cannot restyle, hide or reword the card's text and buttons themselves.
 */
let inPlace = false;

/** Tests only (`test/setup.ts`): draw the content in the page without a shadow root, so Testing
 *  Library's page-wide queries find it. The tests of the surface itself turn the shadow root on. */
export function drawTrustedSurfacesInPlace(on: boolean): void {
  inPlace = on;
}

function surfaceRoot(host: HTMLDivElement): ShadowRoot | HTMLDivElement {
  if (inPlace) return host;
  // a host keeps its shadow root for its whole life; React may attach the ref twice
  const shadow = host.shadowRoot ?? host.attachShadow({ mode: "open" });
  if (!shadow.querySelector("style[data-trusted]")) {
    const style = document.createElement("style");
    style.dataset.trusted = "";
    style.textContent = TRUSTED_CSS;
    shadow.prepend(style);
  }
  return shadow;
}

export function TrustedSurface({ children }: { children: ReactNode }) {
  const [root, setRoot] = useState<ShadowRoot | HTMLDivElement | null>(null);
  const attach = useCallback((host: HTMLDivElement | null) => {
    if (host) setRoot(surfaceRoot(host));
  }, []);

  return (
    <div ref={attach} className="trusted-surface" data-trusted-surface="">
      {root && createPortal(<div className="trusted">{children}</div>, root)}
    </div>
  );
}
