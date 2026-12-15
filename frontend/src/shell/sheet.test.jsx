// @vitest-environment jsdom
import { useState } from "react";
import { render, screen, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import Sheet from "./Sheet.jsx";
import useIsPhone from "./useIsPhone.js";
import { resetPhone, setPhone } from "../test/phone.js";

afterEach(resetPhone);

function Probe() { return <span data-testid="p">{useIsPhone() ? "phone" : "wide"}</span>; }

describe("useIsPhone", () => {
  it("is false when matchMedia does not exist", () => {
    render(<Probe />);
    expect(screen.getByTestId("p").textContent).toBe("wide");
  });
  it("follows the phone switch and changes on rotation", () => {
    setPhone(true);
    render(<Probe />);
    expect(screen.getByTestId("p").textContent).toBe("phone");
    act(() => setPhone(false));
    expect(screen.getByTestId("p").textContent).toBe("wide");
  });
});

describe("Sheet", () => {
  it("is a modal dialog with the title, and moves focus into it", () => {
    render(<Sheet title="Filters" onClose={() => {}}><button type="button">Inside</button></Sheet>);
    const dlg = screen.getByRole("dialog", { name: "Filters" });
    expect(dlg.getAttribute("aria-modal")).toBe("true");
    expect(dlg.contains(document.activeElement)).toBe(true);
  });
  it("closes on Escape, on the Close button and on the scrim", async () => {
    const onClose = vi.fn();
    const { container } = render(<Sheet title="Filters" onClose={onClose}>x</Sheet>);
    await userEvent.keyboard("{Escape}");
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await userEvent.click(document.querySelector(".sheet-scrim"));
    expect(onClose).toHaveBeenCalledTimes(3);
    expect(container).toBeTruthy();
  });
  it("shows its footer and releases the page scroll when it closes", () => {
    const { unmount } = render(<Sheet title="T" onClose={() => {}} footer={<button type="button">Apply</button>}>x</Sheet>);
    expect(screen.getByRole("button", { name: "Apply" })).toBeTruthy();
    expect(document.body.style.overflow).toBe("hidden");
    unmount();
    expect(document.body.style.overflow).toBe("");
  });
});

describe("Sheet focus", () => {
  it("keeps focus in the field being typed in while its parent re-renders", async () => {
    function Host() {
      const [v, setV] = useState("");
      return <Sheet title="T" onClose={() => {}}><input aria-label="first" /><input aria-label="second" value={v} onChange={(e) => setV(e.target.value)} /></Sheet>;
    }
    render(<Host />);
    await userEvent.click(screen.getByLabelText("second"));
    await userEvent.keyboard("abc");
    expect(screen.getByLabelText("second").value).toBe("abc");
    expect(document.activeElement).toBe(screen.getByLabelText("second"));
  });
});
