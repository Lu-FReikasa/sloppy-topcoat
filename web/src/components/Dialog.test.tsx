import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Dialog } from "./Dialog";

it("takes the Escape that closes it, so the desktop shell does not minimise the window behind", () => {
  const onClose = vi.fn();
  render(<Dialog title="Trash" onClose={onClose}>x</Dialog>);
  // fireEvent answers false when the event was prevented; the shell leaves such a key alone
  expect(fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" })).toBe(false);
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(fireEvent.keyDown(screen.getByRole("dialog"), { key: "a" })).toBe(true);
});
