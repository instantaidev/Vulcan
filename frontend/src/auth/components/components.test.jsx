// @vitest-environment jsdom
import { render, screen, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import Banner from "./Banner.jsx";
import Button from "./Button.jsx";
import Checkbox from "./Checkbox.jsx";
import OtpInput from "./OtpInput.jsx";
import PasswordField from "./PasswordField.jsx";
import TextField from "./TextField.jsx";

describe("TextField", () => {
  it("labels the input and ties the error to it", () => {
    render(<TextField label="Email address" error="Enter your email address." />);
    const input = screen.getByLabelText("Email address");
    expect(input).toHaveProperty("type", "text");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    const err = screen.getByText("Enter your email address.");
    expect(input.getAttribute("aria-describedby")).toContain(err.id);
  });

  it("shows a hint until there is an error", () => {
    const { rerender } = render(<TextField label="X" hint="Use 12 characters" />);
    expect(screen.getByText("Use 12 characters")).toBeTruthy();
    rerender(<TextField label="X" hint="Use 12 characters" error="Too short" />);
    expect(screen.queryByText("Use 12 characters")).toBeNull();
  });
});

describe("PasswordField", () => {
  it("toggles visibility with aria-pressed and a changing label", async () => {
    const user = userEvent.setup();
    render(<PasswordField label="Password" />);
    const input = screen.getByLabelText("Password");
    const toggle = screen.getByRole("button", { name: "Show password" });
    expect(input.type).toBe("password");
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await user.click(toggle);
    expect(input.type).toBe("text");
    const hide = screen.getByRole("button", { name: "Hide password" });
    expect(hide.getAttribute("aria-pressed")).toBe("true");
    await user.click(hide);
    expect(input.type).toBe("password");
  });

  it("the toggle does not submit the form", async () => {
    const onSubmit = vi.fn((e) => e.preventDefault());
    render(<form onSubmit={onSubmit}><PasswordField label="Password" /></form>);
    await userEvent.setup().click(screen.getByRole("button", { name: "Show password" }));
    expect(onSubmit).not.toHaveBeenCalled();
  });
});

describe("Checkbox", () => {
  it("is a real checkbox with a label", async () => {
    const onChange = vi.fn();
    render(<Checkbox label="Remember me" checked={false} onChange={onChange} />);
    await userEvent.setup().click(screen.getByLabelText("Remember me"));
    expect(onChange).toHaveBeenCalledWith(true);
  });
});

describe("Button", () => {
  it("keeps its label, is disabled and busy while loading, and sends nothing on a second click", async () => {
    const onClick = vi.fn();
    render(<Button type="button" loading onClick={onClick}>Sign in</Button>);
    const b = screen.getByRole("button", { name: "Sign in" });
    expect(b.disabled).toBe(true);
    expect(b.getAttribute("aria-busy")).toBe("true");
    expect(b.querySelector(".spinner")).toBeTruthy();
    await userEvent.setup().click(b);
    fireEvent.click(b);
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe("Banner", () => {
  it("announces danger as an alert and info as status", () => {
    render(<><Banner variant="danger">Bad</Banner><Banner variant="info">FYI</Banner></>);
    expect(screen.getByRole("alert").textContent).toBe("Bad");
    expect(screen.getByRole("status").textContent).toBe("FYI");
  });
  it("renders nothing without a message", () => {
    const { container } = render(<Banner>{""}</Banner>);
    expect(container.firstChild).toBeNull();
  });
});

describe("OtpInput", () => {
  function Harness({ onValue, initial = "" }) {
    const [v, setV] = useState(initial);
    return <OtpInput value={v} onChange={(x) => { setV(x); onValue?.(x); }} />;
  }
  const boxes = () => screen.getAllByRole("textbox");

  it("has six boxes named Digit 1 of 6 .. Digit 6 of 6 and one-time-code on the first", () => {
    render(<Harness />);
    expect(boxes()).toHaveLength(6);
    boxes().forEach((b, i) => expect(b.getAttribute("aria-label")).toBe(`Digit ${i + 1} of 6`));
    expect(boxes()[0].getAttribute("autocomplete")).toBe("one-time-code");
    expect(boxes()[1].getAttribute("autocomplete")).toBe("off");
    boxes().forEach((b) => expect(b.getAttribute("inputmode")).toBe("numeric"));
  });

  it("accepts digits only", async () => {
    const onValue = vi.fn();
    render(<Harness onValue={onValue} />);
    const user = userEvent.setup();
    await user.click(boxes()[0]);
    await user.keyboard("a");
    expect(boxes()[0].value).toBe("");
    expect(onValue).not.toHaveBeenCalled();
    await user.keyboard("7");
    expect(boxes()[0].value).toBe("7");
  });

  it("auto-advances, and Backspace moves back", async () => {
    render(<Harness />);
    const user = userEvent.setup();
    await user.click(boxes()[0]);
    await user.keyboard("123");
    expect(boxes().map((b) => b.value).join("")).toBe("123");
    expect(document.activeElement).toBe(boxes()[3]);
    await user.keyboard("{Backspace}");
    expect(document.activeElement).toBe(boxes()[2]);
    expect(boxes()[2].value).toBe("");
    await user.keyboard("{Backspace}");
    expect(document.activeElement).toBe(boxes()[1]);
    expect(boxes().map((b) => b.value).join("")).toBe("1");
  });

  it("moves with the arrow keys", async () => {
    render(<Harness initial="123456" />);
    const user = userEvent.setup();
    await user.click(boxes()[2]);
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(boxes()[3]);
    await user.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(document.activeElement).toBe(boxes()[1]);
  });

  it("fills all six boxes when a code is pasted into the first", async () => {
    const onValue = vi.fn();
    render(<Harness onValue={onValue} />);
    const user = userEvent.setup();
    await user.click(boxes()[0]);
    await user.paste("482913");
    expect(boxes().map((b) => b.value).join("")).toBe("482913");
    expect(onValue).toHaveBeenLastCalledWith("482913");
  });

  it("ignores non-digits in pasted text and handles a code with spaces", async () => {
    render(<Harness />);
    const user = userEvent.setup();
    await user.click(boxes()[0]);
    await user.paste("48 29-13");
    expect(boxes().map((b) => b.value).join("")).toBe("482913");
  });

  it("takes a whole code delivered at once by autofill", () => {
    render(<Harness />);
    fireEvent.change(boxes()[0], { target: { value: "654321" } });
    expect(boxes().map((b) => b.value).join("")).toBe("654321");
  });

  it("marks all boxes invalid when asked", () => {
    render(<OtpInput value="" onChange={() => {}} invalid />);
    boxes().forEach((b) => expect(b.getAttribute("aria-invalid")).toBe("true"));
  });
});
